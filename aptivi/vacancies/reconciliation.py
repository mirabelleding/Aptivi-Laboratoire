from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Connection, func, or_, select
from sqlalchemy.dialects.sqlite import insert

from aptivi.acquisition.requirements import valid_destination
from aptivi.vacancies.canonical import (
    _representative_rank,
    candidate_keys,
    url_key,
)
from aptivi.vacancies.observations import (
    DiscoveryBatch,
    held_source_urls,
)
from aptivi.vacancies.schema import (
    applications,
    enrichment,
    identity_holds,
    job_sources,
    job_state,
    jobs,
    scores,
)


class IdentityConflict(RuntimeError):
    """Conflicting identity evidence or an active application prevents merging."""


def reserve_writer(conn: Connection) -> None:
    if not conn.connection.driver_connection.in_transaction:
        conn.exec_driver_sql("BEGIN IMMEDIATE")


def read_job(conn: Connection, job_id: int) -> dict:
    return dict(
        conn.execute(
            select(job_state)
            .where(job_state.c.job_id == job_id),
        ).mappings().one(),
    )


def _ats_keys(keys: set[str]) -> set[str]:
    return {key for key in keys if key.startswith("ats:")}


def _source_keys(conn: Connection, job_id: int) -> set[str]:
    rows = conn.execute(
        select(job_sources.c.source_key, job_sources.c.application_key)
        .where(job_sources.c.job_id == job_id),
    )

    return {
        key for row in rows
        for key in row
        if key
    }


def matching_ids(conn: Connection, record: dict) -> set[int]:
    """Resolve indexed source and destination identities, not text similarity."""
    keys = candidate_keys(record)
    c = job_sources.c
    ids = set(
        conn.scalars(
            select(c.job_id)
            .where(
                or_(
                    c.source_url == record["url"],
                    c.source_key.in_(keys),
                    c.application_key.in_(keys),
                ),
            )
            .distinct(),
        ),
    )
    # Exact direct rows are also supported for manually inserted records.
    direct = conn.scalar(
        select(jobs.c.job_id)
        .where(jobs.c.url == record["url"]),
    )

    if direct is not None:
        ids.add(direct)

    incoming_ats = _ats_keys(keys)
    resolved = set()
    known = set(incoming_ats)

    for job_id in sorted(ids):
        current = read_job(conn, job_id)
        current_ats = _ats_keys(
            _source_keys(conn, job_id) | candidate_keys(current),
        )

        if incoming_ats and current_ats and incoming_ats != current_ats:
            if job_id == direct or conn.scalar(
                select(c.job_id).where(c.source_url == record["url"]),
            ) == job_id:
                raise IdentityConflict(
                    "conflicting ATS identifiers for source URL",
                )

            continue

        known.update(current_ats)
        resolved.add(job_id)

    if len(known) > 1:
        raise IdentityConflict("ambiguous source links distinct ATS vacancies")

    return resolved


def record_source(
    conn: Connection,
    job_id: int,
    record: dict,
    *,
    merged_state: dict | None = None,
) -> None:
    now = record.get("last_seen_at") or datetime.now(timezone.utc).isoformat()
    keys = candidate_keys(record)
    own = url_key(record["url"])
    destination = url_key(record.get("application_url"))
    previous = conn.execute(
        select(job_sources)
        .where(job_sources.c.source_url == record["url"]),
    ).mappings().first()

    if previous is not None and previous["job_id"] != job_id:
        raise IdentityConflict("source URL belongs to a different vacancy")

    values = {
        "source_url": record["url"],
        "job_id": job_id,
        "site": record.get("site"),
        "employer": record.get("employer"),
        "strategy": record.get("strategy"),
        "source_key": own if own in keys else "row:" + record["url"],
        "application_url": record.get("application_url"),
        "application_key": destination if destination in keys else None,
        "first_seen_at": record.get("discovered_at") or now,
        "last_seen_at": now,
        "merged_state": merged_state,
    }

    if previous is not None:
        if merged_state is not None and previous["merged_state"]:
            values["merged_state"] = {
                **merged_state,
                "previous": previous["merged_state"],
            }
        updates = {
            key: value
            for key, value in values.items()
            if key not in {"source_url", "job_id", "first_seen_at"}
            and value is not None
        }
        # A conflict must never retain an older, invalid linking key.
        if record.get("application_url"):
            updates["application_key"] = values["application_key"]

        conn.execute(
            job_sources.update()
            .where(job_sources.c.source_url == record["url"])
            .values(**updates),
        )

    else:
        conn.execute(job_sources.insert().values(**values))


def _stage_values(conn: Connection, table, job_id: int) -> dict | None:
    row = conn.execute(
        select(table).where(table.c.job_id == job_id),
    ).mappings().first()

    return dict(row) if row is not None else None


def _save_details(conn: Connection, job_id: int, values: dict) -> None:
    stmt = insert(enrichment).values(job_id=job_id, **values)
    conn.execute(
        stmt.on_conflict_do_update(
            index_elements=[enrichment.c.job_id],
            set_=values,
        ),
    )


