import logging
import time
from pathlib import Path

from aptivi.automation.apply.execution.chrome import (
    BrowserManager,
    ChromeStartupError,
)
from aptivi.automation.apply.execution.control import RunControl
from aptivi.automation.apply.execution.scheduling import (
    acquire_job,
    mark_result,
    release_lock,
    release_quota_job,
)
from aptivi.automation.apply.execution.session import run_job
from aptivi.automation.apply.outcomes import classify_result
from aptivi.automation.learning.memory import (
    begin_agent_experience,
    finalize_agent_experience,
)
from aptivi.interfaces.ui.application import ApplicationDashboard
from aptivi.runtime.infrastructure import telemetry
from aptivi.runtime.infrastructure.browser import BASE_CDP_PORT

logger = logging.getLogger(__name__)


def worker_loop(
    worker_id: int = 0,
    limit: int | None = None,
    target_url: str | None = None,
    min_score: int = 7,
    headless: bool = False,
    model: str = "sonnet",
    dry_run: bool = False,
    save_page: bool = False,
    log_dir: Path | None = None,
    agent: str | None = None,
    continuous: bool = False,
    telemetry_run_id: str | None = None,
    control: RunControl | None = None,
    dashboard: ApplicationDashboard | None = None,
    browser_manager: BrowserManager | None = None,
) -> tuple[int, int]:
    """Run jobs sequentially until limit is reached or queue is empty.

    Args:
        worker_id: Numeric worker identifier.
        limit: Max jobs to process (0 = continuous).
        target_url: Apply to a specific URL.
        min_score: Minimum fit_score threshold.
        headless: Run Chrome headless.
        model: Agent model name.
        dry_run: Don't click Submit.
        limit: Maximum application attempts. None means unlimited.
        continuous: Whether to continue polling when the queue is empty.

    Returns:
        Tuple of (applied_count, failed_count).
    """
    control = control if control is not None else RunControl()

    if dashboard is None:
        dashboard = ApplicationDashboard(model=model)
        dashboard.init_worker(worker_id)
    browser_manager = (
        browser_manager
        if browser_manager is not None
        else BrowserManager()
    )

    worker_log = logging.LoggerAdapter(
        logger,
        {"worker_id": worker_id},
    )
    worker_log.info("Worker started")
    applied = 0
    failed = 0
    jobs_done = 0

    empty_polls = 0
    port = BASE_CDP_PORT + worker_id

    while not control.stop_event.is_set():
        if limit is not None and jobs_done >= limit:
            break

        dashboard.update_state(
            worker_id,
            status="idle",
            job_title="",
            company="",
            last_action="waiting for job",
            actions=0,
        )

        try:
            job = acquire_job(
                target_url=target_url,
                min_score=min_score,
                worker_id=worker_id,
                dry_run=dry_run,
            )
        except Exception:
            worker_log.exception("Vacancy acquisition failed")
            raise

        if not job:
            if not continuous:
                worker_log.info("Queue empty; worker finished")
                dashboard.add_event(f"[W{worker_id}] Queue empty")
                dashboard.update_state(
                    worker_id,
                    status="done",
                    last_action="queue empty",
                )
                break
            empty_polls += 1

            if empty_polls == 1:
                worker_log.info("Queue empty; polling for vacancies")
            dashboard.update_state(
                worker_id,
                status="idle",
                last_action=f"polling ({empty_polls})",
            )

            if empty_polls == 1:
                dashboard.add_event(
                    f"[W{worker_id}] Queue empty, polling every {control.poll_interval}s...",
                )

            # Use Event.wait for interruptible sleep
            if control.stop_event.wait(timeout=control.poll_interval):
                break  # Stop was requested during wait
            continue

        empty_polls = 0

        if control.stop_event.is_set():
            release_quota_job(job)
            break

        worker_log.info("Vacancy acquired; initializing attempt")
        attempt_start = time.monotonic()
        attempt_id = telemetry.start_attempt(
            telemetry_run_id,
            worker_id,
            job,
        )
        result = "interrupted"
        chrome_proc = None

        try:
            begin_agent_experience(attempt_id)
            worker_log.info("Launching Chrome")
            dashboard.add_event(f"[W{worker_id}] Launching Chrome...")
            chrome_proc = browser_manager.launch_chrome(
                worker_id,
                port=port,
                headless=headless,
                log_dir=log_dir,
            )

            worker_log.info("Preparing and starting agent session")
            result, duration_ms = run_job(
                job,
                port=port,
                worker_id=worker_id,
                model=model,
                dry_run=dry_run,
                save_page=save_page,
                agent=agent,
                log_dir=log_dir,
                telemetry_attempt_id=attempt_id,
                control=control,
                dashboard=dashboard,
            )

            # check if llm correctly categorized dry run applicationss
            if dry_run and result == "applied":
                result = "needs_review:submission_uncertain"

            elif not dry_run and result == "dry_run":
                result = "needs_review:invalid_result"

            if result.startswith("usage_exhausted"):
                uncertain = result.endswith(":submission_uncertain")
                release_quota_job(job, submission_uncertain=uncertain)

                if uncertain:
                    dashboard.record_application_result(
                        worker_id,
                        job["url"],
                        status="needs_review",
                    )

                    dashboard.add_event(
                        f"[W{worker_id}] Submission uncertain — review required",
                    )

                break

            if result == "skipped":
                release_lock(job["url"])
                dashboard.add_event(
                    f"[W{worker_id}] Skipped: {job['title'][:30]}",
                )
                continue

            elif result == "dry_run":
                mark_result(
                    job["url"],
                    "dry_run",
                    duration_ms=duration_ms,
                )

                status = "dry_run"

                dashboard.update_state(
                    worker_id,
                    status=status,
                    jobs_done=jobs_done + 1,
                )

            elif result == "applied":
                mark_result(
                    job["url"],
                    "applied",
                    duration_ms=duration_ms,
                )
                applied += 1
                status = "applied"

                dashboard.update_state(
                    worker_id,
                    jobs_applied=applied,
                    jobs_done=jobs_done + 1,
                )

            else:
                status, reason = classify_result(result)

                mark_result(
                    job["url"],
                    status,
                    reason,
                    duration_ms=duration_ms,
                )

                if status in {"failed", "needs_review"}:
                    failed += 1

                dashboard.update_state(
                    worker_id,
                    status=status,
                    last_action=reason,
                    jobs_failed=failed,
                    jobs_done=jobs_done + 1,
                )

            dashboard.record_application_result(
                worker_id,
                job["url"],
                status=status,
            )

        except KeyboardInterrupt:
            release_lock(job["url"])

            if control.stop_event.is_set():
                break
            dashboard.add_event(
                f"[W{worker_id}] Job skipped (Ctrl+C)",
            )
            continue

        except ChromeStartupError as e:
            result = "failed:browser_startup_error"

            if control.quota_exhausted.is_set():
                result = "usage_exhausted"
                release_quota_job(job)
                break

            release_lock(job["url"])

            worker_log.exception(
                "Worker %d browser startup failed",
                worker_id,
            )

            dashboard.add_event(
                f"[W{worker_id}] Browser startup failed",
            )

            dashboard.update_state(
                worker_id,
                status="failed",
                last_action="browser startup failed",
            )

            return applied, failed

        except Exception as e:
            if result == "interrupted":
                result = "failed:launcher_error"

            worker_log.exception(
                "Worker %d launcher error",
                worker_id,
            )

            dashboard.add_event(
                f"[W{worker_id}] Launcher error: {str(e)[:40]}",
            )
            release_lock(job["url"])
            failed += 1
            dashboard.update_state(worker_id, jobs_failed=failed)

            dashboard.record_application_result(
                worker_id,
                job["url"],
                status="failed",
            )

        finally:
            worker_log.info("Attempt ended: %s", result)
            status, _, reason = result.partition(":")

            if status not in {
                "applied",
                "dry_run",
                "skipped",
                "interrupted",
                "usage_exhausted",
            }:
                status, reason = classify_result(result)

            telemetry.finish_attempt(
                attempt_id,
                status,
                reason or None,
                int(
                    (time.monotonic() - attempt_start) * 1000,
                ),
            )

            finalize_agent_experience(attempt_id)

            if chrome_proc:
                browser_manager.cleanup_worker(worker_id, chrome_proc)

        jobs_done += 1

        if target_url:
            break

    dashboard.update_state(
        worker_id,
        status="done",
        last_action=(
            "token exhausted"
            if control.quota_exhausted.is_set()
            else "finished"
        ),
    )

    return applied, failed
