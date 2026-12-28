from sqlalchemy import Connection, or_, select
from sqlalchemy.exc import CompileError

from aptivi.domain.acquire.requirements import (
    missing_fields,
    needs_enrichment,
    valid_destination,
)
from aptivi.vacancies.queue import prepare_work_queue
from aptivi.vacancies.reconciliation import (
    reconcile_batch,
)
from aptivi.vacancies.schema import job_state, jobs

SKIP_DETAIL_SITES = {"glassdoor", "google", "Workopolis"}


def pending_detail_jobs(
    conn: Connection,
    attempted: set[str] | None = None,
) -> list:
    c = prepare_work_queue(conn, include_identity_holds=True).c
    rows = conn.execute(
        select(c.url, c.title, c.site)
        .where(
            needs_enrichment(c),
            or_(c.apply_status.is_(None), c.apply_status != "in_progress"),
            c.site.not_in(SKIP_DETAIL_SITES),
            or_(
                c.detail_status.is_(None),
                c.detail_status != "unavailable",
            ),
        )
        .order_by(c.site),
    ).all()

    return [
        row for row in rows
        if attempted is None or row.url not in attempted
    ]


def pending_fields(conn: Connection, url: str) -> frozenset[str]:
    row = conn.execute(
        select(job_state)
        .where(job_state.c.url == url),
    ).mappings().first()

    return missing_fields(row) if row is not None else frozenset()


def persist_detail(
    conn: Connection,
    url: str,
    result: dict,
    values: dict,
) -> bool:
    """Reconcile a newly acquired destination without losing existing fields."""
    fields = {
        "description", "application_url", "detail_status",
        "detail_error", "detail_scraped_at",
    }
    if values.keys() - fields:
        raise CompileError("Unknown detail fields")

    with conn.begin():
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        current = conn.execute(
            select(job_state).where(job_state.c.url == url),
        ).mappings().first()

        if current is None or current["apply_status"] == "in_progress":
            return False

        record = {
            key: current[key]
            for key in ("url", "title", "site", "strategy", "discovered_at")
        }
        record["employer"] = result.get("employer") or current["employer"]
        record.update(values)
        description = record.pop("description", None)

        if description and description.strip():
            record["description"] = description
            record["description_complete"] = 1

        if not valid_destination(record.get("application_url")):
            record.pop("application_url", None)

        if not record.get("description") and current["description_complete"]:
            record["description"] = current["description"]
            record["description_complete"] = 1

        if "application_url" not in record and current["application_url"]:
            record["application_url"] = current["application_url"]

        # The existing destination remains authoritative when enrichment
        # was only retrieving a missing description.
        if valid_destination(current["application_url"]):
            record["application_url"] = current["application_url"]

        new, existing = reconcile_batch(conn, [record])

        if (new or existing) and result.get("employer"):
            from aptivi.vacancies.queue import resolve_target
            resolved = resolve_target(conn, url)
            conn.execute(
                jobs.update().where(jobs.c.url == resolved)
                .values(employer=result["employer"]),
            )

        return bool(new or existing)