def _update_record(conn: Connection, job_id: int, record: dict) -> None:
    current = read_job(conn, job_id)
    authoritative = bool(record.get("ats_provider"))
    checked = current.get("last_checked_at")
    incoming_check = record.get("last_checked_at")

    if checked and incoming_check and checked > incoming_check:
        authoritative = False
    protected = current.get("apply_status") == "in_progress"
    scored = (
        current.get("suitability_score") is not None
        and current.get("desirability_score") is not None
    )
    values = {}

    for key in ("title", "employer", "location", "salary"):
        if record.get(key) and (
            not current.get(key) or authoritative
        ):
            values[key] = record[key]

    desc = record.get("description")
    complete = bool(record.get("description_complete"))
    details = {}
    if desc and not protected and (
        not current.get("description")
        or (complete and not current.get("description_complete"))
        or (complete and authoritative and not scored)
    ):
        values["description"] = desc
        details["description_complete"] = int(complete)

    if authoritative:
        for key in (
            "ats_provider", "ats_board", "ats_job_key", "posted_at",
            "source_updated_at", "last_seen_at", "last_checked_at",
            "closed_at", "source_content_hash", "is_active",
            "ats_missing_count",
        ):
            if key in record and (
                record[key] is not None or key == "closed_at"
            ):
                values[key] = record[key]

    destination = record.get("application_url")
    destination_key = url_key(destination)
    existing_key = url_key(current.get("application_url"))

    stronger_destination = (
        destination_key
        and destination_key.startswith("ats:")
        and not (existing_key and existing_key.startswith("ats:"))
    )

    if destination and not protected and (
        authoritative
        or stronger_destination
        or not valid_destination(current.get("application_url"))
        or record.get("detail_status") in {"ok", "partial"}
    ):
        details["application_url"] = destination

    for key in ("detail_scraped_at", "detail_status", "detail_error"):
        if key in record and not protected:
            details[key] = record[key]

    if values:
        conn.execute(
            jobs.update().where(jobs.c.job_id == job_id).values(**values),
        )

    if details:
        _save_details(conn, job_id, details)

    record_source(conn, job_id, record)


def merge_jobs(conn: Connection, ids: set[int]) -> int:
    """Merge only resolved identities; preserve outcomes and original URLs."""
    rows = [read_job(conn, job_id) for job_id in sorted(ids)]

    if len(rows) == 1:
        return rows[0]["job_id"]

    if any(row.get("apply_status") == "in_progress" for row in rows):
        raise IdentityConflict(
            "vacancy merge deferred during active application",
        )

    winner = min(rows, key=_representative_rank)
    target = winner["job_id"]
    checked = [
        row for row in rows
        if row.get("ats_provider") and row.get("last_checked_at")
    ]
    latest = max(
        checked,
        key=lambda row: row["last_checked_at"],
        default=None,
    )

    # Prefer the description paired with the retained assessment. Otherwise
    # prefer complete details. The source records archive superseded states.
    scored_rows = [
        row for row in rows
        if row.get("suitability_score") is not None
        and row.get("desirability_score") is not None
    ]
    score_row = (
        min(scored_rows, key=_representative_rank)
        if scored_rows
        else None
    )
    if score_row and score_row["job_id"] != target:
        original_score = _stage_values(conn, scores, target)

        if original_score:
            record_source(
                conn, target, winner,
                merged_state={"score": original_score},
            )
        value = _stage_values(conn, scores, score_row["job_id"])
        conn.execute(
            scores
            .delete()
            .where(scores.c.job_id == target)
        )
        conn.execute(
            scores
            .insert()
            .values(
                **{**value, "job_id": target}
            )
        )
        if score_row.get("description_complete"):
            conn.execute(
                jobs
                .update()
                .where(jobs.c.job_id == target)
                .values(description=score_row["description"]),
            )
            _save_details(
                conn,
                target,
                {"description_complete": 1}
            )

    histories = [
        _stage_values(conn, applications, row["job_id"])
        for row in rows
    ]
    histories = [
        state
        for state in histories
        if state is not None
    ]

    if histories:
        chosen = _stage_values(conn, applications, target)

        if chosen is None:
            chosen = histories[0]
        values = {
            **chosen,
            "job_id": target,
            "apply_attempts": sum(
                state["apply_attempts"]
                for state in histories
            ),
        }
        conn.execute(
            applications
            .delete()
            .where(applications.c.job_id == target),
        )
        conn.execute(
            applications
            .insert()
            .values(**values)
        )

    for row in rows:
        source = row["job_id"]
        if source == target:
            continue

        history = {
            "score": _stage_values(conn, scores, source),
            "application": next(
                (state for state in histories if state["job_id"] == source),
                None,
            ),
        }
        conn.execute(
            job_sources.update()
            .where(job_sources.c.job_id == source)
            .values(job_id=target),
        )
        # Preserve superseded application and assessment records.
        record_source(conn, target, row, merged_state=history)
        _update_record(conn, target, {
            **row,
            "detail_error": winner.get("detail_error"),
            "detail_status": winner.get("detail_status"),
        })
        conn.execute(
            jobs
            .delete()
            .where(jobs.c.job_id == source)
        )

    if latest:
        state = {
            key: latest[key]
            for key in (
                "ats_provider",
                "ats_board",
                "ats_job_key",
                "last_seen_at",
                "last_checked_at",
                "closed_at",
                "ats_missing_count",
                "is_active",
                "source_content_hash",
                "source_updated_at",
                "posted_at",

            )
        }
        conn.execute(
            jobs
            .update()
            .where(jobs.c.job_id == target)
            .values(**state),
        )

    return target


