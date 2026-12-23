import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError

from aptivi.vacancies.database import pipeline_connection
from aptivi.vacancies.reconciliation import reconcile_batch
from aptivi.vacancies.schema import (
    applications,
    ats_board_health,
    enrichment,
    initialize_schema,
    job_sources,
    job_state,
    jobs,
    scores,
    workday_detail_cache,
)


@pytest.fixture
def engine(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'pipeline.db'}")

    @event.listens_for(engine, "connect")
    def configure(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")

    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        initialize_schema(conn)

    try:
        yield engine

    finally:
        engine.dispose()


def test_job_state_projection(engine):
    with engine.begin() as conn:
        job_id = conn.execute(
            jobs.insert()
            .values(url="https://example.com/jobs/123", description="Description")
        ).inserted_primary_key[0]
        row = conn.execute(
            select(job_state),
        ).mappings().one()

        assert row["job_id"] == job_id
        assert row["suitability_score"] is None
        assert row["apply_attempts"] == 0
        assert row["is_active"] == 1

        conn.execute(
            enrichment.insert()
            .values(
                job_id=job_id,
                description_complete=1,
            ),
        )

        conn.execute(
            scores.insert()
            .values(job_id=job_id, suitability_score=8, desirability_score=8),
        )
        conn.execute(
            applications.insert()
            .values(
                job_id=job_id,
                apply_status="failed",
                apply_attempts=1,
            ),
        )

        row = conn.execute(
            select(job_state),
        ).mappings().one()

        assert row["description"] == "Description"
        assert row["suitability_score"] == 8
        assert row["apply_status"] == "failed"
        assert row["apply_attempts"] == 1


@pytest.mark.parametrize("table", [enrichment, scores, applications])
def test_stage_requires_existing_job(engine, table):
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            table.insert()
            .values(job_id=999),
        )


@pytest.mark.parametrize("table", [enrichment, scores, applications])
def test_stage_has_one_record_per_job(engine, table):
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            jobs.insert()
            .values(job_id=1, url="one"),
        )
        conn.execute(
            table.insert()
            .values(job_id=1),
        )
        conn.execute(
            table.insert()
            .values(job_id=1),
        )

    with engine.connect() as conn:
        assert conn.execute(
            select(jobs),
        ).first() is None


def test_unique_url(engine):
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            jobs.insert(),
            [{"url": "one"}, {"url": "one"}],
        )


def test_source_alias_cascade(engine):
    with engine.begin() as conn:
        reconcile_batch(conn, [
            {"url": "https://boards.greenhouse.io/acme/jobs/123"},
            {"url": "https://job-boards.greenhouse.io/acme/jobs/123"},
        ])
        assert len(conn.execute(select(job_sources)).all()) == 2

        conn.execute(jobs.delete())

        assert conn.execute(select(job_sources)).all() == []


def test_schema_initialization_is_idempotent(engine):
    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        conn.execute(jobs.insert().values(url="one"))
        initialize_schema(conn)

        assert conn.scalar(select(jobs.c.url)) == "one"
        assert conn.execute(select(ats_board_health)).all() == []


def test_reopening_preserves_current_schema_state(pipeline_db):
    url = "https://boards.greenhouse.io/acme/jobs/123"
    alias = "https://job-boards.greenhouse.io/acme/jobs/123"

    with pipeline_connection() as conn, conn.begin():
        reconcile_batch(conn, [
            {
                "url": url,
                "application_url": url,
                "description": "Complete description",
                "description_complete": 1,
            },
            {"url": alias},
        ])
        job_id = conn.scalar(select(jobs.c.job_id))
        conn.execute(
            scores.insert().values(
                job_id=job_id,
                suitability_score=8,
                desirability_score=9,
            ),
        )
        conn.execute(
            applications.insert().values(
                job_id=job_id,
                apply_status="in_progress",
                apply_attempts=2,
            ),
        )

    with pipeline_connection() as conn:
        row = conn.execute(select(job_state)).mappings().one()

        assert row["job_id"] == job_id
        assert row["description"] == "Complete description"
        assert row["description_complete"] == 1
        assert row["suitability_score"] == 8
        assert row["desirability_score"] == 9
        assert row["apply_status"] == "in_progress"
        assert row["apply_attempts"] == 2
        assert set(conn.scalars(select(job_sources.c.source_url))) == {
            url, alias,
        }


def test_workday_cache(engine):
    with engine.begin() as conn:
        conn.execute(
            workday_detail_cache.insert()
            .values(
                identity="posting",
                signature="version",
                fetched_at=123.5,
                detail='{"title": "Engineer"}',
            )
        )

        row = conn.execute(
            select(workday_detail_cache)
        ).mappings().one()

        assert row["fetched_at"] == 123.5
        assert row["detail"] == '{"title": "Engineer"}'
