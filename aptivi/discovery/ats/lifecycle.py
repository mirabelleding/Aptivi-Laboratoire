from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone

from sqlalchemy import Connection, and_, case, func, or_, select
from sqlalchemy.dialects.sqlite import insert

from aptivi.vacancies.identity import ats_identity
from aptivi.vacancies.schema import (
    ats_board_health,
    enrichment,
    jobs,
    scores,
)


def timestamp(value):
    """Convert provider timestamps to UTC ISO-8601; never invent missing dates."""

    if value is None or isinstance(value, bool):
        return None

    try:
        if isinstance(value, (int, float)):
            dt = datetime.fromtimestamp(
                value / 1000 if value > 10**11 else value,
                timezone.utc,
            )

        else:
            dt = datetime.fromisoformat(
                value.replace("Z", "+00:00")
            )

        if dt.tzinfo is None:
            return None

        return dt.astimezone(timezone.utc).isoformat()

    except (
        AttributeError,
        ValueError,
        OverflowError,
        OSError,
        TypeError,
    ):
        return None


def fresh_enough(job, hours, now=None):
    if not hours or not job.get("posted_at"):
        return True

    now = now or datetime.now(timezone.utc)

    return (
        datetime.fromisoformat(job["posted_at"])
        >= now - timedelta(hours=hours)
    )


def posting_key(job):
    return (
        ats_identity(
            job.get("application_url"),
        )
        or ats_identity(
            job.get("url"),
        )
        or job["url"]
    )


def record_health(
    conn: Connection,
    provider: str,
    board,
    company,
    *,
    postings=None,
    error=None,
    now=None,
):
    now = now or datetime.now(timezone.utc).isoformat()
    success = error is None
    table = ats_board_health
    stmt = (
        insert(table)
        .values(
            provider=provider,
            board=board,
            company=company,
            last_checked_at=now,
            last_success_at=now if success else None,
            status="ok" if success else "failed",
            consecutive_failures=0 if success else 1,
            postings=postings,
            error=error,
        )
    )
    c, incoming = table.c, stmt.excluded

    conn.execute(
        stmt.on_conflict_do_update(
            index_elements=[c.provider, c.board],
            set_=dict(
                company=incoming.company,
                last_checked_at=incoming.last_checked_at,
                last_success_at=func.coalesce(
                    incoming.last_success_at,
                    c.last_success_at,
                ),
                status=incoming.status,
                consecutive_failures=case(
                    (incoming.status == "ok", 0),
                    else_=c.consecutive_failures + 1,
                ),
                postings=func.coalesce(incoming.postings, c.postings),
                error=incoming.error,
            ),
        ),
    )

def backfill_board(conn: Connection, provider: str, board: str):
    """Associate legacy ATS rows only when their URL proves board identity."""

    for url, app_url in conn.execute(
        select(jobs.c.url, enrichment.c.application_url)
        .outerjoin(enrichment, jobs.c.job_id == enrichment.c.job_id)
        .where(
            jobs.c.strategy == f"{provider}_api",
            jobs.c.ats_board.is_(None),
        ),
    ):
        key = ats_identity(app_url) or ats_identity(url)

        if not key:
            continue
        parts = key.split(":")

        if provider == "greenhouse":
            matches = (
                len(parts) == 4
                and parts[0] == provider
                and parts[2] == board.casefold()
                and parts[1] == "global"
            )

        else:
            prefix = (
                "lever-eu"
                if provider == "lever" and board.startswith("eu:")
                else provider
            )

            slug = (
                board.removeprefix("eu:")
                if prefix == "lever-eu"
                else board
            )

            matches = (
                len(parts) == 3
                and parts[0] == prefix
                and parts[1] == slug.casefold()
            )

        if matches:
            conn.execute(
                jobs.update()
                .where(jobs.c.url == url)
                .values(
                    ats_provider=provider,
                    ats_board=board,
                    ats_job_key=key,
                ),
            )


