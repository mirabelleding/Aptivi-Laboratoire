from __future__ import annotations

import logging
import threading
import time
from datetime import datetime

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from aptivi.pipeline.stages import (
    _STAGE_RUNNERS,
    _UPSTREAM,
    STAGE_META,
    STAGE_ORDER,
    _resolve_stages,
)
from aptivi.runtime.config.environ import (
    initialize_environment,
)
from aptivi.vacancies.storage._database import pipeline_connection
from aptivi.vacancies.storage.repository import get_stats

log = logging.getLogger(__name__)
console = Console()


class _StageTracker:
    """Thread-safe tracker for which stages have finished producing work."""

    def __init__(self):
        self._events: dict[str, threading.Event] = {
            stage: threading.Event()
            for stage in STAGE_ORDER
        }
        self._results: dict[str, dict] = {}
        self._lock = threading.Lock()

    def mark_done(
        self,
        stage: str,
        result: dict | None = None,
    ) -> None:
        with self._lock:
            self._results[stage] = result or {"status": "ok"}

        self._events[stage].set()

    def is_done(self, stage: str) -> bool:
        return self._events[stage].is_set()

    def wait(
        self,
        stage: str,
        timeout: float | None = None
    ) -> bool:
        return self._events[stage].wait(timeout=timeout)

    def get_results(self) -> dict[str, dict]:
        with self._lock:
            return dict(self._results)


_STREAM_POLL_INTERVAL = 10


def _run_stage_streaming(
    stage: str,
    tracker: _StageTracker,
    stop_event: threading.Event,
    workers: int = 1,
    sources: list[str] | None = None,
) -> None:
    """Run a single stage in streaming mode: loop until upstream done + no work.

    For discover: runs once, then marks done.
    For all others: polls DB for pending work, runs the batch processor,
    and repeats until upstream is done and no pending work remains.
    """
    runner = _STAGE_RUNNERS[stage]
    kwargs: dict = {}

    if stage in ("discover", "enrich"):
        kwargs["workers"] = workers

    if stage == "discover":
        kwargs["sources"] = sources

    upstream = _UPSTREAM[stage]

    if stage == "discover":
        # Discover runs once (its sub-scrapers already do their full crawl)
        try:
            result = runner(**kwargs)
            tracker.mark_done(stage, result)

        except Exception as e:
            log.exception("Stage '%s' crashed", stage)
            tracker.mark_done(stage, {"status": f"error: {e}"})

        return

    # Deferred enrichment and scoring failures remain pending, but must
    # not be attempted again until the next pipeline execution.
    attempted: set[str] = set()
    stage_errors = 0

    if stage == "score":
        from aptivi.vacancies.scoring import pending_score_jobs
        kwargs["attempted"] = attempted

    elif stage == "enrich":
        from aptivi.vacancies.enrichment.crawler import pending_detail_jobs
        kwargs["attempted"] = attempted

    # For downstream stages: loop until upstream done + no pending work
    passes = 0

    while not stop_event.is_set():
        # Wait for upstream to start producing work (first pass only)
        if (
            passes == 0
            and upstream
            and not tracker.is_done(upstream)
        ):
            tracker.wait(
                upstream,
                timeout=_STREAM_POLL_INTERVAL,
            )

        # Check completion before querying so we cannot miss a final batch
        # written immediately before the upstream stage marks itself done.
        upstream_done = (
            upstream is None
            or tracker.is_done(upstream)
        )

        try:
            with pipeline_connection() as conn, conn.begin():
                pending = (
                    len(
                        pending_score_jobs(conn, attempted),
                    )
                    if stage == "score"
                    else len(
                        pending_detail_jobs(conn, attempted),
                    )
                )

        except Exception as exc:
            log.exception("Stage '%s' queue poll failed", stage)
            tracker.mark_done(
                stage,
                {
                    "status": f"error: {exc}",
                    "passes": passes,
                },
            )

            return

        if pending > 0:
            try:
                result = runner(**kwargs)
                passes += 1

                if stage in ("score", "enrich"):
                    stage_errors += result.get("errors", 0)

                    if result.get("status", "").startswith("error:"):
                        tracker.mark_done(
                            stage,
                            {
                                **result,
                                "passes": passes,
                            },
                        )

                        return

            except Exception as e:
                log.error(
                    "Stage '%s' error (pass %d): %s",
                    stage,
                    passes,
                    e,
                )
                passes += 1

                if stage in ("score", "enrich"):
                    tracker.mark_done(
                        stage,
                        {
                            "status": f"error: {e}",
                            "passes": passes,
                        },
                    )

                    return

        else:
            if upstream_done:
                break

            if stop_event.wait(timeout=_STREAM_POLL_INTERVAL):
                break

    tracker.mark_done(
        stage,
        {
            "status": "partial" if stage_errors else "ok",
            "passes": passes,
        },
    )