def publish_record(conn: Connection, record: dict) -> tuple[int, bool]:
    """Publish one identity-resolved record within a writer transaction."""
    record = dict(record)
    desc = record.get("description")

    if "description" in record and (
        not isinstance(desc, str) or not desc.strip()
    ):
        record["description_complete"] = 0

    own = url_key(record["url"])
    destination = url_key(record.get("application_url"))

    if (
        own and destination
        and own.startswith("ats:")
        and destination.startswith("ats:")
        and own != destination
    ):
        raise IdentityConflict("source and application ATS identifiers differ")

    if not valid_destination(record.get("application_url")):
        record["application_url"] = None

    ids = matching_ids(conn, record)
    if ids:
        job_id = merge_jobs(conn, ids)
        _update_record(conn, job_id, record)

        return job_id, False

    values = {
        key: value
        for key, value in record.items()
        if key in jobs.c and key != "job_id"
    }
    job_id = conn.scalar(
        jobs
        .insert()
        .values(**values)
        .returning(jobs.c.job_id),
    )
    details = {
        key: value
        for key, value in record.items()
        if key in enrichment.c and key != "job_id"
    }

    if details:
        _save_details(conn, job_id, details)

    record_source(conn, job_id, record)

    return job_id, True


def _combine_observations(
    previous: dict,
    current: dict,
) -> dict:
    previous_key = url_key(previous.get("application_url"))
    current_key = url_key(current.get("application_url"))

    if (
        previous_key and current_key
        and previous_key.startswith("ats:")
        and current_key.startswith("ats:")
        and previous_key != current_key
    ):
        return {
            **current,
            "identity_error": "conflicting destinations in acquisition batch",
            "identity_evidence": [
                previous["application_url"],
                current["application_url"],
            ],
        }

    values = {
        **previous,
        **{
            key: value
            for key, value in current.items()
            if value is not None and value != ""
        },
    }

    if (
        previous.get("description_complete")
        and not current.get("description_complete")
    ):
        values["description"] = previous["description"]
        values["description_complete"] = 1

    if (
        valid_destination(previous.get("application_url"))
        and not valid_destination(current.get("application_url"))
    ):
        values["application_url"] = previous["application_url"]

    return values


def reconcile_batch(
    conn: Connection,
    records: list[dict],
    *,
    batch: DiscoveryBatch | None = None,
    discovery: bool = True,
) -> tuple[int, int]:
    """Reconcile observations; persist only unresolved identities."""
    reserve_writer(conn)
    now = datetime.now(timezone.utc).isoformat()
    observations = {}

    for record in records:
        url = record["url"]
        record = {
            **record,
            "discovered_at": record.get("discovered_at") or now,
        }
        previous = observations.get(url)
        observations[url] = (
            _combine_observations(previous, record)
            if previous is not None
            else record
        )

    held_urls = held_source_urls(conn, observations)
    new = existing = 0

    for url, record in observations.items():
        reason = record.get("identity_error")

        if not reason:
            try:
                with conn.begin_nested():
                    _, created = publish_record(conn, record)

            except IdentityConflict as exc:
                reason = str(exc)

        if reason:
            stmt = insert(identity_holds).values(
                source_url=url,
                record=record,
                reason=reason,
                first_held_at=now,
                last_attempted_at=now,
            )
            conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=[identity_holds.c.source_url],
                    set_={
                        "record": record,
                        "reason": reason,
                        "last_attempted_at": now,
                    },
                ),
            )
            continue

        if url in held_urls:
            conn.execute(
                identity_holds.delete()
                .where(identity_holds.c.source_url == url),
            )

        new += int(created)
        existing += int(not created)

    if batch is not None:
        if discovery:
            batch.discovered += len(records)
            batch.urls.update(observations)
            batch.new += new
            batch.existing += existing

        else:
            batch.refreshed_urls.update(observations)

    return new, existing


def retry_identity_holds(
    conn: Connection,
    attempted: set[str] | None = None,
) -> int:
    """Retry merges deferred by an active claim; count unresolved records."""
    reserve_writer(conn)
    rows = list(
        conn.scalars(
            select(identity_holds.c.record)
            .where(
                identity_holds.c.reason
                == "vacancy merge deferred during active application",
            ),
        ),
    )

    if rows:
        reconcile_batch(conn, rows)

        if attempted is not None:
            attempted.update(row["url"] for row in rows)

    return conn.scalar(
        select(func.count()).select_from(identity_holds),
    )
