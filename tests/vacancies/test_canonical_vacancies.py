import pytest
from sqlalchemy import event, func, select

from aptivi.vacancies.canonical import url_key
from aptivi.vacancies.database import pipeline_connection
from aptivi.vacancies.queue import prepare_work_queue, resolve_target
from aptivi.vacancies.reconciliation import (
    reconcile_batch,
    retry_identity_holds,
)
from aptivi.vacancies.schema import (
    applications,
    identity_holds,
    job_sources,
    job_state,
    jobs,
    scores,
)

DIRECT = "https://job-boards.greenhouse.io/acme/jobs/123"
ALIAS = "https://www.linkedin.com/jobs/view/123456789"


def record(url, destination=None, **fields):
    return {
        "url": url,
        "application_url": destination,
        **fields,
    }


def count(conn, table):
    return conn.scalar(select(func.count()).select_from(table))


def test_batch_reconciliation(pipeline_db):
    with pipeline_connection() as conn, conn.begin():
        assert reconcile_batch(conn, [
            record(ALIAS, DIRECT),
            record(DIRECT, DIRECT, description="Short job",
                   description_complete=1),
        ]) == (1, 1)

        assert count(conn, jobs) == 1
        assert count(conn, job_sources) == 2
        assert count(conn, identity_holds) == 0
        assert resolve_target(conn, DIRECT) == ALIAS
        row = conn.execute(select(job_state)).mappings().one()
        assert row["description"] == "Short job"
        assert row["description_complete"] == 1


def test_late_enrichment_preserves_application_history(pipeline_db):
    with pipeline_connection() as conn, conn.begin():
        reconcile_batch(conn, [
            record(DIRECT, DIRECT),
            record(ALIAS),
        ])
        ids = dict(conn.execute(select(jobs.c.url, jobs.c.job_id)).all())
        conn.execute(applications.insert(), [
            {"job_id": ids[DIRECT], "apply_status": "needs_review",
             "apply_attempts": 2},
            {"job_id": ids[ALIAS], "apply_status": "failed",
             "apply_attempts": 1},
        ])
        conn.execute(scores.insert().values(
            job_id=ids[ALIAS], suitability_score=8, desirability_score=9,
        ))

        reconcile_batch(conn, [record(ALIAS, DIRECT)])
        row = conn.execute(select(job_state)).mappings().one()

        assert row["url"] == DIRECT
        assert row["apply_status"] == "needs_review"
        assert row["apply_attempts"] == 3
        assert row["suitability_score"] == 8
        assert resolve_target(conn, ALIAS) == DIRECT
        history = conn.scalar(
            select(job_sources.c.merged_state)
            .where(job_sources.c.source_url == ALIAS),
        )
        assert history["application"]["apply_status"] == "failed"


def test_active_application_defers_merge(pipeline_db):
    with pipeline_connection() as conn, conn.begin():
        reconcile_batch(conn, [record(DIRECT, DIRECT), record(ALIAS)])
        conn.execute(
            applications.insert().values(
                job_id=conn.scalar(select(jobs.c.job_id).where(jobs.c.url == DIRECT)),
                apply_status="in_progress",
            ),
        )
        assert reconcile_batch(conn, [record(ALIAS, DIRECT)]) == (0, 0)
        assert count(conn, jobs) == 2
        assert retry_identity_holds(conn) == 1
        conn.execute(applications.update().values(apply_status="needs_review"))
        assert retry_identity_holds(conn) == 0
        assert count(conn, jobs) == 1


def test_conflicting_ats_ids_are_not_merged(pipeline_db):
    other = DIRECT.replace("123", "456")

    with pipeline_connection() as conn, conn.begin():
        reconcile_batch(conn, [record(DIRECT, DIRECT), record(other, other)])
        assert reconcile_batch(conn, [record(DIRECT, other)]) == (0, 0)
        assert count(conn, jobs) == 2
        assert count(conn, identity_holds) == 1
        assert retry_identity_holds(conn) == 1


