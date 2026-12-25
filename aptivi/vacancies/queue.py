from sqlalchemy import Connection, Subquery, or_, select

from aptivi.vacancies.canonical import url_key
from aptivi.vacancies.exclusions import EmployerExclusions
from aptivi.vacancies.schema import (
    identity_holds,
    job_sources,
    job_state,
    jobs,
)


def prepare_work_queue(
    conn: Connection,
    search: dict | None = None,
    *,
    include_identity_holds: bool = False,
) -> Subquery:
    """Read persisted unique vacancies; no identity-index reconstruction."""
    exclusions = EmployerExclusions(search)
    stmt = select(job_state).where(job_state.c.is_active == 1)

    if not include_identity_holds:
        held = (
            select(1)
            .select_from(identity_holds)
            .where(identity_holds.c.source_url == job_state.c.url)
            .correlate(job_state)
            .exists()
        )
        held_alias = (
            select(1)
            .select_from(job_sources)
            .join(
                identity_holds,
                identity_holds.c.source_url == job_sources.c.source_url,
            )
            .where(job_sources.c.job_id == job_state.c.job_id)
            .correlate(job_state)
            .exists()
        )
        stmt = stmt.where(~held, ~held_alias)

    if exclusions.names:
        names = set(
            conn.scalars(
                select(jobs.c.employer)
                .where(jobs.c.employer.is_not(None)).distinct(),
            ),
        )
        names.update(
            conn.scalars(
                select(job_sources.c.employer)
                .where(job_sources.c.employer.is_not(None)).distinct(),
            ),
        )
        excluded = [name for name in names if exclusions.matches(name)]

        if excluded:
            alias_excluded = (
                select(1)
                .select_from(job_sources)
                .where(
                    job_sources.c.job_id == job_state.c.job_id,
                    job_sources.c.employer.in_(excluded),
                )
                .correlate(job_state)
                .exists()
            )
            stmt = stmt.where(
                or_(
                    job_state.c.employer.is_(None),
                    job_state.c.employer.not_in(excluded),
                ),
                ~alias_excluded,
            )

    return stmt.subquery("eligible_jobs_work_queue")


def is_current_work_item(conn: Connection, url: str) -> bool:
    queue = prepare_work_queue(conn)

    return conn.scalar(
        select(queue.c.job_id).where(queue.c.url == url),
    ) is not None


def resolve_target(conn: Connection, target: str) -> str | None:
    """Resolve an exact source alias or a strong vacancy identity."""
    key = url_key(target)
    direct = conn.scalars(
        select(job_state.c.url)
        .where(
            or_(
                job_state.c.url == target,
                job_state.c.application_url == target,
            ),
        ),
    ).all()
    c = job_sources.c
    conditions = [c.source_url == target, c.application_url == target]

    if key:
        conditions.extend((c.source_key == key, c.application_key == key))

    aliases = conn.scalars(
        select(jobs.c.url)
        .join(job_sources, jobs.c.job_id == c.job_id)
        .where(or_(*conditions)),
    ).all()
    matches = set(direct + aliases)

    return next(iter(matches)) if len(matches) == 1 else None
