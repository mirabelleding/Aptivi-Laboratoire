from sqlalchemy import Connection, Subquery, or_, select

from aptivi.vacancies.canonical import refresh_canonical_jobs, url_key
from aptivi.vacancies.exclusions import EmployerExclusions
from aptivi.vacancies.schema import (
    canonical_vacancies,
    job_aliases,
    job_state,
    jobs,
)


def prepare_work_queue(
    conn: Connection,
    search: dict | None = None,
) -> Subquery:
    """Return the policy-filtered queue for the caller's transaction."""
    refresh_canonical_jobs(conn)
    exclusions = EmployerExclusions(search)
    stmt = (
        select(
            job_state,
            canonical_vacancies.c.canonical_id,
        )
        .join(
            canonical_vacancies,
            canonical_vacancies.c.representative_job_id
            == job_state.c.job_id,
        )
        .where(
            canonical_vacancies.c.is_active == 1
        )
    )

    if exclusions.names:
        # Normalize each distinct observed name once. The resulting query has
        # no connection-local SQL function or temporary view dependencies.
        excluded = [
            name for name in conn.scalars(
                select(jobs.c.employer)
                .where(jobs.c.employer.is_not(None))
                .distinct(),
            )
            if exclusions.matches(name)
        ]

        if excluded:
            excluded_alias = (
                select(1)
                .select_from(job_aliases)
                .join(
                    jobs,
                    jobs.c.job_id == job_aliases.c.job_id,
                )
                .where(
                    job_aliases.c.canonical_id
                    == canonical_vacancies.c.canonical_id,
                    jobs.c.employer.in_(excluded),
                )
                .correlate(canonical_vacancies)
                .exists()
            )
            stmt = stmt.where(~excluded_alias)

    return stmt.subquery("eligible_jobs_work_queue")


def is_current_work_item(conn: Connection, url: str) -> bool:
    """Recheck eligibility before costly processing."""

    queue = prepare_work_queue(conn)

    return conn.scalar(
        select(queue.c.job_id)
        .where(queue.c.url == url),
    ) is not None


def resolve_target(conn: Connection, target: str) -> str | None:
    """Resolve an exact source alias or a strong vacancy identity."""

    refresh_canonical_jobs(conn)
    representative = jobs.alias("representative")
    stmt = (
        select(representative.c.url)
        .select_from(canonical_vacancies)
        .join(
            representative,
            representative.c.job_id
            == canonical_vacancies.c.representative_job_id,
        )
    )

    exact = conn.scalars(
        stmt.join(
            job_aliases,
            job_aliases.c.canonical_id
            == canonical_vacancies.c.canonical_id,
        )
        .join(
            job_state,
            job_state.c.job_id == job_aliases.c.job_id,
        )
        .where(
            or_(
                job_state.c.url == target,
                job_state.c.application_url == target,
            ),
        )
        .distinct(),
    ).all()

    if len(exact) == 1:
        return exact[0]

    if exact:
        return None
    key = url_key(target)

    if not key:
        return None

    return conn.scalar(
        stmt.where(canonical_vacancies.c.canonical_id == key),
    )
