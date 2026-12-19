import os
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from sqlalchemy import Connection, and_, func, or_, select

from aptivi.automation.integrations.recruitment_mail import (
    register_employer_claim_predicate,
)
from aptivi.runtime.config import loaders as config_loaders
from aptivi.runtime.config import settings as config_settings
from aptivi.vacancies.canonical import resolve_target
from aptivi.vacancies.exclusions import prepare_work_queue
from aptivi.vacancies.identity import register_identity_claim_predicate
from aptivi.vacancies.storage._database import pipeline_connection
from aptivi.vacancies.storage.repository import upsert_application
from aptivi.vacancies.storage.schema import (
    applications,
    job_state,
    jobs,
)


def acquire_job(
    target_url: str | None = None,
    min_score: int = 7,
    worker_id: int = 0,
    dry_run: bool = False,
) -> dict | None:
    with pipeline_connection() as conn, conn.begin():
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        queue = prepare_work_queue(conn)
        c = queue.c

        register_identity_claim_predicate(conn)
        register_employer_claim_predicate(
            conn,
            enabled=(
                os.getenv("APTIVI_GMAIL_ENABLED", "false").lower()
                == "true"
            ),
        )
        register_ats_claim_predicate(conn)

        stmt = (
            select(
                c.job_id,
                c.url,
                c.title,
                c.site,
                c.employer,
                c.application_url,
                c.fit_score,
                c.location,
                c.full_description,
                c.apply_status,
                c.last_attempted_at,
            )
            .where(
                c.applied_at.is_(None),
                func.unique_application_candidate(
                    c.url,
                    c.application_url,
                ),
                func.unique_employer_candidate(
                    c.url,
                    c.application_url,
                    c.site,
                ),
                func.available_ats_candidate(
                    c.url,
                    c.application_url,
                ),
            )
        )

        if target_url:
            target = resolve_target(conn, target_url)

            if not target:
                conn.rollback()

                return None
            stmt = stmt.where(
                c.url == target,
                or_(
                    c.apply_status.is_(None),
                    c.apply_status.in_(("failed", "dry_run")),
                ),
            )

        else:
            blocked_sites, blocked_patterns = (
                config_loaders.load_blocked_sites()
            )
            retry_before = (
                datetime.now(timezone.utc) - timedelta(minutes=30)
            ).isoformat()
            ready_status = c.apply_status.is_(None)

            if not dry_run:
                ready_status = or_(
                    ready_status,
                    c.apply_status == "dry_run",
                )
            stmt = stmt.where(
                or_(
                    ready_status,
                    and_(
                        c.apply_status == "failed",
                        or_(
                            c.last_attempted_at.is_(None),
                            c.last_attempted_at <= retry_before,
                        ),
                    ),
                ),
                c.apply_attempts
                < config_settings.DEFAULTS["max_apply_attempts"],
                c.fit_score >= min_score,
            )

            if blocked_sites:
                stmt = stmt.where(
                    c.site.not_in(blocked_sites),
                )

            for pattern in blocked_patterns:
                stmt = stmt.where(
                    c.url.not_like(pattern),
                )
            stmt = stmt.order_by(
                func.random(),
            )

        row = conn.execute(
            stmt.limit(1),
        ).mappings().first()

        if row is None:
            conn.rollback()

            return None
        job = dict(row)
        job_id = job.pop("job_id")
        now = datetime.now(timezone.utc).isoformat()
        upsert_application(
            conn,
            job_id,
            {
                "apply_status": "in_progress",
                "agent_id": f"worker-{worker_id}",
                "last_attempted_at": now,
            },
        )

        return job


def mark_result(
    url: str,
    status: str,
    error: str | None = None,
    duration_ms: int | None = None,
    task_id: str | None = None,
) -> None:
    values = {
        "apply_status": status,
        "apply_error": (
            None
            if status in ("dry_run", "applied")
            else error or "unknown"
        ),
        "agent_id": None,
        "apply_duration_ms": duration_ms,
        "apply_task_id": task_id,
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
            upsert_application(
                conn,
                job_id,
                values,
                count_attempt=status != "dry_run",
            )


def release_lock(url: str) -> None:
    with pipeline_connection() as conn, conn.begin():
        conn.execute(
            applications.update()
            .where(
                applications.c.job_id == (
                    select(jobs.c.job_id)
                    .where(jobs.c.url == url)
                    .scalar_subquery()
                ),
                applications.c.apply_status == "in_progress",
            )
            .values(
                apply_status=None,
                agent_id=None,
            ),
        )


def release_quota_job(
    job: dict,
    *,
    submission_uncertain: bool = False,
) -> None:
    """Release a claim without recording quota exhaustion as a job failure."""
    values = {"agent_id": None}

    if submission_uncertain:
        values.update(
            apply_status="needs_review",
            apply_error="submission_uncertain",
        )

    else:
        values.update(
            apply_status=job.get("apply_status"),
            last_attempted_at=job.get("last_attempted_at"),
        )

    with pipeline_connection() as conn, conn.begin():
        conn.execute(
            applications.update()
            .where(
                applications.c.job_id == (
                    select(jobs.c.job_id)
                    .where(jobs.c.url == job["url"])
                    .scalar_subquery()
                ),
                applications.c.apply_status == "in_progress",
            )
            .values(**values),
        )


_ATS_DOMAINS = {
    "greenhouse": ("greenhouse.io", "greenhouse.com"),
    "lever": ("lever.co",),
    "ashby": ("ashbyhq.com",),
    "workday": ("myworkdayjobs.com", "myworkday.com"),
    "icims": ("icims.com",),
    "smartrecruiters": ("smartrecruiters.com",),
    "taleo": ("taleo.net",),
    "successfactors": ("successfactors.com", "successfactors.eu"),
    "workable": ("workable.com",),
}


def ats_provider(
    url: str | None,
    application_url: str | None = None,
) -> str:
    """Group by actual application destination, not discovery source."""

    try:
        parsed = urlsplit(application_url or url or "")
        host = (parsed.hostname or "").casefold().rstrip(".")

    except ValueError:
        return "unknown"

    if parsed.scheme not in ("http", "https"):
        return "unknown"

    for provider, domains in _ATS_DOMAINS.items():
        if any(
            host == domain or host.endswith("." + domain)
            for domain in domains
        ):
            return provider

    # Unknown destinations share a conservative capacity of one.
    return "unknown"


def register_ats_claim_predicate(conn: Connection) -> None:
    """
    Register the provider claim predicate under BEGIN IMMEDIATE.

    All callers must claim their selected job in the same transaction.
    """
    active = {
        ats_provider(url, application_url)
        for url, application_url in conn.execute(
            select(
                job_state.c.url,
                job_state.c.application_url,
            )
            .where(job_state.c.apply_status == "in_progress"),
        )
    }

    def available(
        url: str | None,
        application_url: str | None,
    ) -> bool:
        return ats_provider(url, application_url) not in active

    conn.connection.driver_connection.create_function(
        "available_ats_candidate",
        2,
        available,
        deterministic=True,
    )
