from __future__ import annotations

import logging
import time

from rich.console import Console

log = logging.getLogger(__name__)
console = Console()


STAGE_ORDER = (
    "discover",
    "enrich",
    "score",
)


STAGE_META: dict[str, dict] = {
    "discover": {
        "desc": "Job discovery (JobSpy + Workday + smart extract)",
    },
    "enrich":   {
        "desc": "Detail enrichment (full descriptions + apply URLs)",
    },
    "score":    {"desc": "LLM scoring (fit 1-10)"},
}


_UPSTREAM: dict[str, str | None] = {
    "discover": None,
    "enrich":   "discover",
    "score":    "enrich",
}


def _run_discover(
    workers: int = 1,
    sources: list[str] | None = None,
) -> dict:
    """Execute selected discovery providers and report their real outcomes."""
    from importlib import import_module

    from aptivi.interfaces.ui.discovery import render_summary
    from aptivi.runtime.config.loaders import load_search_config
    from aptivi.runtime.config.schemas import validate_sources
    from aptivi.vacancies.discovery.results import DiscoveryResult, summarize

    search = load_search_config()
    selected = validate_sources(sources)
    runners = {
        "jobspy": "run_discovery",
        "workday": "run_workday_discovery",
        "greenhouse": "run_greenhouse_discovery",
        "lever": "run_lever_discovery",
        "ashby": "run_ashby_discovery",
        "smartextract": "run_smart_extract",
    }
    results = []

    for source in selected:
        if (
            source in ("greenhouse", "lever", "ashby")
            and source not in search.get(
                "ats_sources",
                ["greenhouse", "lever", "ashby"],
            )
        ):
            results.append(
                DiscoveryResult(source, status="skipped"),
            )
            continue
        console.print(f"  [cyan]{source} discovery...[/cyan]")
        t0 = time.monotonic()

        try:
            runner = getattr(
                import_module(
                    f"aptivi.vacancies.discovery.ats.{source}"
                    if source in {"greenhouse", "lever", "ashby"}
                    else f"aptivi.vacancies.discovery.{source}"
                ),
                runners[source],
            )

            result = (
                runner()
                if source == "jobspy"
                else runner(workers=workers)
            )

            results.append(
                DiscoveryResult.from_provider(
                    source,
                    result,
                    time.monotonic() - t0,
                ),
            )

        except Exception:
            log.exception("%s discovery failed", source)
            results.append(
                DiscoveryResult(
                    source,
                    errors=1,
                    failed=1,
                    attempted=1,
                    status="failed",
                    elapsed=time.monotonic() - t0,
                ),
            )
    render_summary(console, results)

    return summarize(results)


def _run_enrich(
    workers: int = 1,
    attempted: set[str] | None = None,
) -> dict:
    """Stage: Detail enrichment — scrape full descriptions and apply URLs."""

    try:
        from aptivi.vacancies.enrichment.crawler import run_enrichment
        result = run_enrichment(workers=workers, attempted=attempted)
        errors = result.get("error", 0) + result.get("deferred", 0)

        return {
            "status": "partial" if errors else "ok",
            "errors": errors,
            **result,
        }

    except Exception as e:
        log.error("Enrichment failed: %s", e)

        return {"status": f"error: {e}"}


def _run_score(attempted: set[str] | None = None) -> dict:
    """Stage: LLM scoring — persist successful scores only."""

    try:
        from aptivi.vacancies.scoring import run_scoring
        result = run_scoring(attempted=attempted)

        return {
            "status": "partial" if result["errors"] else "ok",
            **result,
        }

    except Exception as e:
        log.error("Scoring failed: %s", e)

        return {"status": f"error: {e}"}


_STAGE_RUNNERS: dict[str, callable] = {
    "discover": _run_discover,
    "enrich":   _run_enrich,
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

    # Maintain canonical order
    return [s for s in STAGE_ORDER if s in resolved]
