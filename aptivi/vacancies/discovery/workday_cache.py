from __future__ import annotations

import json
import time

from sqlalchemy import Connection, select
from sqlalchemy.dialects.sqlite import insert

from aptivi.vacancies.storage.schema import workday_detail_cache


def identity(employer, job):
    return json.dumps(
        [
            employer["base_url"],
            employer["tenant"],
            employer["site_id"],
            job["external_path"],
        ],
        separators=(",", ":"),
    )


def signature(job):
    # postedOn is relative (e.g. 'Posted Yesterday'), not a version identifier.
    return json.dumps(
        [job.get("title"), job.get("location")],
        separators=(",", ":"),
    )


def load(
    conn: Connection,
    employer: dict,
    job: dict,
    hours: float,
) -> dict | None:
    if not hours:
        return None
    c = workday_detail_cache.c
    detail = conn.scalar(
        select(c.detail)
        .where(
            c.identity == identity(employer, job),
            c.signature == signature(job),
            c.fetched_at >= time.time() - hours * 3600,
        ),
    )

    return json.loads(detail) if detail is not None else None


def save(
    conn: Connection,
    employer: dict,
    job: dict,
    detail: dict,
) -> None:
    stmt = (
        insert(workday_detail_cache)
        .values(
            identity=identity(employer, job),
            signature=signature(job),
            fetched_at=time.time(),
            detail=json.dumps(detail),
        )
    )

    conn.execute(
        stmt.on_conflict_do_update(
            index_elements=[workday_detail_cache.c.identity],
            set_=dict(
                signature=stmt.excluded.signature,
                fetched_at=stmt.excluded.fetched_at,
                detail=stmt.excluded.detail,
            ),
        ),
    )