def _run_sequential(
    ordered: list[str],
    workers: int = 1,
    sources: list[str] | None = None,
    discovery_workers: int | None = None,
) -> dict:
    """Execute stages one at a time (original behaviour)."""
    results: list[dict] = []
    errors: dict[str, str] = {}
    pipeline_start = time.time()

    for name in ordered:
        meta = STAGE_META[name]
        console.print(f"\n{'=' * 70}")
        console.print(
            f"  [bold]STAGE: {name}[/bold] — {meta['desc']}",
        )

        console.print(
            f"  Started: {datetime.now().strftime('%H:%M:%S')}",
        )
        console.print(f"{'=' * 70}")

        t0 = time.time()
        runner = _STAGE_RUNNERS[name]

        try:
            kwargs: dict = {}

            if name in ("discover", "enrich"):
                kwargs["workers"] = (
                    (discovery_workers or workers)
                    if name == "discover"
                    else workers
                )

            if name == "discover":
                kwargs["sources"] = sources

            result = runner(**kwargs)
            elapsed = time.time() - t0
            status = (
                result.get("status", "ok")
                if isinstance(result, dict)
                else "ok"
            )

        except Exception as e:
            elapsed = time.time() - t0
            status = f"error: {e}"
            log.exception("Stage '%s' crashed", name)
            console.print(f"\n  [red]STAGE FAILED:[/red] {e}")

        results.append(
            {
                "stage": name,
                "status": status,
                "elapsed": elapsed,
            }
        )

        if status not in ("ok", "partial", "skipped"):
            errors[name] = status

        console.print(
            f"\n  Stage '{name}' completed in {elapsed:.1f}s — {status}",
        )

    total_elapsed = time.time() - pipeline_start

    return {
        "stages": results,
        "errors": errors,
        "elapsed": total_elapsed,
    }


def _run_streaming(
    ordered: list[str],
    workers: int = 1,
    sources: list[str] | None = None,
    discovery_workers: int | None = None,
) -> dict:
    """Execute stages concurrently with DB as conveyor belt."""
    tracker = _StageTracker()
    stop_event = threading.Event()
    pipeline_start = time.time()

    console.print(
        f"\n  [bold cyan]STREAMING MODE[/bold cyan] — stages run concurrently",
    )
    console.print(f"  Poll interval: {_STREAM_POLL_INTERVAL}s\n")

    # Mark stages NOT in `ordered` as done so downstream doesn't wait for them
    for stage in STAGE_ORDER:
        if stage not in ordered:
            tracker.mark_done(
                stage,
                {"status": "skipped"},
            )

    # Launch each stage in its own thread
    threads: dict[str, threading.Thread] = {}
    start_times: dict[str, float] = {}

    for name in ordered:
        start_times[name] = time.time()
        t = threading.Thread(
            target=_run_stage_streaming,
            args=(
                name,
                tracker,
                stop_event,
                (
                    (discovery_workers or workers)
                    if name == "discover"
                    else workers
                ),
                sources,
            ),
            name=f"stage-{name}",
            daemon=True,
        )
        threads[name] = t
        t.start()
        console.print(f"  [dim]Started thread:[/dim] {name}")

    # Wait for all threads to finish
    try:
        for name in ordered:
            threads[name].join()
            elapsed = time.time() - start_times[name]
            console.print(
                f"  [green]Completed:[/green] {name} ({elapsed:.1f}s)"
            )

    except KeyboardInterrupt:
        console.print(
            "\n[yellow]Interrupted — stopping stages...[/yellow]",
        )
        stop_event.set()

        for t in threads.values():
            t.join(timeout=10)

    total_elapsed = time.time() - pipeline_start

    # Build results from tracker
    all_results = tracker.get_results()
    results: list[dict] = []
    errors: dict[str, str] = {}

    for name in ordered:
        r = all_results.get(name, {"status": "unknown"})
        elapsed = time.time() - start_times.get(name, pipeline_start)
        status = r.get("status", "ok")

        results.append(
            {
                "stage": name,
                "status": status,
                "elapsed": elapsed,
            }
        )

        if status not in ("ok", "partial", "skipped"):
            errors[name] = status

    return {
        "stages": results,
        "errors": errors,
        "elapsed": total_elapsed,
    }


