from __future__ import annotations

import json
import re
from collections.abc import Iterator

from aptivi.automation.ai.agents.events.models import (
    AgentEvent,
    MessageEvent,
    ProgressEvent,
    QuotaEvent,
    SubmissionRiskEvent,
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


class CodexParser:
    def parse(self, msg: dict) -> Iterator[AgentEvent]:
        msg_type = msg.get("type")
        item = msg.get("item", {})

        if msg_type in {"item.started", "item.completed"}:
            if item.get("type") == "mcp_tool_call" and may_have_submitted(
                item.get("server", ""),
                item.get("tool", ""),
            ):
                yield SubmissionRiskEvent()

            elif item.get("type") == "command_execution":
                yield SubmissionRiskEvent()

        if is_usage_exhausted("codex", msg):
            yield UsageEvent(
                "codex",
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

        if (
            msg_type in {"item.started", "item.completed"}
            and item.get("type") == "mcp_tool_call"
            and isinstance(
                item.get("id"),
                str,
            )
            and item["id"]
        ):
            server = item.get("server", "unknown")
            tool = item.get("tool", "unknown")
            yield ToolLifecycleEvent(
                item["id"],
                f"{server}/{tool}",
                started=msg_type == "item.started",
            )

        if msg_type == "item.completed":
            if item.get("type") == "agent_message":
                text = item.get("text", "")

                if text:
                    yield MessageEvent(text)

            elif item.get("type") == "mcp_tool_call":
                yield self._tool(item)

            elif item.get("type") in {"reasoning", "command_execution"}:
                yield ProgressEvent()

        elif msg_type == "turn.completed":
            yield UsageEvent(
                "codex",
                msg.get("usage"),
                terminal=True,
                update_dashboard=isinstance(
                    msg.get("usage"),
                    dict,
                ),
            )

    @staticmethod
    def _tool(item: dict) -> ToolEvent:
        server = item.get("server", "unknown")
        tool = item.get("tool", "unknown")
        status = item.get("status", "unknown")
        desc = f"{server}/{tool}: {status}"

        if status == "failed":
            desc += f" [{_classify_mcp_error(item)}]"
        outcome = None

        if server == "simplify" and tool == "autofill":
            outcome = ("SIMPLIFY:FAILED - tool_error" if status == "failed"
                       else format_simplify_outcome(
                           item.get("result"),
                       ))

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

    patterns = {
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

    return next(
        (
            category
            for category, phrases in patterns.items()
            if any(phrase in message for phrase in phrases)
        ),
        "unknown_error",
    )
