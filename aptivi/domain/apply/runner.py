import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

from rich import get_console
from rich.live import Live

from aptivi.config import paths as config_paths
from aptivi.core.exceptions import ApplicationLockError
from aptivi.domain.apply import telemetry
from aptivi.domain.apply.chrome import BrowserManager
from aptivi.domain.apply.control import RunControl
from aptivi.domain.apply.diagnostics import (
    initialize_worker_logs,
    run_logging,
)
from aptivi.domain.apply.lifecycle import application_run_lock
from aptivi.domain.apply.worker import worker_loop
from aptivi.runtime.security import ensure_private_directory
from aptivi.ui.application import ApplicationDashboard

logger = logging.getLogger(__name__)


def main(
    limit: int | None = None,
    target_url: str | None = None,
    min_score: int = 7,
    headless: bool = False,
    model: str = "sonnet",
    dry_run: bool = False,
    continuous: bool = False,
    poll_interval: int = 60,
    workers: int = 1,
    save_page: bool = False,
    agent: str | None = None,
) -> None:
    """Launch the apply pipeline.

    Args:
        limit: Max jobs to apply to (0 or with continuous=True means run forever).
        target_url: Apply to a specific URL.
        min_score: Minimum fit_score threshold.
        headless: Run Chrome in headless mode.
        model: Agent model name.
        dry_run: Don't click Submit.
        continuous: Run forever, polling for new jobs.
        poll_interval: Seconds between DB polls when queue is empty.
        workers: Number of parallel workers (default 1).
        agent: Agent backend override.
        limit: Maximum application attempts. None means unlimited.
        continuous: Whether to continue polling when the queue is empty.
    """

    config_paths.ensure_dirs()

    try:
        with application_run_lock(config_paths.APP_DIR):
            run_log_dir = config_paths.LOG_DIR / datetime.now().strftime(
                "%Y%m%d_%H%M%S_%f"
            )
            ensure_private_directory(run_log_dir, exist_ok=False)

            with run_logging(run_log_dir):
                _run(
                    run_log_dir,
                    limit=limit,
                    target_url=target_url,
                    min_score=min_score,
                    headless=headless,
                    model=model,
                    dry_run=dry_run,
                    continuous=continuous,
                    poll_interval=poll_interval,
                    workers=workers,
                    save_page=save_page,
                    agent=agent,
                )

    except ApplicationLockError as exc:
        raise SystemExit(
            str(exc),
        ) from None


def _run(
    run_log_dir: Path,
    *,
    limit: int | None,
    target_url: str | None,
    min_score: int,
    headless: bool,
    model: str,
    dry_run: bool,
    continuous: bool,
    poll_interval: int,
    workers: int,
    save_page: bool,
    agent: str | None,
) -> None:
    control = RunControl(poll_interval=poll_interval)
    dashboard = ApplicationDashboard(model=model)
    browser_manager = BrowserManager()



    console = get_console()

    mode_label = "continuous" if continuous else "batch"

    if limit is not None:
        if limit < 1:
            raise ValueError("limit must be positive")
        workers = min(workers, limit)

    initialize_worker_logs(run_log_dir, workers)
    logger.info("Starting %d worker(s); mode=%s", workers, mode_label)
    dashboard.reset_dashboard(model=model)

    # Initialize dashboard for all workers
    for i in range(workers):
        dashboard.init_worker(i)

    worker_label = f"{workers} worker{'s' if workers > 1 else ''}"
    console.print(
        f"Launching apply pipeline ({mode_label}, {worker_label}, "
        f"poll every {control.poll_interval}s)...",
    )
    console.print(f"Logs: {run_log_dir}")
    console.print(
        "[dim]Ctrl+C = interrupt current job(s) | Ctrl+C x2 = stop[/dim]",
    )

    # Double Ctrl+C handler
    _ctrl_c_count = 0

    def _sigint_handler(sig, frame):
        nonlocal _ctrl_c_count
        _ctrl_c_count += 1

        if _ctrl_c_count == 1:
            console.print(
                "\n[yellow]Interrupting current job(s) — review required. (Ctrl+C again to STOP)[/yellow]",
            )
            control.interrupt_active()

        else:
            console.print("\n[red bold]STOPPING[/red bold]")
            control.request_stop()
            browser_manager.kill_all_chrome()
            raise KeyboardInterrupt

    run_id = telemetry.start_run(
        run_log_dir.name,
        agent=agent,
        model=model,
        workers=workers,
        dry_run=dry_run,
    )

    try:
        with control.signal_handlers(_sigint_handler), Live(
            get_renderable=lambda: dashboard.render_full(dry_run=dry_run),
            console=console,
            refresh_per_second=2,
            screen=False,
        ) as live:
            if workers == 1:
                # Single worker — run directly in main thread
                total_applied, total_failed = worker_loop(
                    worker_id=0,
                    limit=limit,
                    continuous=continuous,
                    target_url=target_url,
                    min_score=min_score,
                    headless=headless,
                    model=model,
                    dry_run=dry_run,
                    save_page=save_page,
                    log_dir=run_log_dir,
                    agent=agent,
                    telemetry_run_id=run_id,
                    control=control,
                    dashboard=dashboard,
                    browser_manager=browser_manager,
                )

            else:
                # Multi-worker — distribute limit across workers
                if limit is None:
                    limits = [None] * workers

                else:
                    base, extra = divmod(limit, workers)
                    limits = [
                        base + (i < extra)
                        for i in range(workers)
                    ]

                with ThreadPoolExecutor(
                    max_workers=workers,
                    thread_name_prefix="apply-worker",
                ) as executor:
                    futures = {
                        executor.submit(
                            worker_loop,
                            worker_id=i,
                            limit=limits[i],
                            target_url=target_url,
                            min_score=min_score,
                            headless=headless,
                            model=model,
                            continuous=continuous,
                            dry_run=dry_run,
                            save_page=save_page,
                            log_dir=run_log_dir,
                            agent=agent,
                            telemetry_run_id=run_id,
                            control=control,
                            dashboard=dashboard,
                            browser_manager=browser_manager,
                        ): i
                        for i in range(workers)
                    }

                    results: list[tuple[int, int]] = []

                    for future in as_completed(futures):
                        wid = futures[future]

                        try:
                            results.append(
                                future.result(),
                            )

                        except Exception:
                            logger.exception("Worker %d crashed", wid)
                            results.append((0, 0))

                total_applied = sum(r[0] for r in results)
                total_failed = sum(r[1] for r in results)

            live.refresh()

        logger.info(
            "Run totals: %d applied, %d failed",
            total_applied,
            total_failed,
        )
        totals = dashboard.get_totals()
        cost = f" (${totals['cost']:.3f})" if totals["cost"] else ""
        console.print(
            f"\n[bold]Done: {total_applied} applied, {total_failed} failed{cost}[/bold]",
        )
        console.print(f"Logs: {run_log_dir}")

        if control.quota_exhausted.is_set():
            console.print(
                "[bold red]TOKEN EXHAUSTED — application pipeline stopped.[/bold red]",
            )
            raise SystemExit(75)

    except KeyboardInterrupt:
        pass

    finally:
        control.request_stop()
        try:
            telemetry.finish_run(run_id)
        finally:
            browser_manager.kill_all_chrome()
