from sqlalchemy import inspect, select

from aptivi.config import loaders
from aptivi.domain.apply.claims import mark_result
from aptivi.domain.apply.manual import reset_failed
from aptivi.domain.apply.outcomes import classify_result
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


def test_interrupted_application_is_not_reset_for_retry(seed_job, read_job):
    url = "https://example.invalid/job/123"
    seed_job(url)
    status, reason = classify_result("needs_review:interrupted")
    mark_result(url, status, reason)

    assert reset_failed() == 0
    assert read_job(url)["apply_status"] == "needs_review"
    assert read_job(url)["apply_error"] == "interrupted"
