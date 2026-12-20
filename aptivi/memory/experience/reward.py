from statistics import median

# Only explicit, ordinary pre-submission technical failures are evaluable.
TECHNICAL_FAILURES = frozenset({
    "network_error",
    "connection_timeout",
    "navigation_timeout",
    "service_unavailable",
    "page_error",
    "field_interaction_error",
    "stuck",
})
METRICS = ("duration_ms", "total_tokens", "tool_calls")


def success_reward(
    status: str,
    reason: str | None,
    *,
    dry_run: bool,
    terminal_report: bool,
    evidence_reported: bool,
    submission_possible: bool,
    dispatched: bool,
) -> int | None:
    """Evaluate a finalized attempt; None denotes insufficient evidence."""

    if dry_run or not terminal_report or not dispatched:
        return None

    if status == "applied" and evidence_reported:
        return 1

    if (
        status == "failed"
        and reason in TECHNICAL_FAILURES
        and not submission_possible
    ):
        return 0

    return None


def efficiency_reward(
    value: int | None,
    history: list[int],
    minimum: int = 20,
) -> tuple[float | None, float | None, int]:
    """Return normalized efficiency, historical median and sample size."""
    n = len(history)

    if value is None or n < minimum:
        return None, None, n

    baseline = float(median(history))

    if baseline <= 0:
        return None, baseline, n

    return 1 / (1 + value / baseline), baseline, n
