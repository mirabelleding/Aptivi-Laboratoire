import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError

from aptivi.vacancies.schema import (
    applications,
    ats_board_health,
    canonical_sync,
    canonical_vacancies,
    enrichment,
    initialize_schema,
    job_aliases,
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
            .values(url="https://example.com/jobs/123")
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
                full_description="Description",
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

        assert row["full_description"] == "Description"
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


def test_canonical_aliases_and_deletion(engine):
    with engine.begin() as conn:
        conn.execute(
            jobs.insert(),
            [
                {
                    "job_id": 1,
                    "url": "one",
                },
                {
                    "job_id": 2,
                    "url": "two",
                },
            ],
        )

        conn.execute(
            canonical_vacancies.insert()
            .values(
                canonical_id="vacancy",
                representative_job_id=1,
                is_active=1,
                alias_count=2,
            ),
        )

        conn.execute(
            job_aliases.insert(),
            [
                {
                    "job_id": 1,
                    "canonical_id": "vacancy",
                },
                {
                    "job_id": 2,
                    "canonical_id": "vacancy",
                },
            ],
        )

        conn.execute(
            applications.insert()
            .values(job_id=1),
        )
        conn.execute(
            jobs.delete()
            .where(jobs.c.job_id == 1),
        )

        assert conn.execute(
            select(job_aliases),
        ).all() == []
        assert conn.execute(
            select(canonical_vacancies),
        ).all() == []

        assert conn.execute(
            select(applications),
        ).all() == []
        assert conn.execute(
            select(jobs.c.job_id),
        ).scalar_one() == 2
        conn.execute(
            jobs.delete()
            .where(jobs.c.job_id == 2),
        )
        job_id = conn.execute(
            jobs.insert()
            .values(url="three")
        ).inserted_primary_key[0]

        assert job_id > 2


@pytest.mark.parametrize(
    "table, values",
    [
        (jobs, {"url": "two"}),
        (
            enrichment,
            {
                "job_id": 1,
                "application_url": "two",
            },
        ),
        (
            scores,
            {
                "job_id": 1,
                "suitability_score": 7,
                "desirability_score": 7,
            },
        ),
        (
            applications,
            {
                "job_id": 1,
                "apply_status": "applied",
            },
        ),
    ],
)
def test_canonical_invalidation(engine, table, values):
    with engine.begin() as conn:
        conn.execute(
            jobs.insert()
            .values(job_id=1, url="one"),
        )
        conn.execute(
            canonical_sync.update()
            .values(dirty=0),
        )
        conn.execute(
            table.insert()
            .values(**values),
        )

        assert conn.execute(
            select(canonical_sync.c.dirty),
        ).scalar_one() == 1


def test_schema_initialization_is_idempotent(engine):
    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        conn.execute(
            jobs.insert()
            .values(url="one"),
        )
        conn.execute(
            canonical_sync.update()
            .values(dirty=0),
        )
        initialize_schema(conn)

        assert conn.execute(
            select(jobs.c.url),
        ).scalar_one() == "one"
        assert conn.execute(
            select(canonical_sync.c.dirty),
        ).scalar_one() == 0
        assert conn.execute(
            select(ats_board_health),
        ).all() == []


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
