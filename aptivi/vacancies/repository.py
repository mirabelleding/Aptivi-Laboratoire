from datetime import datetime, timezone

from sqlalchemy import Connection, and_, func, select, true
from sqlalchemy.dialects.sqlite import insert

from aptivi.domain.acquire.requirements import needs_enrichment, ready_for_scoring
from aptivi.vacancies.employers import employer_name
from aptivi.vacancies.exclusions import EmployerExclusions
from aptivi.vacancies.fit import fit_score_expression, scoring_weights, with_fit_score
from aptivi.vacancies.observations import DiscoveryBatch
from aptivi.vacancies.queue import prepare_work_queue
from aptivi.vacancies.reconciliation import (
    JobReconciliationError,
    matching_ids,
    reconcile_batch,
    record_source,
    reserve_writer,
)
from aptivi.vacancies.schema import (
    applications,
    enrichment,
    identity_holds,
    job_sources,
    job_state,
    scores,
)
from aptivi.vacancies.schema import (
    jobs as jobs_table,
)


def upsert_application(
    conn: Connection,
    job_id: int,
    values: dict,
    *,
    count_attempt: bool = False,
) -> None:
    """Persist application state without overwriting unrelated fields."""
    initial = dict(values)
    updates = dict(values)

    if count_attempt:
        initial["apply_attempts"] = 1
        updates["apply_attempts"] = (
            applications.c.apply_attempts + 1
        )
    conn.execute(
        insert(applications)
        .values(
            job_id=job_id,
            **initial,
        )
        .on_conflict_do_update(
            index_elements=[applications.c.job_id],
            set_=updates,
        ),
    )


def get_stats(
    conn: Connection,
    *,
    min_score: int = 7,
) -> dict:
    """Return unique vacancy, source and eligibility counts."""
    from aptivi.config.loaders import load_search_config

    search = load_search_config()
    weights = scoring_weights(search)
    queue = with_fit_score(prepare_work_queue(conn, search), weights)
    fit_score = fit_score_expression(scores.c, weights)
    stats = {}
    stats["total"] = conn.scalar(
        select(
            func.count()
        )
        .select_from(jobs_table),
    )

    stats["identity_conflicts"] = conn.scalar(
        select(func.count()).select_from(identity_holds),
    )
    stats["source_records"] = conn.scalar(
        select(func.count()).select_from(job_sources),
    )
    stats["active_vacancies"] = conn.scalar(
        select(func.count())
        .select_from(jobs_table)
        .where(jobs_table.c.is_active == 1),
    )

    stats["excluded_by_employer"] = (
        stats["active_vacancies"]
        - conn.scalar(
            select(
                func.count()
            )
            .select_from(
                prepare_work_queue(
                    conn, search, include_identity_holds=True,
                )
            )
        )
    )
    count = func.count()
    stats["by_site"] = [
        (site, total)
        for site, total in conn.execute(
            select(
                jobs_table.c.site,
                count,
            )
            .group_by(jobs_table.c.site)
            .order_by(
                count.desc()
            ),
        )
    ]

    stats["pending_detail"] = conn.scalar(
        select(
            func.count(),
        )
        .select_from(queue)
        .where(
            needs_enrichment(queue.c)
        ),
    )

    stats["with_description"] = conn.scalar(
        select(
            func.count()
        )
        .select_from(enrichment)
        .where(
            enrichment.c.description_complete == 1
        ),
    )

    stats["detail_errors"] = conn.scalar(
        select(
            func.count(),
        )
        .select_from(enrichment)
        .where(
            enrichment.c.detail_error.is_not(None)
        ),
    )

    stats["scored"] = conn.scalar(
        select(
            func.count()
        )
        .select_from(scores)
        .where(
            fit_score.is_not(None)
        ),
    )

    stats["unscored"] = conn.scalar(
        select(
            func.count()
        )
        .select_from(queue)
        .where(
            ready_for_scoring(queue.c),
            queue.c.fit_score.is_(None),
        ),
    )

    dist_rows = conn.execute(
        select(
            fit_score,
            func.count(),
            func.count(applications.c.applied_at),
        )
        .select_from(scores)
        .outerjoin(
            applications,
            applications.c.job_id == scores.c.job_id,
        )
        .where(
            fit_score.is_not(None)
        )
        .group_by(fit_score)
        .order_by(
            fit_score.desc()
        ),
    ).all()

    stats["score_distribution"] = [
        (score, total)
        for score, total, _ in dist_rows
    ]

    stats["applied_score_distribution"] = [
        (score, applied)
        for score, _, applied in dist_rows
    ]

    stats["applied"] = conn.scalar(
        select(
            func.count(),
        )
        .select_from(applications)
        .where(
            applications.c.applied_at.is_not(None)
        ),
    )

    application_counts = dict(
        conn.execute(
            select(
                applications.c.apply_status,
                func.count(),
            )
            .where(
                applications.c.apply_status.is_not(None)
            )
            .group_by(applications.c.apply_status)
            .order_by(applications.c.apply_status),
        ).all()
    )
    stats["application_counts"] = application_counts

    for status in (
        "failed",
        "excluded",
        "needs_review",
        "human_required",
        "manual",
    ):
        stats[status] = application_counts.get(status, 0)
    stats["ready_to_apply"] = conn.scalar(
        select(
            func.count(),
        )
        .select_from(queue)
        .where(
            queue.c.apply_status.is_(None),
            queue.c.applied_at.is_(None),
            queue.c.fit_score >= min_score,
            ready_for_scoring(queue.c),
        ),
    )

    return stats


