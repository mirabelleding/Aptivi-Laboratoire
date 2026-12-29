from __future__ import annotations

import logging
import time
from threading import Event

from rich.console import Console

from aptivi.core.exceptions import ConfigError
from aptivi.vacancies.observations import DiscoveryRun

log = logging.getLogger(__name__)
console = Console()

DISCOVERY_RUNNERS = {
    "jobspy": "run_discovery",
    "workday": "run_workday_discovery",
    "greenhouse": "run_greenhouse_discovery",
    "lever": "run_lever_discovery",
    "ashby": "run_ashby_discovery",
    "smartextract": "run_smart_extract",
}


def select_discovery_sources(
    sources: list[str] | None = None,
) -> tuple[str, ...]:
    if not sources:
        return tuple(DISCOVERY_RUNNERS)

    if invalid := set(sources) - DISCOVERY_RUNNERS.keys():
        raise ConfigError(
            f"Unknown discovery sources: {sorted(invalid)}",
        )

    return tuple(
        source for source in DISCOVERY_RUNNERS
        if source in sources
    )

def discover(
    workers: int = 1,
    sources: list[str] | None = None,
    stop_event: Event | None = None,
    metrics: DiscoveryRun | None = None,
) -> dict:
    from importlib import import_module

    from aptivi.config.loaders import load_search_config
    from aptivi.config.schemas import validate_sources
    from aptivi.domain.acquire.discovery.results import DiscoveryResult, summarize
    from aptivi.ui.discovery import render_summary

    search = load_search_config()
    selected = validate_sources(sources)
    results = []

    for source in selected:
        if stop_event is not None and stop_event.is_set():
            break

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
                    f"aptivi.domain.acquire.discovery.ats.{source}"
                    if source in {"greenhouse", "lever", "ashby"}
                    else f"aptivi.domain.acquire.discovery.{source}"
                ),
                DISCOVERY_RUNNERS[source],
            )

            kwargs = {} if source == "jobspy" else {"workers": workers}

            if stop_event is not None:
                kwargs["stop_event"] = stop_event

            if metrics is not None:
                kwargs["metrics"] = metrics

            result = runner(**kwargs)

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


def run_acquisition(
    workers: int = 1,
    enrichment_workers: int = 1,
    sources: list[str] | None = None,
    stop_event: Event | None = None,
) -> dict:
    """Resolve discovered identities before retrieving missing fields."""
    from aptivi.domain.acquire.enrichment.crawler import run_enrichment
    from aptivi.vacancies.database import pipeline_connection
    from aptivi.vacancies.reconciliation import retry_identity_holds

    metrics = DiscoveryRun()
    hold_attempts: set[str] = set()

    with pipeline_connection() as conn, conn.begin():
        retry_identity_holds(conn, hold_attempts)

    result = discover(workers, sources, stop_event, metrics)
    attempted: set[str] = set()
    totals = dict.fromkeys(
        ("processed", "ok", "partial", "error", "deferred"),
        0,
    )

    first_batch = True

    while stop_event is None or not stop_event.is_set():
        batch = run_enrichment(
            workers=enrichment_workers,
            attempted=attempted,
            stop_event=stop_event,
            resolve_urls=first_batch,
            hold_attempts=hold_attempts,
        )

        first_batch = False

        for key in totals:
            totals[key] += batch.get(key, 0)

        if not batch.get("processed"):
            break

    with pipeline_connection() as conn, conn.begin():
        conn.exec_driver_sql("BEGIN IMMEDIATE")

        if stop_event is None or not stop_event.is_set():
            retry_identity_holds(conn, hold_attempts)

        summary = metrics.summarize(conn, hold_attempts | attempted)

    unresolved = summary.pop("identity_holds")
    result["discovery"] = summary
    result["enrichment"] = totals
    result["identity_conflicts"] = unresolved
    errors = totals["partial"] + totals["error"] + totals["deferred"]
    result["errors"] += errors + unresolved

    if result["status"] != "failed":
        if result["errors"]:
            result["status"] = "partial"

        elif totals["processed"]:
            result["status"] = "ok"

    return result
