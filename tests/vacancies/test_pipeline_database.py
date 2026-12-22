import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from aptivi.vacancies.database import (
    open_pipeline_database,
)
from aptivi.vacancies.schema import jobs, scores


def test_pipeline_database_connection(tmp_path):
    db = open_pipeline_database(tmp_path / "pipeline.db")

    try:
        with db.engine.connect() as conn:
            assert conn.exec_driver_sql(
                "PRAGMA journal_mode"
            ).scalar_one() == "wal"
            assert conn.exec_driver_sql(
                "PRAGMA foreign_keys"
            ).scalar_one() == 1
            assert conn.exec_driver_sql(
                "PRAGMA busy_timeout"
            ).scalar_one() == 10000

        with db.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            job_id = conn.execute(
                jobs.insert()
                .values(url="one")
            ).inserted_primary_key[0]
            conn.execute(
                scores.insert()
                .values(
                    job_id=job_id,
                    suitability_score=8,
                    desirability_score=8,
                ),
            )
        reflected = db.reflect("main.jobs")
        assert db.query(
            select(reflected.c.url),
        ).to_scalar() == "one"

        with pytest.raises(IntegrityError), db.engine.begin() as conn:
            conn.execute(
                jobs.insert()
                .values(url="two"),
            )
            conn.execute(
                scores.insert()
                .values(job_id=999),
            )

        assert db.query(
            select(jobs.c.url),
        ).to_records() == [
            {"url": "one"},
        ]

    finally:
        db.dispose()