def store_jobs(
    conn: Connection,
    jobs: list[dict],
    site: str,
    strategy: str,
    search_cfg: dict | None = None,
    *,
    batch: DiscoveryBatch | None = None,
) -> tuple[int, int]:
    """Store source records; the caller owns the transaction."""
    now = datetime.now(timezone.utc).isoformat()
    exclusions = EmployerExclusions(search_cfg)
    records = []

    for job in jobs:
        url = job.get("url")
        employer = employer_name(job.get("employer") or job.get("company"))

        if not url:
            continue

        remember_employer(conn, url, employer)

        if exclusions.matches(employer):
            continue

        records.append({
            **job,
            "url": url,
            "employer": employer,
            "site": site,
            "strategy": strategy,
            "discovered_at": now,
            "description_complete": int(
                bool(
                    job.get("description_complete")
                    and job.get("description")
                ),
            ),
        })

    return reconcile_batch(conn, records, batch=batch)


def get_jobs_by_stage(
    conn: Connection,
    stage: str = "discovered",
    min_score: int | None = None,
    limit: int = 100,
) -> list[dict]:
    """Fetch source records or eligible canonical representatives by stage."""
    table = (
        prepare_work_queue(conn)
        if stage.startswith("pending_")
        else job_state
    )
    derive_fit = stage not in {"pending_score", "pending_detail"}

    if derive_fit:
        table = with_fit_score(table)

    c = table.c
    complete = and_(
        c.suitability_score.is_not(None),
        c.desirability_score.is_not(None),
    )
    threshold = 7 if min_score is None else min_score

    conditions = {
        "discovered": true(),
        "pending_detail": needs_enrichment(c),
        "enriched": c.description_complete == 1,
        "pending_score": and_(
            ready_for_scoring(c),
            ~complete,
        ),
        "scored": complete,
        "pending_apply": and_(
            c.applied_at.is_(None),
            c.apply_status.is_(None),
            ready_for_scoring(c),
        ),
        "applied": c.applied_at.is_not(None),
    }

    stmt = (
        select(table)
        .where(
            conditions.get(
                stage,
                true(),
            )
        )
        .order_by(c.discovered_at.desc())
    )

    if derive_fit:
        stmt = stmt.order_by(None).order_by(
            c.fit_score.desc().nulls_last(),
            c.discovered_at.desc(),
        )

    if stage == "pending_apply":
        stmt = stmt.where(c.fit_score >= threshold)

    if (
        min_score is not None
        and stage in {"scored", "applied"}
    ):
        stmt = stmt.where(c.fit_score >= min_score)

    if limit > 0:
        stmt = stmt.limit(limit)

    return [
        dict(row)
        for row in conn.execute(stmt).mappings()
    ]


def remember_employer(
    conn: Connection,
    url: str,
    name: object,
    *,
    authoritative: bool = False,
) -> None:
    """Backfill a rediscovered row without changing its application history."""

    if not (name := employer_name(name)):
        return

    reserve_writer(conn)
    record = {"url": url, "employer": name}

    try:
        ids = matching_ids(conn, record)

    except JobReconciliationError:
        return

    if len(ids) != 1:
        return

    job_id = next(iter(ids))
    expression = (
        name
        if authoritative
        else func.coalesce(func.nullif(jobs_table.c.employer, ""), name)
    )
    conn.execute(
        jobs_table.update()
        .where(jobs_table.c.job_id == job_id)
        .values(employer=expression),
    )
    record_source(conn, job_id, record)