def reconcile_snapshot(
    conn: Connection,
    rows: list[dict],
    matches: list[dict],
    company: str,
    provider: str,
    board: str,
    *,
    missing_threshold: int = 2,
    now: str | None = None,
) -> tuple[int, int]:
    """
    Reconcile a complete board under a caller-owned immediate transaction.

    Existing records are refreshed independently of current search criteria.
    Only matching new records are inserted.
    """

    if missing_threshold < 1:
        raise ValueError("missing_threshold must be positive")
    now = now or datetime.now(timezone.utc).isoformat()
    keys = [posting_key(j) for j in rows]
    seen = set(keys)

    if len(keys) != len(seen):
        raise ValueError("duplicate posting identities in board snapshot")
    match_urls = {j["url"] for j in matches}
    new = existing = 0
    c = jobs.c
    backfill_board(conn, provider, board)

    for job, key in zip(rows, keys):
        desc = job.get("full_description")
        digest = (
            hashlib.sha256(
                desc.encode(),
            ).hexdigest()
            if desc
            else None
        )

        board_condition = and_(
            c.ats_provider == provider,
            c.ats_board == board,
        )

        values = dict(
            ats_provider=provider,
            ats_board=board,
            ats_job_key=key,
            employer=company,
            posted_at=func.coalesce(
                job.get("posted_at"),
                c.posted_at,
            ),
            source_updated_at=func.coalesce(
                job.get("source_updated_at"),
                c.source_updated_at,
            ),
            last_seen_at=now,
            last_checked_at=now,
            is_active=1,
            closed_at=None,
            ats_missing_count=0,
            source_content_hash=func.coalesce(
                digest,
                c.source_content_hash,
            ),
        )

        ids = conn.scalars(
            jobs.update()
            .where(
                or_(
                    and_(board_condition, c.ats_job_key == key),
                    and_(
                        c.url == job["url"],
                        or_(
                            c.ats_provider.is_(None),
                            board_condition,
                        ),
                    ),
                ),
            )
            .values(**values)
            .returning(c.job_id),
        ).all()

        for job_id in ids:
            _refresh_enrichment(conn, job_id, job, now)

        if job["url"] not in match_urls:
            continue

        if ids:
            existing += 1
            continue
        job_id = conn.scalar(
            insert(jobs)
            .values(
                url=job["url"],
                title=job["title"],
                description=desc[:500] if desc else None,
                location=job.get("location"),
                site=company,
                strategy=f"{provider}_api",
                discovered_at=now,
                ats_provider=provider,
                ats_board=board,
                ats_job_key=key,
                posted_at=job.get("posted_at"),
                source_updated_at=job.get("source_updated_at"),
                last_seen_at=now,
                last_checked_at=now,
                source_content_hash=digest,
                employer=company,
            )
            .on_conflict_do_nothing(index_elements=[c.url])
            .returning(c.job_id),
        )

        if job_id is None:
            existing += 1
            continue
        conn.execute(
            enrichment.insert()
            .values(
                job_id=job_id,
                full_description=desc,
                application_url=job["application_url"],
                detail_scraped_at=now if desc else None,
            ),
        )
        new += 1

    missing = [
        (job_id, count)
        for job_id, key, count in conn.execute(
            select(c.job_id, c.ats_job_key, c.ats_missing_count)
            .where(
                c.ats_provider == provider,
                c.ats_board == board,
                c.is_active == 1,
            ),
        )
        if key and key not in seen
    ]

    for job_id, count in missing:
        count += 1
        closed = count >= missing_threshold
        conn.execute(
            jobs.update()
            .where(c.job_id == job_id)
            .values(
                last_checked_at=now,
                ats_missing_count=count,
                is_active=int(not closed),
                closed_at=now if closed else None,
            ),
        )
    record_health(
        conn,
        provider,
        board,
        company,
        postings=len(rows),
        now=now,
    )

    return new, existing


def _refresh_enrichment(
    conn: Connection,
    job_id: int,
    job: dict,
    now: str,
) -> None:
    """Preserve the descriptions of previously scored vacancies."""
    desc = job.get("full_description")
    has_score = conn.scalar(
        select(scores.c.job_id)
        .where(
            scores.c.job_id == job_id,
            scores.c.suitability_score.is_not(None),
            scores.c.desirability_score.is_not(None),
        ),
    ) is not None
    c = enrichment.c
    stmt = (
        insert(enrichment)
        .values(
            job_id=job_id,
            full_description=None if has_score else desc,
            application_url=job.get("application_url"),
            detail_scraped_at=now if desc is not None else None,
        )
    )

    conn.execute(
        stmt.on_conflict_do_update(
            index_elements=[c.job_id],
            set_=dict(
                full_description=(
                    c.full_description
                    if has_score
                    else func.coalesce(desc, c.full_description)
                ),
                application_url=func.coalesce(
                    stmt.excluded.application_url,
                    c.application_url,
                ),
                detail_scraped_at=(
                    func.coalesce(c.detail_scraped_at, now)
                    if desc is not None
                    else c.detail_scraped_at
                ),
            ),
        ),
    )
