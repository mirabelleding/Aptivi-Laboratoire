import json
import re
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from aptivi.automation.ai.agents.mcp import _make_mcp_config
from aptivi.automation.apply.execution.scheduling import (
    acquire_job,
    release_quota_job,
)
from aptivi.automation.apply.prompt import builder as prompt_mod
from aptivi.runtime.config import loaders as config_loaders
from aptivi.runtime.config import paths as config_paths
from aptivi.runtime.infrastructure.browser import BASE_CDP_PORT
from aptivi.runtime.infrastructure.security import (
    known_secrets,
    private_write_text,
    redact_secrets,
)
from aptivi.vacancies.storage._database import pipeline_connection
from aptivi.vacancies.storage.repository import upsert_application
from aptivi.vacancies.storage.schema import applications, jobs


def gen_prompt(
    target_url: str,
    min_score: int = 7,
    worker_id: int = 0,
    dry_run: bool = False,
) -> Path | None:
    """
    Generate a prompt file and print the agent CLI command for manual debugging.

    Returns:
        Path to the generated prompt file, or None if no job found.
    """
    job = acquire_job(
        target_url=target_url,
        min_score=min_score,
        worker_id=worker_id,
        dry_run=dry_run,
    )

    if not job:
        return None

    try:
        profile = config_loaders.load_profile()

        diagnostic_profile = {
            **profile,
            "portal_credentials": {
                **profile.get("portal_credentials", {}),
                "password": "",
            },
        }

        prompt = prompt_mod.build_prompt(
            job=job,
            profile=diagnostic_profile,
            dry_run=dry_run,
        )

        prompt = redact_secrets(
            prompt,
            known_secrets(profile),
        )

    finally:
        # Restore the previous claim state; a diagnostic is not an attempt.
        release_quota_job(job)

    config_paths.ensure_dirs()

    site_slug = re.sub(
        r"[^\w-]+",
        "_",
        job.get("site") or "unknown",
    )[:20]

    title_slug = re.sub(
        r"[^\w-]+",
        "_",
        job["title"],
    )[:30]

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")

    prompt_file = (
        config_paths.LOG_DIR
        / f"prompt_{stamp}_{site_slug}_{title_slug}.txt"
    )
    private_write_text(prompt_file, prompt)

    port = BASE_CDP_PORT + worker_id

    mcp_path = config_paths.APP_DIR / f".mcp-apply-{worker_id}.json"

    private_write_text(
        mcp_path,
        json.dumps(
            _make_mcp_config(port),
        ),
    )

    return prompt_file


def mark_job(
    url: str,
    status: str,
    reason: str | None = None,
) -> None:
    """
    Manually mark a job's apply status in the database.

    Args:
        url: Job URL to mark.
        status: Either 'applied' or 'failed'.
        reason: Failure reason (only for status='failed').
    """
    values = {
        "apply_status": status,
        "apply_error": (
            None if status == "applied" else reason or "manual"
        ),
        "agent_id": None,
    }

    if status == "applied":
        values["applied_at"] = datetime.now(timezone.utc).isoformat()

    with pipeline_connection() as conn, conn.begin():
        conn.exec_driver_sql("BEGIN IMMEDIATE")

        job_id = conn.scalar(
            select(jobs.c.job_id)
            .where(jobs.c.url == url),
        )

        if job_id is not None:
            upsert_application(conn, job_id, values)


def reset_failed() -> int:
    """Reset all failed jobs so they can be retried."""
    with pipeline_connection() as conn, conn.begin():
        result = conn.execute(
            applications.update()
            .where(applications.c.apply_status == "failed")
            .values(
                apply_status=None,
                apply_error=None,
                apply_attempts=0,
                agent_id=None,
            ),
        )

        return result.rowcount
