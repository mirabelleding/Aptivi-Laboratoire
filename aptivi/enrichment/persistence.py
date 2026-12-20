from sqlalchemy import Connection, select
from sqlalchemy.dialects.sqlite import insert

from aptivi.vacancies.queue import prepare_work_queue
from aptivi.vacancies.repository import remember_employer
from aptivi.vacancies.schema import enrichment
from aptivi.vacancies.schema import jobs as jobs_table

SKIP_DETAIL_SITES = {"glassdoor", "google", "Workopolis"}


def pending_detail_jobs(
    conn: Connection,
    attempted: set[str] | None = None,
) -> list:
    queue = prepare_work_queue(conn)
    c = queue.c

    rows = conn.execute(
        select(c.url, c.title, c.site)
        .where(
            c.detail_scraped_at.is_(None),
            c.site.not_in(SKIP_DETAIL_SITES),
        )
        .order_by(c.site),
    ).all()

    return [
        row for row in rows
        if attempted is None
        or row.url not in attempted
    ]


def persist_detail(
    conn: Connection,
    url: str,
    result: dict,
    values: dict,
) -> None:
    with conn.begin():
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        remember_employer(
            conn, url,
            result.get("employer"),
            authoritative=True,
        )
        job_id = conn.scalar(
            select(jobs_table.c.job_id)
            .where(jobs_table.c.url == url),
        )

        if job_id is not None:
            conn.execute(
                insert(enrichment)
                .values(job_id=job_id, **values)
                .on_conflict_do_update(
                    index_elements=[enrichment.c.job_id],
                    set_=values,
                ),
            )
