from __future__ import annotations

from collections.abc import Iterator

from aptivi.automation.ai.agents.events.models import (
    AgentEvent,
    LogEvent,
    MessageEvent,
    ProgressEvent,
    QuotaEvent,
    ToolEvent,
    ToolLifecycleEvent,
    UsageEvent,
)
from aptivi.automation.ai.agents.usage import (
    is_usage_exhausted,
    may_have_submitted,
)
from aptivi.automation.integrations.simplify import (
    format_outcome as format_simplify_outcome,
)
from aptivi.runtime.infrastructure.security import redact_secrets


class ClaudeParser:
    def __init__(self, secrets=()):
        self.secrets = secrets
        self.simplify_call_ids: set[str] = set()

    def parse(self, msg: dict) -> Iterator[AgentEvent]:
        msg_type = msg.get("type")

        if is_usage_exhausted("claude", msg):
            yield UsageEvent(
                "claude",
                msg.get("usage"),
                msg.get("total_cost_usd"),
                update_dashboard=isinstance(
                    msg.get("usage"),
                    dict,
                ),
                write_summary=False,
            )
            yield QuotaEvent()

            return

        if msg_type == "assistant":
            for block in msg.get("message", {}).get("content", []):
                if block.get("type") == "text":
                    yield MessageEvent(block["text"])

                elif block.get("type") == "tool_use":
                    yield self._tool(block)
                    name = block.get("name", "")
                    call_id = block.get("id")

                    if (
                        name.startswith("mcp__")
                        and isinstance(call_id, str) and call_id
                    ):
                        yield ToolLifecycleEvent(
                            call_id,
                            name,
                            started=True,
                        )

                elif block.get("type") == "thinking":
                    yield ProgressEvent()

        elif msg_type == "user":
            yield from self._tool_results(msg)

        elif msg_type == "result":
            yield UsageEvent(
                "claude",
                msg.get("usage"),
                msg.get("total_cost_usd"),
                terminal=not msg.get("is_error"),
                update_dashboard=bool(
                    (
                        isinstance(
                            msg.get("usage"),
                            dict,
                        )
                        or msg.get("total_cost_usd")
                    ),
                ),
            )

            yield MessageEvent(
                msg.get("result") or "",
                final=True,
                write_log=False,
            )

    def _tool(self, block: dict) -> ToolEvent:
        raw_name = block.get("name", "")
        risk = False

        if raw_name == "mcp__simplify__autofill":
            self.simplify_call_ids.add(
                block.get("id", ""),
            )

        else:
            risk = (may_have_submitted(
                "playwright",
                raw_name.removeprefix("mcp__playwright__"),
            )
                    if raw_name.startswith("mcp__playwright__") else True)
        name = (raw_name.replace("mcp__playwright__", "")
                .replace("mcp__gmail__", "gmail:").replace(
                    "mcp__simplify__",
                    "simplify:",
                ))
        inp = block.get("input", {})

        if "url" in inp:
            desc = f"{name} {redact_secrets(str(inp['url']), self.secrets)[:60]}"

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
            int(raw_name.startswith("mcp__")),
            risk,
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
                outcome = ("SIMPLIFY:FAILED - tool_error" if block.get("is_error")
                           else format_simplify_outcome(
                               block.get("content"),
                           ))
                yield LogEvent(outcome)
