from sqlalchemy import select

from aptivi.domain.acquire.enrichment.persistence import (
    pending_detail_jobs,
    pending_fields,
    persist_detail,
)
from aptivi.domain.acquire.requirements import missing_fields
from aptivi.domain.apply.claims import acquire_job
from aptivi.vacancies.database import pipeline_connection
from aptivi.vacancies.reconciliation import reconcile_batch
from aptivi.vacancies.repository import get_jobs_by_stage
from aptivi.vacancies.schema import job_state


def test_description_length_and_previous_attempt_do_not_define_readiness(
    pipeline_db,
):
    url = "https://example.org/jobs/123"
    with pipeline_connection() as conn, conn.begin():
        reconcile_batch(conn, [{
            "url": url,
            "site": "board",
            "description": "A" * 1000,
            "description_complete": 0,
            "application_url": url,
            "detail_scraped_at": "earlier",
        }])
        assert pending_fields(conn, url) == {"description"}
        assert len(pending_detail_jobs(conn)) == 1
        assert get_jobs_by_stage(conn, "pending_score") == []

    assert acquire_job(target_url=url) is None

    with pipeline_connection() as conn:
        assert persist_detail(
            conn, url, {}, {"description": "Short but complete."},
        )

        with conn.begin():
            assert pending_detail_jobs(conn) == []
            assert len(get_jobs_by_stage(conn, "pending_score")) == 1
            row = conn.execute(select(job_state)).mappings().one()
            assert row["description"] == "Short but complete."


def test_destination_is_independent_of_description():
    assert missing_fields({
        "description": "Complete",
        "description_complete": 1,
        "application_url": "https://example.org/careers/apply",
    }) == {"application_url"}


def test_detail_extraction_only_requests_missing_fields(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from aptivi.domain.acquire.enrichment import crawler

    url = "https://example.org/jobs/123"
    page = SimpleNamespace(
        url=url,
        goto=lambda *args, **kwargs: SimpleNamespace(status=200),
        wait_for_load_state=lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        crawler,
        "browser_budget",
        lambda url: SimpleNamespace(slot=nullcontext),
    )
    monkeypatch.setattr(
        crawler,
        "collect_detail_intelligence",
        lambda page: {"json_ld": []},
    )
    monkeypatch.setattr(
        crawler,
        "extract_description_deterministic",
        lambda page: "Short but complete.",
    )

    def unexpected(*args):
        raise AssertionError("The destination is already known")

    monkeypatch.setattr(crawler, "extract_apply_url_deterministic", unexpected)
    monkeypatch.setattr(crawler, "extract_with_llm", unexpected)
    result = crawler.scrape_detail_page(page, url, frozenset({"description"}))

    assert result["status"] == "ok"
    assert result["description"] == "Short but complete."
    assert result["application_url"] is None
    assert result["tier_used"] == 2
