from __future__ import annotations

import logging
import threading
import time
from datetime import datetime

from rich.console import Console
from rich.panel import Panel
from rich.table import Column, Table

from aptivi.config.environ import (
    initialize_environment,
)
from aptivi.pipeline.stages import (
    _STAGE_RUNNERS,
    _UPSTREAM,
    STAGE_META,
    STAGE_ORDER,
    _resolve_stages,
)
from aptivi.vacancies.database import (
    open_pipeline_database,
    pipeline_connection,
)

log = logging.getLogger(__name__)
console = Console()


class _StageTracker:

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


def _format_duration(elapsed: float) -> str:
    elapsed = round(elapsed, 1)

    if elapsed < 60:
        return f"{elapsed:.1f}s"

    minutes, seconds = divmod(int(elapsed), 60)
    hours, minutes = divmod(minutes, 60)

    return (
        (f"{hours}h " if hours else "")
        + f"{minutes}m {seconds}s"
    )


_STREAM_POLL_INTERVAL = 10


def _run_stage_streaming(
    stage: str,
    tracker: _StageTracker,
    stop_event: threading.Event,
    workers: int = 1,
    sources: list[str] | None = None,
    enrichment_workers: int = 1,
) -> None:
    """
    Run a single stage in streaming mode: loop until upstream done + no work.

    Acquisition runs once, then marks done.
    Scoring polls the database for pending work, runs the batch processor,
    and repeats until upstream is done and no pending work remains.
    """
    runner = _STAGE_RUNNERS[stage]
    kwargs: dict = {"stop_event": stop_event}

    if stage == "acquire":
        kwargs.update(
            workers=workers,
            enrichment_workers=enrichment_workers,
            sources=sources,
        )

    upstream = _UPSTREAM[stage]

    if stage == "acquire":
        try:
            result = runner(**kwargs)
            tracker.mark_done(
                stage,
                {**result, "status": "interrupted"}
                if stop_event.is_set()
                else result,
            )

        except Exception as e:
            log.exception("Stage '%s' crashed", stage)
            tracker.mark_done(stage, {"status": f"error: {e}"})

        return

    # Deferred scoring failures remain pending, but must
    # not be attempted again until the next pipeline execution.
    attempted: set[str] = set()
    stage_errors = 0
    stage_scored = 0

    from aptivi.vacancies.scoring import pending_score_jobs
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
            wait_until = time.monotonic() + _STREAM_POLL_INTERVAL

            while not stop_event.is_set() and not tracker.is_done(upstream):
                remaining = wait_until - time.monotonic()

                if remaining <= 0:
                    break

                tracker.wait(upstream, timeout=min(remaining, 0.2))

        if stop_event.is_set():
            break

        # Check completion before querying so we cannot miss a final batch
        # written immediately before the upstream stage marks itself done.
        upstream_done = (
            upstream is None
            or tracker.is_done(upstream)
        )

        try:
            with pipeline_connection() as conn, conn.begin():
                pending = len(pending_score_jobs(conn, attempted))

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

        if stop_event.is_set():
            break

        if pending > 0:
            try:
                result = runner(**kwargs)
                passes += 1

                stage_scored += result.get("scored", 0)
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

                if stop_event.is_set():
                    break

            except Exception as e:
                log.error(
                    "Stage '%s' error (pass %d): %s",
                    stage,
                    passes,
                    e,
                )
                passes += 1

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
            "status": (
                "interrupted" if stop_event.is_set()
                else "partial" if stage_errors else "ok"
            ),
            "passes": passes,
            "scored": stage_scored,
            "errors": stage_errors,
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
    pipeline_start = time.monotonic()

    for name in ordered:
        meta = STAGE_META[name]
        console.print(
            "",
            "=" * 70,
            f"  [bold]STAGE: {name}[/bold] — {meta['desc']}",
            f"  Started: {datetime.now().strftime('%H:%M:%S')}",
            "=" * 70,
            sep="\n",
        )

        t0 = time.monotonic()
        runner = _STAGE_RUNNERS[name]

        try:
            kwargs: dict = {}

            if name == "acquire":
                kwargs.update(
                    workers=discovery_workers or workers,
                    enrichment_workers=workers,
                    sources=sources,
                )

            result = runner(**kwargs)
            elapsed = time.monotonic() - t0
            status = (
                result.get("status", "ok")
                if isinstance(result, dict)
                else "ok"
            )

        except Exception as e:
            elapsed = time.monotonic() - t0
            status = f"error: {e}"
            result = {}
            log.exception("Stage '%s' crashed", name)
            console.print(f"\n  [red]STAGE FAILED:[/red] {e}")

        results.append(
            {
                "stage": name,
                "status": status,
                "elapsed": elapsed,
                "result": result if isinstance(result, dict) else {},
            }
        )

        if status not in ("ok", "partial", "skipped"):
            errors[name] = status

        console.print(
            f"\n  Stage '{name}' completed in {elapsed:.1f}s — {status}",
        )

    total_elapsed = time.monotonic() - pipeline_start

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
    pipeline_start = time.monotonic()

    console.print(
        "\n  [bold cyan]STREAMING MODE[/bold cyan] — stages run concurrently",
    )
    console.print(f"  Poll interval: {_STREAM_POLL_INTERVAL}s\n")

    # Mark stages NOT in `ordered` as done so downstream doesn't wait for them
    for stage in STAGE_ORDER:
        if stage not in ordered:
            tracker.mark_done(
                stage,
                {"status": "skipped"},
            )

    threads: dict[str, threading.Thread] = {}
    finished = {name: threading.Event() for name in ordered}
    durations: dict[str, float] = {}

    def run_stage(name: str) -> None:
        started = time.monotonic()

        try:
            if stop_event.is_set():
                tracker.mark_done(name, {"status": "interrupted"})
                return

            _run_stage_streaming(
                name,
                tracker,
                stop_event,
                discovery_workers or workers,
                sources,
                workers,
            )

        except BaseException as exc:
            log.exception("Stage '%s' terminated", name)
            tracker.mark_done(
                name,
                {"status": f"error: {exc}"},
            )

        finally:
            durations[name] = time.monotonic() - started
            finished[name].set()

    try:
        for name in ordered:
            thread = threading.Thread(
                target=run_stage,
                args=(name,),
                name=f"stage-{name}",
            )
            threads[name] = thread
            thread.start()

        # Wait on completion events rather than an interruptible join.
        # Each duration is recorded by the worker, independently of wait order.
        for name in ordered:
            while not finished[name].wait(timeout=0.2):
                pass

            console.print(
                f"  Stage {name}: {durations[name]:.1f}s",
            )

    except KeyboardInterrupt:
        console.print(
            "\n[yellow]Interrupted — waiting for active work to finish...[/yellow]",
        )
        stop_event.set()

    finally:
        for name, thread in threads.items():
            if thread.ident is None:
                continue

            while not finished[name].is_set():
                try:
                    finished[name].wait(timeout=0.2)

                except KeyboardInterrupt:
                    stop_event.set()

            thread.join()

    total_elapsed = time.monotonic() - pipeline_start

    # Build results from tracker
    all_results = tracker.get_results()
    results: list[dict] = []
    errors: dict[str, str] = {}

    for name in ordered:
        r = all_results.get(name, {"status": "interrupted"})
        elapsed = durations.get(name, 0.0)
        status = r.get("status", "ok")

        results.append(
            {
                "stage": name,
                "status": status,
                "elapsed": elapsed,
                "result": r,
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
    """
    Run pipeline stages.

    Args:
        stages: List of stage names, or None / ["all"] for full pipeline.
        dry_run: If True, preview stages without executing.
        stream: If True, run stages concurrently (streaming mode).
        workers: Number of parallel threads for discovery/enrichment stages.

    Returns:
        Dict with keys: stages (list of result dicts), errors (dict), elapsed (float).
    """
    # Resolve stages
    if stages is None:
        stages = ["all"]
    ordered = _resolve_stages(stages)

    from aptivi.config.loaders import load_search_config
    from aptivi.config.schemas import ConfigError, validate_sources

    validate_sources(sources)

    if sources and "acquire" not in ordered:
        raise ConfigError("--source requires the acquire stage")
    search = load_search_config()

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
    console.print(
        "",
        Panel.fit(
            f"[bold]Aptivi Pipeline[/bold] ({mode})",
            border_style="blue",
        ),
        f"  Discovery workers:  {discovery_workers}",
        f"  Enrichment workers: {enrichment_workers}",
        f"  Stages:             {' -> '.join(ordered)}",
        sep="\n",
    )

    if "acquire" in ordered:
        console.print(
            f"  Sources:    {', '.join(validate_sources(sources))}",
        )

    if dry_run:
        console.print(
            f"\n  [yellow]DRY RUN[/yellow] — would execute ({mode}):",
        )

        for name in ordered:
            meta = STAGE_META[name]
            console.print(f"    {name:<12s}  {meta['desc']}")
        console.print("\n  No changes made.")

        return {
            "stages": [],
            "errors": {},
            "elapsed": 0.0,
        }

    initialize_environment()
    from aptivi.runtime.rate_limit import configure_discovery

    configure_discovery(search)
    open_pipeline_database().dispose()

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

    # Stage durations and committed results, not database population deltas.
    console.print(f"\n{'=' * 70}")
    summary = Table(
        Column("Stage", style="bold"),
        Column("Status"),
        Column("Count", justify="right"),
        Column("Time", justify="right"),
        title="Pipeline Summary",
        show_header=True,
        header_style="bold",
    )

    for r in result["stages"]:
        elapsed_str = _format_duration(r["elapsed"])
        status_display = r["status"][:30]

        style = (
            "sea_green3" if r["status"] == "ok"
            else "tan" if r["status"] in ("partial", "skipped")
            else "indian_red"
        )

        details = r["result"]
        count = (
            details.get("discovery", {}).get("unique")
            if r["stage"] == "acquire"
            else details.get("scored")
        )

        summary.add_row(
            r["stage"],
            f"[{style}]{status_display}[/{style}]",
            str(count) if count is not None else "—",
            elapsed_str,
        )

    summary.add_section()
    summary.add_row(
        "Total",
        "",
        "",
        _format_duration(result["elapsed"]),
        style="bold",
    )
    console.print(summary)

    for r in result["stages"]:
        details = r["result"]

        if r["stage"] == "acquire" and "discovery" in details:
            discovery = details["discovery"]
            enrichment = details["enrichment"]
            counts = {
                "Discovered": discovery["discovered"],
                "Distinct source URLs": discovery["source_urls"],
                "Unique vacancies": discovery["unique"],
                "New vacancy inserts": discovery["new_inserts"],
                "Matched existing vacancies": discovery["existing_matches"],
                "Identity holds": details["identity_conflicts"],
                "Failed discovery ops": details["failed"],
                "Partial discovery ops": details["partial"],
            }
            console.print(
                "\n  [bold]Acquisition — current run[/bold]",
                *(
                    f"    {label + ':':<23} {value}"
                    for label, value in counts.items()
                ),
                "",
                "    Detail retrieval:",
                f"      Processed: {enrichment['processed']}",
                f"      Complete:  {enrichment['ok']}",
                f"      Partial:   {enrichment['partial']}",
                f"      Failed:    {enrichment['error']}",
                f"      Deferred:  {enrichment['deferred']}",
                sep="\n",
            )

        elif r["stage"] == "score" and "scored" in details:
            console.print(
                "\n  [bold]Scoring — current run[/bold]",
                f"    Scored: {details['scored']}",
                f"    Errors: {details['errors']}",
                sep="\n",
            )

    console.print("=" * 70, "", sep="\n")

    return result