def run_pipeline(
    stages: list[str] | None = None,
    dry_run: bool = False,
    stream: bool = False,
    workers: int = 1,
    sources: list[str] | None = None,
    discovery_workers: int | None = None,
    enrichment_workers: int | None = None,
) -> dict:
    """Run pipeline stages.

    Args:
        stages: List of stage names, or None / ["all"] for full pipeline.
        dry_run: If True, preview stages without executing.
        stream: If True, run stages concurrently (streaming mode).
        workers: Number of parallel threads for discovery/enrichment stages.

    Returns:
        Dict with keys: stages (list of result dicts), errors (dict), elapsed (float).
    """
    initialize_environment()

    # Resolve stages
    if stages is None:
        stages = ["all"]
    ordered = _resolve_stages(stages)

    from aptivi.runtime.config.loaders import load_search_config
    from aptivi.runtime.config.schemas import ConfigError, validate_sources

    validate_sources(sources)

    if sources and "discover" not in ordered:
        raise ConfigError("--source requires the discover stage")
    search = load_search_config()

    from aptivi.runtime.infrastructure.rate_limit import configure_discovery
    configure_discovery(search)

    if discovery_workers is None:
        discovery_workers = min(
            workers,
            search.get("discovery", {}).get("workers", 1),
        )

    enrichment_workers = (
        workers
        if enrichment_workers is None
        else enrichment_workers
    )

    if min(discovery_workers, enrichment_workers) < 1:
        raise ValueError("worker counts must be positive")

    # Banner
    mode = "streaming" if stream else "sequential"
    console.print()
    console.print(
        Panel.fit(
            f"[bold]Aptivi Pipeline[/bold] ({mode})",
            border_style="blue",
        )
    )

    console.print(f"  Discovery workers:  {discovery_workers}")
    console.print(f"  Enrichment workers: {enrichment_workers}")
    console.print(f"  Stages:     {' -> '.join(ordered)}")

    if "discover" in ordered:
        console.print(
            f"  Sources:    {', '.join(validate_sources(sources))}",
        )

    # Pre-run stats
    with pipeline_connection() as conn, conn.begin():
        pre_stats = get_stats(conn)
    console.print(
        f"  DB:        {pre_stats['total']} jobs, {pre_stats['pending_detail']} pending enrichment",
    )

    if dry_run:
        console.print(
            f"\n  [yellow]DRY RUN[/yellow] — would execute ({mode}):",
        )

        for name in ordered:
            meta = STAGE_META[name]
            console.print(f"    {name:<12s}  {meta['desc']}")
        console.print(f"\n  No changes made.")

        return {
            "stages": [],
            "errors": {},
            "elapsed": 0.0,
        }

    # Execute
    if stream:
        result = _run_streaming(
            ordered,
            workers=enrichment_workers,
            sources=sources,
            discovery_workers=discovery_workers,
        )

    else:
        result = _run_sequential(
            ordered,
            workers=enrichment_workers,
            sources=sources,
            discovery_workers=discovery_workers,
        )

    # Summary table
    with pipeline_connection() as conn, conn.begin():
        final = get_stats(conn)

    stage_metrics = {
        "discover": "total",
        "enrich": "with_description",
        "score": "scored",
    }

    console.print(f"\n{'=' * 70}")
    summary = Table(
        title="Pipeline Summary",
        show_header=True,
        header_style="bold",
    )
    summary.add_column("Stage", style="bold")
    summary.add_column("Status")
    summary.add_column("Count", justify="right")

    summary.add_column("Time", justify="right")

    for r in result["stages"]:
        elapsed_str = f"{r['elapsed']:.1f}s"
        status_display = r["status"][:30]

        style = (
            "sea_green3" if r["status"] == "ok"
            else "tan" if r["status"] in ("partial", "skipped")
            else "indian_red"
        )

        metric = stage_metrics.get(r["stage"])
        count = (
            str(final[metric] - pre_stats[metric])
            if metric
            else "—"
        )

        summary.add_row(
            r["stage"],
            f"[{style}]{status_display}[/{style}]",
            count,
            elapsed_str,
        )

    summary.add_section()
    summary.add_row(
        "Total",
        "",
        "",
        f"{result['elapsed']:.1f}s",
        style="bold",
    )
    console.print(summary)

    # Final DB stats
    console.print(f"\n  [bold]DB Final State:[/bold]")
    console.print(
        f"    Total jobs:     {final['total']} (source records)",
    )
    console.print(f"    Unique jobs:    {final['canonical_total']}")
    console.print(f"    Active jobs:    {final['active_vacancies']}")
    console.print(f"    Duplicate rows: {final['duplicate_records']}")

    console.print(f"    With desc:      {final['with_description']}")
    console.print(f"    Scored:         {final['scored']}")
    console.print(f"    Ready to apply: {final['ready_to_apply']}")
    console.print(f"    Applied:        {final['applied']}")
    console.print(f"{'=' * 70}\n")

    return result
