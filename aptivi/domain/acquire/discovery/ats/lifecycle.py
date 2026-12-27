from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone

from sqlalchemy import Connection, case, func, select
from sqlalchemy.dialects.sqlite import insert

from aptivi.vacancies.identity import ats_identity
from aptivi.vacancies.observations import DiscoveryBatch
from aptivi.vacancies.reconciliation import (
    JobReconciliationError,
    matching_ids,
    reconcile_batch,
)
from aptivi.vacancies.schema import (
    ats_board_health,
    jobs,
)


def timestamp(value):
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
            set_={
                "company": incoming.company,
                "last_checked_at": incoming.last_checked_at,
                "last_success_at": func.coalesce(
                    incoming.last_success_at,
                    c.last_success_at,
                ),
                "status": incoming.status,
                "consecutive_failures": case(
                    (incoming.status == "ok", 0),
                    else_=c.consecutive_failures + 1,
                ),
                "postings": func.coalesce(incoming.postings, c.postings),
                "error": incoming.error,
            },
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
    batch: DiscoveryBatch | None = None,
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
    records = []
    c = jobs.c

    for job, key in zip(rows, keys):
        desc = job.get("description")
        digest = (
            hashlib.sha256(
                desc.encode(),
            ).hexdigest()
            if desc
            else None
        )

        record = {
            "url": job["url"],
            "title": job["title"],
            "description": desc,
            "description_complete": int(bool(desc)),
            "application_url": job["application_url"],
            "location": job.get("location"),
            "site": company,
            "strategy": f"{provider}_api",
            "discovered_at": now,
            "employer": company,
            "ats_provider": provider,
            "ats_board": board,
            "ats_job_key": key,
            "posted_at": job.get("posted_at"),
            "source_updated_at": job.get("source_updated_at"),
            "last_seen_at": now,
            "last_checked_at": now,
            "is_active": 1,
            "closed_at": None,
            "ats_missing_count": 0,
            "source_content_hash": digest,
        }

        if job["url"] in match_urls:
            records.append(record)

        else:
            try:
                if matching_ids(conn, record):
                    records.append(record)

            except JobReconciliationError:
                # Conflicting observed identities must be retained for review.
                records.append(record)

    new, existing = reconcile_batch(
        conn,
        [record for record in records if record["url"] in match_urls],
        batch=batch,
    )
    reconcile_batch(
        conn,
        [record for record in records if record["url"] not in match_urls],
        batch=batch,
        discovery=False,
    )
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
