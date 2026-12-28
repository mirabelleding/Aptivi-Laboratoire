from __future__ import annotations

from collections.abc import Iterable, Iterator

from aptivi.domain.apply.integrations.simplify import (
    format_outcome as format_simplify_outcome,
)
from aptivi.ml.agents.events import (
    AgentEvent,
    LogEvent,
    MessageEvent,
    ProgressEvent,
    QuotaEvent,
    ToolEvent,
    ToolLifecycleEvent,
    UsageEvent,
)
from aptivi.ml.agents.usage import (
    is_usage_exhausted,
    may_have_submitted,
)
from aptivi.runtime.security import redact_secrets


class ClaudeParser:
    def __init__(self, secrets: Iterable[str] = ()) -> None:
        self.secrets = secrets
        self.simplify_call_ids: set[str] = set()

    def parse(self, msg: dict) -> Iterator[AgentEvent]:
        match msg.get("type"):
            case "assistant":
                content = msg.get("message", {}).get("content", [])

                for block in content:
                    match block.get("type"):
                        case "text":
                            yield MessageEvent(block["text"])

                        case "tool_use":
                            yield self._tool(block)
                            name = block.get("name", "")
                            call_id = block.get("id")

                            if (
                                name.startswith("mcp__")
                                and isinstance(call_id, str)
                                and call_id
                            ):
                                yield ToolLifecycleEvent(
                                    call_id,
                                    name,
                                    started=True,
                                )

                        case "thinking":
                            yield ProgressEvent()

            case "user":
                yield from self._tool_results(msg)

            case "result":
                usage = msg.get("usage")
                cost = msg.get("total_cost_usd")
                is_error = msg.get("is_error")
                has_usage = isinstance(usage, dict)

                if is_error and is_usage_exhausted("claude", msg):
                    yield UsageEvent(
                        "claude",
                        usage,
                        cost,
                        update_dashboard=has_usage,
                        write_summary=False,
                    )
                    yield QuotaEvent()

                    return

                yield UsageEvent(
                    "claude",
                    usage,
                    cost,
                    terminal=not is_error,
                    update_dashboard=bool(has_usage or cost),
                )
                yield MessageEvent(
                    msg.get("result") or "",
                    final=True,
                    write_log=False,
                )

    def _tool(self, block: dict) -> ToolEvent:
        raw_name = block.get("name", "")

        if raw_name == "mcp__simplify__autofill":
            self.simplify_call_ids.add(block.get("id", ""))
            risk = False

        elif raw_name.startswith("mcp__playwright__"):
            risk = may_have_submitted(
                "playwright",
                raw_name.removeprefix("mcp__playwright__"),
            )

        else:
            risk = True

        name = (
            raw_name
            .replace("mcp__playwright__", "")
            .replace("mcp__gmail__", "gmail:")
            .replace("mcp__simplify__", "simplify:")
        )
        inp = block.get("input", {})

        if "url" in inp:
            url = redact_secrets(str(inp["url"]), self.secrets)
            desc = f"{name} {url[:60]}"

        elif "ref" in inp:
            desc = f"{name} element"

        elif "fields" in inp:
            desc = f"{name} ({len(inp['fields'])} fields)"

        elif "paths" in inp:
            desc = f"{name} upload"

        else:
            desc = name

        return ToolEvent(
            desc,
            mcp_calls=int(raw_name.startswith("mcp__")),
            submission_possible=risk,
        )

    def _tool_results(self, msg: dict) -> Iterator[AgentEvent]:
        for block in msg.get("message", {}).get("content", []):
            if block.get("type") != "tool_result":
                continue

            call_id = block.get("tool_use_id", "")

            if isinstance(call_id, str) and call_id:
                yield ToolLifecycleEvent(call_id, "", started=False)

            yield ProgressEvent()

            if call_id in self.simplify_call_ids:
                self.simplify_call_ids.discard(call_id)
                outcome = (
                    "SIMPLIFY:FAILED - tool_error"
                    if block.get("is_error")
                    else format_simplify_outcome(block.get("content"))
                )
                yield LogEvent(outcome)