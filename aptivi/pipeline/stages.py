from __future__ import annotations

import logging
from threading import Event

from rich.console import Console

from aptivi.acquisition.runner import run_acquisition

log = logging.getLogger(__name__)
console = Console()


STAGE_ORDER = ("acquire", "score")


STAGE_META: dict[str, dict] = {
    "acquire": {"desc": "Vacancy acquisition and reconciliation"},
    "score": {"desc": "LLM suitability and desirability assessment"},
}


_UPSTREAM: dict[str, str | None] = {
    "acquire": None,
    "score": "acquire",
}


def _run_score(
    attempted: set[str] | None = None,
    stop_event: Event | None = None,
) -> dict:
    """Stage: LLM scoring — persist successful scores only."""

    try:
        from aptivi.vacancies.scoring import run_scoring
        result = run_scoring(
            attempted=attempted,
            **({"stop_event": stop_event} if stop_event is not None else {}),
        )

        return {
            "status": "partial" if result["errors"] else "ok",
            **result,
        }

    except Exception as e:
        log.error("Scoring failed: %s", e)

        return {"status": f"error: {e}"}


_STAGE_RUNNERS: dict[str, callable] = {
    "acquire": run_acquisition,
    "score":    _run_score,
}


def _resolve_stages(stage_names: list[str]) -> list[str]:
    """Resolve 'all' and validate/order stage names."""

    if "all" in stage_names:
        return list(STAGE_ORDER)

    resolved = []

    for name in stage_names:
        if name not in STAGE_META:
            console.print(
                f"[red]Unknown stage:[/red] '{name}'. "
                f"Available: {', '.join(STAGE_ORDER)}, all"
            )
            raise SystemExit(1)

        if name not in resolved:
            resolved.append(name)

    return [
        s for s
        in STAGE_ORDER
        if s in resolved
    ]
