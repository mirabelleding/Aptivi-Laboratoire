import pytest
from sqlalchemy import inspect, select

from aptivi.config import loaders
from aptivi.execution.claims import mark_result
from aptivi.execution.manual import reset_failed
from aptivi.execution.outcomes import classify_result
from aptivi.vacancies.database import pipeline_connection
from aptivi.vacancies.repository import get_jobs_by_stage, get_stats
from aptivi.vacancies.schema import scores


def test_weight_changes_do_not_require_rescoring(seed_job, monkeypatch):
    url = "https://example.invalid/jobs/123"
    job_id = seed_job(url)
    search = {"scoring": {"weights": {"suitability": 0.5, "desirability": 0.5}}}
    monkeypatch.setattr(loaders, "load_search_config", lambda: search)

    with pipeline_connection() as conn, conn.begin():
        conn.execute(
            scores.update()
            .where(scores.c.job_id == job_id)
            .values(suitability_score=10, desirability_score=5),
        )
        assert get_jobs_by_stage(conn, "pending_apply", min_score=8)[0]["fit_score"] == 8
        assert get_stats(conn, min_score=8)["ready_to_apply"] == 1

        search["scoring"]["weights"] = {"suitability": 0.2, "desirability": 0.8}

        assert not get_jobs_by_stage(conn, "pending_apply", min_score=8)
        assert get_stats(conn, min_score=8)["ready_to_apply"] == 0
        assert conn.scalar(select(scores.c.suitability_score)) == 10
        assert conn.scalar(select(scores.c.desirability_score)) == 5
        assert "fit_score" not in {column["name"] for column in inspect(conn).get_columns("scores")}


def test_legacy_score_migration_preserves_assessments(seed_job, pipeline_db):
    seed_job("https://example.invalid/job")

    with pipeline_connection() as conn, conn.begin():
        conn.exec_driver_sql("ALTER TABLE scores ADD COLUMN fit_score INTEGER")
        conn.exec_driver_sql("UPDATE scores SET fit_score=8")

    with pipeline_connection(pipeline_db) as conn:
        assert conn.scalar(select(scores.c.suitability_score)) == 8
        assert "fit_score" not in {column["name"] for column in inspect(conn).get_columns("scores")}


def test_legacy_aggregate_only_migration_refuses_data_loss(seed_job, pipeline_db):
    seed_job("https://example.invalid/job")

    with pipeline_connection() as conn, conn.begin():
        conn.exec_driver_sql("ALTER TABLE scores ADD COLUMN fit_score INTEGER")
        conn.exec_driver_sql(
            "UPDATE scores SET fit_score=8, desirability_score=NULL",
        )

    with pytest.raises(RuntimeError, match="backfilled or cleared"):
        with pipeline_connection(pipeline_db):
            pytest.fail("Aggregate-only score must be preserved")


def test_interrupted_application_is_not_reset_for_retry(seed_job, read_job):
    url = "https://example.invalid/job"
    seed_job(url)
    status, reason = classify_result("needs_review:interrupted")
    mark_result(url, status, reason)

    assert reset_failed() == 0
    assert read_job(url)["apply_status"] == "needs_review"
    assert read_job(url)["apply_error"] == "interrupted"
