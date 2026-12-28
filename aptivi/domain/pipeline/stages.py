from __future__ import annotations

import logging
from threading import Event

from aptivi.domain.acquire.runner import run_acquisition

log = logging.getLogger(__name__)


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
    if not stage_names or stage_names != [
        name for name in STAGE_ORDER if name in stage_names
    ]:
        raise ValueError(
            "Select preparation stages in acquire score order, without duplicates."
        )

    return stage_names
