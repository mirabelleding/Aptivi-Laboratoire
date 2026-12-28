from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from aptivi.config import loaders
from aptivi.domain.acquire.discovery import workday
from aptivi.domain.acquire.discovery.ats import greenhouse
from aptivi.domain.acquire.discovery.ats.crawler import run_ats_crawl
from aptivi.domain.acquire.enrichment import crawler, resolution
from aptivi.domain.pipeline import runner
from aptivi.vacancies import database as _database
from aptivi.vacancies import scoring
from aptivi.vacancies.database import pipeline_connection
from aptivi.vacancies.schema import (
    enrichment,
    job_state,
    jobs,
    scores,
)


@pytest.fixture
def database(tmp_path, monkeypatch):
    path = tmp_path / "pipeline.db"
    monkeypatch.setattr(_database, "PIPELINE_DB_PATH", path)
    monkeypatch.setattr(loaders, "load_search_config", lambda: {})

    return path


def test_workday_enrichment_recovery(database):
    job = {
        "apply_url": "https://example.org/job/123",
        "title": "Engineer",
        "employer_name": "Acme",
        "detail_error": "HTTP 429",
    }
    with pipeline_connection(database) as conn, conn.begin():
        assert workday.store_results(conn, [job], {}, {}) == (1, 0)
        row = conn.execute(
            select(job_state),
        ).mappings().one()

        assert row["detail_error"] == "HTTP 429"
        assert row["detail_scraped_at"] is None

        description = "Detailed description. " * 20
        assert workday.store_results(
            conn,
            [
                {
                    **job,
                    "description": description,
                },
            ],
            {},
            {},
        ) == (0, 1)

        row = conn.execute(
            select(job_state),
        ).mappings().one()

        assert row["description"] == description
        assert row["detail_error"] is None
        assert row["detail_scraped_at"] is not None

        assert workday.store_results(
            conn,
            [
                {
                    **job,
                    "description": "Changed. " * 40,
                },
            ],
            {},
            {},
        ) == (0, 1)

        assert conn.scalar(
            select(jobs.c.description)
        ) == description


def test_jobspy_stores_stage_rows(database):
    pytest.importorskip("jobspy")
    import pandas as pd

    from aptivi.domain.acquire.discovery.jobspy import store_jobspy_results

    records = pd.DataFrame([
        {
            "job_url": "https://example.org/job/123",
            "job_url_direct": "https://example.org/apply/123",
            "title": "Engineer",
            "company": "Acme",
            "description": "Detailed description. " * 20,
            "site": "indeed",
        },
    ])

    with pipeline_connection(database) as conn, conn.begin():
        assert store_jobspy_results(conn, records, "search", {}) == (1, 0)
        assert store_jobspy_results(conn, records, "search", {}) == (0, 1)
        row = conn.execute(
            select(job_state),
        ).mappings().one()

        assert row["description"] == records.iloc[0]["description"]
        assert row["application_url"] == records.iloc[0]["job_url_direct"]
        assert row["detail_scraped_at"] is not None


def test_url_resolution_keeps_job_id(database, monkeypatch):
    monkeypatch.setattr(
        resolution,
        "_load_base_urls",
        lambda: {"board": "https://example.org"},
    )
    with pipeline_connection(database) as conn:
        with conn.begin():
            job_id = conn.execute(
                jobs.insert()
                .values(url="/job/123", site="board"),
            ).inserted_primary_key[0]
            conn.execute(
                enrichment.insert()
                .values(
                    job_id=job_id,
                    application_url="/apply/123",
                ),
            )

            conn.execute(
                scores.insert()
                .values(
                    job_id=job_id,
                    suitability_score=8,
                    desirability_score=8,
                ),
            )
        result = resolution.resolve_all_urls(conn)
        assert result["resolved"] == result["app_resolved"] == 1
        row = conn.execute(
            select(job_state),
        ).mappings().one()

        assert row["job_id"] == job_id
        assert row["url"] == "https://example.org/job/123"
        assert row["application_url"] == "https://example.org/apply/123"
        assert row["suitability_score"] == 8


@pytest.mark.parametrize("concurrent", [False, True])
def test_preparation_pipeline(database, monkeypatch, concurrent, capsys):
    search = {
        "queries": [
            {
                "query": "Engineer",
                "tier": 1,
            },
        ],
        "location_accept": ["Toronto"],
    }
    monkeypatch.setattr(loaders, "load_search_config", lambda: search)
    monkeypatch.setattr(scoring, "load_search_config", lambda: search)
    monkeypatch.setattr(
        runner,
        "initialize_environment",
        lambda: None,
    )
    monkeypatch.setattr(runner, "_SCORE_POLL_INTERVAL", 0.01)

    url = "https://boards.greenhouse.io/acme/jobs/123"

    def discover(workers, stop_event=None, metrics=None):
        return run_ats_crawl(
            "greenhouse",
            lambda *args: [
                {
                    "url": url,
                    "application_url": url,
                    "title": "Engineer",
                    "location": "Toronto",
                    "description": None,
                },
            ],
            employers={"acme": {"name": "Acme"}},
            workers=workers,
            search=search,
            metrics=metrics,
            stop_event=stop_event,
        )

    monkeypatch.setattr(
        greenhouse,
        "run_greenhouse_discovery",
        discover,
    )
    page = SimpleNamespace(url=url)
    browser = SimpleNamespace(
        new_context=lambda **kwargs: SimpleNamespace(
            new_page=lambda: page,
        ),
        close=lambda: None,
    )

    playwright = SimpleNamespace(
        chromium=SimpleNamespace(launch=lambda **kwargs: browser),
    )
    monkeypatch.setattr(
        crawler,
        "sync_playwright",
        lambda: nullcontext(playwright),
    )

    monkeypatch.setattr(
        crawler,
        "scrape_detail_page",
        lambda *args: {
            "status": "ok",
            "description": "Description",
            "application_url": url,
            "tier_used": 1,
        },
    )
    monkeypatch.setattr(scoring, "load_resume_text", lambda: "Resume")

    def score(*args):
        # The scorer must not retain a SQLite writer lock over inference.
        with pipeline_connection(database) as conn, conn.begin():
            conn.exec_driver_sql("BEGIN IMMEDIATE")

        return {
            "suitability_score": 8,
            "desirability_score": 5,
            "keywords": "Python",
            "reasoning": "Match",
        }

    monkeypatch.setattr(scoring, "score_job", score)
    result = runner.run_pipeline(
        sources=["greenhouse"],
        concurrent=concurrent,
    )

    assert result["errors"] == {}
    assert [stage["status"] for stage in result["stages"]] == ["ok"] * 2
    acquire, score_result = result["stages"]
    assert acquire["result"]["discovery"] == {
        "discovered": 1,
        "source_urls": 1,
        "unique": 1,
        "new_inserts": 1,
        "existing_matches": 0,
    }
    assert score_result["result"]["scored"] == 1
    output = capsys.readouterr().out
    assert "Acquisition — current run" in output
    assert "Scoring — current run" in output
    assert "DB Final State" not in output

    with pipeline_connection(database) as conn:
        row = conn.execute(
            select(job_state),
        ).mappings().one()

        assert row["url"] == url
        assert row["description"] == "Description"
        assert row["suitability_score"] == 8
        assert row["apply_attempts"] == 0

    # A failed rescore must leave the stored assessment unchanged.
    monkeypatch.setattr(scoring, "score_job", lambda *args: None)
    assert scoring.run_scoring(rescore=True)["errors"] == 1

    with pipeline_connection(database) as conn:
        assert conn.scalar(
            select(scores.c.suitability_score),
        ) == 8
