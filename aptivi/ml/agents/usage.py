from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0

    @property
    def uncached_input_tokens(self) -> int:
        return self.input_tokens - self.cached_input_tokens

    @property
    def cache_hit_rate(self) -> float:
        return (
            self.cached_input_tokens / self.input_tokens
            if self.input_tokens
            else 0.0
        )


def normalize_token_usage(backend: str, usage: dict) -> TokenUsage:
    """
    Normalize provider-reported token counts to a common accounting basis.

    Include Claude's cache reads and writes in total input tokens.
    Codex reports cached tokens as a subset of total input tokens.
    Missing or invalid token counts are treated as zero.
    """
    def count(key: str) -> int:
        value = usage.get(key, 0)

        return (
            value
            if type(value) is int
            and value >= 0 else 0
        )

    input_tokens = count("input_tokens")
    output_tokens = count("output_tokens")

    if backend == "claude":
        cached = count("cache_read_input_tokens")
        input_tokens += cached + count("cache_creation_input_tokens")

    else:
        cached = min(
            count("cached_input_tokens"),
            input_tokens,
        )

    return TokenUsage(input_tokens, cached, output_tokens)


_QUOTA_ERROR = re.compile(
    r"\b(?:usage[_ -]limit[_ -](?:exceeded|reached)|insufficient_quota|"
    r"(?:you(?:['’]ve| have) (?:hit|reached|exceeded) (?:your|the) usage limit)|"
    r"(?:your |the )?usage limit (?:has been |was )?(?:reached|exceeded)|"
    r"(?:you(?:['’]ve| have) hit your limit\s*[·.]?\s*resets?)|"
    r"you exceeded your current quota)\b",
    re.IGNORECASE,
)


def _error_text(value: object) -> str:
    if isinstance(value, str):
        return value

    if isinstance(value, dict):
        return "\n".join(
            _error_text(
                value.get(key),
            )
            for key in ("message", "code", "type", "error")
        )

    if isinstance(value, list):
        return "\n".join(
            _error_text(item)
            for item in value
        )

    return ""


def is_usage_exhausted(backend: str, event: dict) -> bool:
    kind = event.get("type")

    if backend == "codex" and kind in {"error", "turn.failed"}:
        detail = _error_text(event)

    elif (
        backend == "claude"
        and kind == "result"
        and event.get("is_error")
    ):
        detail = "\n".join(
            _error_text(
                event.get(key),
            )
            for key in ("error", "errors", "result")
        )

    else:
        return False

    return bool(_QUOTA_ERROR.search(detail))


def is_quota_exhaustion_event(line: str) -> bool:
    """
    Detect quota exhaustion from provider-level error events,
    excluding agent-generated text and tool output.
    """
    line = line.strip()

    if not re.match(
        "^(?:error\\b|fatal\\b|you(?:['’]ve| have| exceeded)\\b|usage[_ "
        '-]limit\\b|insufficient_quota\\b)',
        line,
        re.I,
    ):
        return False

    return bool(_QUOTA_ERROR.search(line))


_READ_ONLY_BROWSER_TOOLS = frozenset({
    "browser_snapshot",
    "browser_take_screenshot",
    "browser_wait_for",
    "browser_navigate",
    "browser_tabs",
    "browser_console_messages",
    "browser_network_requests",
    "browser_pdf_save",
})


def may_have_submitted(server: str, tool: str) -> bool:
    return (
        server == "playwright"
        and tool not in _READ_ONLY_BROWSER_TOOLS
    )