def test_no_fuzzy_merging_or_generic_destination(pipeline_db):
    with pipeline_connection() as conn, conn.begin():
        reconcile_batch(conn, [
            record("https://example.org/a", "https://example.org/careers/apply"),
            record("https://example.org/b", "https://example.org/careers/apply"),
        ])
        assert count(conn, jobs) == 2
        assert resolve_target(conn, "https://example.org/careers/apply") is None
        assert (
            url_key("https://example.org/jobs/123?utm_source=x")
            == url_key("https://example.org/jobs/123?utm_source=y")
        )


def test_closed_vacancy_cannot_be_reopened_by_alias(pipeline_db):
    with pipeline_connection() as conn, conn.begin():
        reconcile_batch(conn, [
            record(DIRECT, DIRECT, ats_provider="greenhouse", is_active=0),
            record(ALIAS, DIRECT),
        ])
        assert count(conn, jobs) == 1
        assert count(conn, prepare_work_queue(conn)) == 0


def test_batch_respects_transaction(pipeline_db):
    with pytest.raises(RuntimeError), pipeline_connection() as conn, conn.begin():
        reconcile_batch(conn, [record(DIRECT, DIRECT), record(ALIAS, DIRECT)])
        raise RuntimeError("rollback")

    with pipeline_connection() as conn:
        assert count(conn, jobs) == 0
        assert count(conn, job_sources) == 0
        assert count(conn, identity_holds) == 0


def test_repeated_source_retains_complete_fields(pipeline_db):
    with pipeline_connection() as conn, conn.begin():
        reconcile_batch(
            conn,
            [
                record(
                    ALIAS,
                    DIRECT,
                    description="Complete description",
                    description_complete=1,
                ),
                record(ALIAS, description="Excerpt", description_complete=0),
            ],
        )
        row = conn.execute(select(job_state)).mappings().one()
        assert row["description"] == "Complete description"
        assert row["description_complete"] == 1
        assert row["application_url"] == DIRECT


def test_conflicting_batch_holds_source(pipeline_db):
    with pipeline_connection() as conn, conn.begin():
        reconcile_batch(conn, [record(ALIAS, DIRECT)])
        reconcile_batch(
            conn,
            [record(ALIAS, DIRECT), record(ALIAS, DIRECT.replace("123", "456"))],
        )
        assert count(conn, identity_holds) == 1
        assert count(conn, prepare_work_queue(conn)) == 0


def test_successful_batch_does_not_write_identity_holds(pipeline_db):
    commands = []

    with pipeline_connection() as conn, conn.begin():
        event.listen(
            conn,
            "before_cursor_execute",
            lambda _, __, stmt, *args: commands.append(stmt),
        )
        reconcile_batch(conn, [record(DIRECT, DIRECT)])
        reconcile_batch(conn, [record(ALIAS, DIRECT)])

    assert not any(
        "identity_holds" in stmt
        and stmt.split()[0].upper() in {"INSERT", "UPDATE", "DELETE"}
        for stmt in commands
    )


def test_hold_lifecycle_preserves_first_attempt(pipeline_db):
    with pipeline_connection() as conn, conn.begin():
        reconcile_batch(conn, [record(ALIAS, DIRECT)])
        reconcile_batch(conn, [
            record(ALIAS, DIRECT),
            record(ALIAS, DIRECT.replace("123", "456")),
        ])
        first = conn.execute(select(identity_holds)).mappings().one()
        assert first["reason"] == (
            "conflicting destinations in acquisition batch"
        )
        assert first["record"]["identity_evidence"] == [
            DIRECT, DIRECT.replace("123", "456"),
        ]

        reconcile_batch(conn, [
            record(ALIAS, DIRECT),
            record(ALIAS, DIRECT.replace("123", "789")),
        ])
        second = conn.execute(select(identity_holds)).mappings().one()
        assert second["first_held_at"] == first["first_held_at"]
        assert (
            second["last_attempted_at"] >= first["last_attempted_at"]
        )

        reconcile_batch(conn, [record(ALIAS, DIRECT)])
        assert count(conn, identity_holds) == 0
        assert count(conn, prepare_work_queue(conn)) == 1
