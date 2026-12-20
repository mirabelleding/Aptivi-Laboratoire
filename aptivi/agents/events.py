from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MessageEvent:
    text: str
    final: bool = False
    write_log: bool = True


@dataclass(frozen=True)
class ToolEvent:
    description: str
    mcp_calls: int = 0
    submission_possible: bool = False
    enforce_limit: bool = False
    simplify_outcome: str | None = None
    flush: bool = False


@dataclass(frozen=True)
class UsageEvent:
    backend: str
    usage: dict | None
    cost_usd: float | None = None
    terminal: bool = False
    update_dashboard: bool = True
    write_summary: bool = True


@dataclass(frozen=True)
class LogEvent:
    text: str


@dataclass(frozen=True)
class ToolLifecycleEvent:
    call_id: str
    name: str
    started: bool


@dataclass(frozen=True)
class ProgressEvent:
    """Observable progress without retaining reasoning or tool content."""


@dataclass(frozen=True)
class SubmissionRiskEvent:
    pass


@dataclass(frozen=True)
class QuotaEvent:
    write_notice: bool = True


AgentEvent = (
    MessageEvent | ToolEvent | UsageEvent | LogEvent
    | ToolLifecycleEvent | ProgressEvent | SubmissionRiskEvent
    | QuotaEvent
)
