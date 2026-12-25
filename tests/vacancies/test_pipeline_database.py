from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError

from aptivi.vacancies.database import (
    open_pipeline_database,
    pipeline_connection,
)
from aptivi.vacancies.schema import jobs, metadata, scores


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


def test_concurrent_database_bootstrap(tmp_path):
    path = tmp_path / "pipeline.db"
    start = Barrier(4)

    def connect(_: int) -> None:
        start.wait(timeout=5)

        with pipeline_connection(path) as conn:
            assert conn.exec_driver_sql(
                "PRAGMA journal_mode",
            ).scalar_one() == "wal"
            assert set(metadata.tables).issubset(
                inspect(conn).get_table_names(),
            )

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(connect, range(4)))


def test_initialized_database_opens_during_write(tmp_path):
    path = tmp_path / "pipeline.db"

    with pipeline_connection(path) as writer, writer.begin():
        writer.exec_driver_sql("BEGIN IMMEDIATE")
        writer.execute(jobs.insert().values(url="uncommitted"))

        # Connecting to an existing database must not reserve a writer.
        with pipeline_connection(path) as reader:
            assert reader.scalar(select(jobs.c.url)) is None

    with pipeline_connection(path) as conn:
        assert conn.scalar(select(jobs.c.url)) == "uncommitted"
