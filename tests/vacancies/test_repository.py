from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import StatementError

from aptivi.config import loaders as config_loaders
from aptivi.vacancies.database import open_pipeline_database
from aptivi.vacancies.queue import prepare_work_queue
from aptivi.vacancies.repository import (
    get_jobs_by_stage,
    get_stats,
    store_jobs,
)
from aptivi.vacancies.schema import (
    applications,
    enrichment,
    jobs,
    scores,
)


@pytest.fixture
def database(tmp_path, monkeypatch):
    search = {"exclude_employers": ["Acme"]}
    monkeypatch.setattr(
        config_loaders,
        "load_search_config",
        lambda: search,
    )
    db = open_pipeline_database(tmp_path / "pipeline.db")

    try:
        yield db, search

    finally:
        db.dispose()


def test_store_jobs_exclusions_and_duplicate_counts(database):
    db, search = database
    records = [
        {
            "url": "one",
            "employer": "Acme Ltd",
        },
        {
            "url": "two",
            "company": "Other",
            "title": "Original",
        },
        {"url": "three"},
        {"url": None},
    ]

    with db.engine.begin() as conn:
        assert store_jobs(
            conn,
            records,
            "board",
            "css_selectors",
        ) == (2, 0)

        assert store_jobs(
            conn,
            records,
            "board",
            "css_selectors",
        ) == (0, 2)

        assert store_jobs(
            conn,
            [
                {
                    "url": "two",
                    "employer": "Different",
                    "title": "New",
                },
                {
                    "url": "three",
                    "employer": "Acme Incorporated",
                },
            ],
            "board",
            "css_selectors",
        ) == (0, 1)

        stored = conn.execute(
            select(
                jobs.c.url,
                jobs.c.title,
                jobs.c.employer,
            )
            .order_by(jobs.c.url),
        ).all()

        assert stored == [
            ("three", None, "Acme Incorporated"),
            ("two", "Original", "Other"),
        ]
        assert get_stats(conn)["excluded_by_employer"] == 1

        search["exclude_employers"] = []
        assert get_stats(conn)["excluded_by_employer"] == 0


def test_store_jobs_rollback_is_caller_owned(database):
    db, _ = database

    with pytest.raises(RuntimeError), db.engine.begin() as conn:
        store_jobs(conn, [{"url": "one"}], "board", "api")

        assert get_stats(conn)["total"] == 1
        raise RuntimeError("abort transaction")

    with db.engine.begin() as conn:
        assert get_stats(conn)["total"] == 0


def test_driver_failure_not_counted_as_duplicate(database):
    db, _ = database

    # A value rejected by the SQLite driver is not a URL conflict.
    with pytest.raises(StatementError), db.engine.begin() as conn:
        store_jobs(
            conn,
            [
                {
                    "url": "one",
                    "title": {"invalid": "value"},
                }
            ],
            "board",
            "api",
        )

    with db.engine.begin() as conn:
        assert get_stats(conn)["total"] == 0


def test_stage_selection_and_thresholds(database):
    db, _ = database

    with db.engine.begin() as conn:
        store_jobs(
            conn,
            [
                {"url": name} for name in (
                    "new",
                    "enriched",
                    "ready",
                    "applied",
                    "failed",
                )
            ],
            "board",
            "api",
        )

        ids = {
            url: job_id
            for url, job_id in conn.execute(
                select(jobs.c.url, jobs.c.job_id),
            )
        }

        conn.execute(
            jobs.update().where(jobs.c.url != "new")
            .values(description="Description"),
        )
        for name in ("enriched", "ready", "applied", "failed"):
            conn.execute(
                enrichment.update().where(enrichment.c.job_id == ids[name])
                .values(
                    description_complete=1,
                    application_url=f"https://example.org/jobs/{name}",
                    detail_scraped_at="now",
                ),
            )


        conn.execute(
            scores.insert(),
            [
                {
                    "job_id": ids["ready"],
                    "suitability_score": 7,
                    "desirability_score": 7,
                },
                {
                    "job_id": ids["applied"],
                    "suitability_score": 9,
                    "desirability_score": 9,
                },
                {
                    "job_id": ids["failed"],
                    "suitability_score": 8,
                    "desirability_score": 8,
                },
            ],
        )

        conn.execute(
            applications.insert(),
            [
                {
                    "job_id": ids["applied"],
                    "apply_status": "applied",
                    "applied_at": "now",
                },
                {
                    "job_id": ids["failed"],
                    "apply_status": "failed",
                    "applied_at": None,
                },
            ],
        )

        expected = {
            "pending_detail": ["new"],
            "pending_score": ["enriched"],
            "pending_apply": ["ready"],
            "scored": ["applied", "failed", "ready"],
            "applied": ["applied"],
        }

        for stage, urls in expected.items():
            assert [
                row["url"]
                for row in get_jobs_by_stage(conn, stage)
            ] == urls

        assert not get_jobs_by_stage(
            conn,
            "pending_apply",
            min_score=8,
        )

        assert not get_jobs_by_stage(
            conn,
            "applied",
            min_score=10,
        )

        assert [
            row["url"]
            for row
            in get_jobs_by_stage(
                conn,
                "scored",
                min_score=8,
                limit=1,
            )
        ] == ["applied"]

        assert len(
            get_jobs_by_stage(conn, limit=0),
        ) == 5

        pending = get_jobs_by_stage(
            conn,
            "pending_detail",
        )[0]

        assert pending["job_id"] == ids["new"]
        assert pending["apply_attempts"] == 0
        assert pending["suitability_score"] is None
        assert pending["description"] is None


def test_alias_policy_is_reversible_and_does_not_mutate_state(
    database
):
    db, search = database
    direct = "https://boards.greenhouse.io/acme/jobs/123"
    alias = "https://job-boards.greenhouse.io/acme/jobs/123"

    with db.engine.begin() as conn:
        from aptivi.vacancies.reconciliation import reconcile_batch

        reconcile_batch(conn, [
            {
                "url": url,
                "employer": employer,
                "application_url": direct,
                "description": "Description",
                "description_complete": 1,
            }
            for url, employer in [(direct, "Other"), (alias, "Acme Inc.")]
        ])
        job_id = conn.scalar(select(jobs.c.job_id))
        conn.execute(
            scores.insert()
            .values(job_id=job_id, suitability_score=9, desirability_score=9),
        )
        queue = prepare_work_queue(conn)

        assert conn.scalar(
            select(
                func.count(),
            )
            .select_from(queue)
        ) == 0
        assert get_stats(conn)["total"] == 1
        assert not get_jobs_by_stage(conn, "pending_apply")

        search["exclude_employers"] = []

        assert len(
            get_jobs_by_stage(conn, "pending_apply"),
        ) == 1
        assert conn.scalar(
            select(
                func.count(),
            )
            .select_from(jobs)
        ) == 1


def test_concurrent_discovery_counts_one_source_record(database):
    db, _ = database
    start = Barrier(2, timeout=5)

    def discover():
        with db.engine.begin() as conn:
            start.wait()

            return store_jobs(
                conn,
                [{"url": "one"}],
                "board",
                "api",
                search_cfg={},
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [
            pool.submit(discover)
            for _ in range(2)
        ]

        assert sorted(
            result.result(timeout=15)
            for result in results
        ) == [
            (0, 1),
            (1, 0),
        ]

    with db.engine.begin() as conn:
        assert get_stats(conn)["total"] == 1
