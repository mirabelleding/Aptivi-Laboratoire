from __future__ import annotations

from collections.abc import Iterator

from aptivi.domain.apply.integrations.simplify import (
    format_outcome as format_simplify_outcome,
)
from aptivi.ml.agents.events import (
    AgentEvent,
    MessageEvent,
    ProgressEvent,
    QuotaEvent,
    SubmissionRiskEvent,
    ToolEvent,
    ToolLifecycleEvent,
    UsageEvent,
)
from aptivi.ml.agents.usage import (
    is_usage_exhausted,
    may_have_submitted,
)

_MCP_ERROR_PATTERNS = {
    "pointer_intercepted": (
        "intercepts pointer events",
        "intercepted pointer",
    ),
    "element_not_visible": (
        "element is not visible",
        "element is hidden",
    ),
    "element_not_enabled": ("element is not enabled",),
    "element_not_stable": ("element is not stable",),
    "element_detached": ("detached from the dom",),
    "strict_mode_violation": ("strict mode violation",),
    "stale_reference": ("not found in the current page snapshot",),
    "browser_disconnected": (
        "browser has been closed",
        "browser disconnected",
        "target closed",
    ),
    "cdp_protocol_error": ("protocol error",),
    "file_upload_error": ("file chooser", "file input"),
    "approval_required": ("requires approval",),
    "timeout": ("timeout", "timed out"),
}


class CodexParser:
    def parse(self, msg: dict) -> Iterator[AgentEvent]:
        msg_type = msg.get("type")

        match msg_type:
            case "item.started" | "item.completed":
                item = msg.get("item", {})
                completed = msg_type == "item.completed"

                match item.get("type"):
                    case "mcp_tool_call":
                        server = item.get("server", "unknown")
                        tool = item.get("tool", "unknown")
                        item_id = item.get("id")

                        if may_have_submitted(server, tool):
                            yield SubmissionRiskEvent()

                        if isinstance(item_id, str) and item_id:
                            yield ToolLifecycleEvent(
                                item_id,
                                f"{server}/{tool}",
                                started=not completed,
                            )

                        if completed:
                            yield self._tool(item)

                    case "command_execution":
                        yield SubmissionRiskEvent()

                        if completed:
                            yield ProgressEvent()

                    case "agent_message" if completed:
                        text = item.get("text", "")

                        if text:
                            yield MessageEvent(text)

                    case "reasoning" if completed:
                        yield ProgressEvent()

            case "turn.completed":
                usage = msg.get("usage")

                yield UsageEvent(
                    "codex",
                    usage,
                    terminal=True,
                    update_dashboard=isinstance(usage, dict),
                )

            case "error" | "turn.failed" if is_usage_exhausted(
                "codex", msg,
            ):
                usage = msg.get("usage")

                yield UsageEvent(
                    "codex",
                    usage,
                    msg.get("total_cost_usd"),
                    update_dashboard=isinstance(usage, dict),
                    write_summary=False,
                )
                yield QuotaEvent()

    @staticmethod
    def _tool(item: dict) -> ToolEvent:
        server = item.get("server", "unknown")
        tool = item.get("tool", "unknown")
        status = item.get("status", "unknown")
        failed = status == "failed"
        desc = f"{server}/{tool}: {status}"
        outcome = None

        if failed:
            desc += f" [{_classify_mcp_error(item)}]"

        if server == "simplify" and tool == "autofill":
            outcome = (
                "SIMPLIFY:FAILED - tool_error"
                if failed
                else format_simplify_outcome(item.get("result"))
            )

        return ToolEvent(
            desc,
            mcp_calls=1,
            enforce_limit=True,
            simplify_outcome=outcome,
            flush=True,
        )


def _classify_mcp_error(item: dict) -> str:
    error = item.get("error") or {}
    result = item.get("result") or {}
    messages = [error.get("message", "")]

    messages.extend(
        content.get("text", "")
        for content in result.get("content", [])
        if content.get("type") == "text"
    )

    message = "\n".join(messages).lower()

    for category, phrases in _MCP_ERROR_PATTERNS.items():
        if any(
            phrase in message
            for phrase in phrases
        ):
            return category

    return "unknown_error"