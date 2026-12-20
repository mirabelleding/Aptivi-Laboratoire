import logging
from types import SimpleNamespace

import pytest
from aptivi.runtime.config import loaders as config_loaders
from aptivi.runtime.infrastructure import rate_limit as limits
from aptivi.vacancies.storage._database import pipeline_connection


@pytest.fixture(autouse=True)
def reset_budgets():
    limits.configure_discovery({
        "discovery": {
            "requests_per_second": 10,
            "jobspy_interval_seconds": 1,
        },
    })
    yield
    limits.configure_discovery({})


def test_workday_pagination_failure_retains_first_page(monkeypatch):
    from aptivi.vacancies.discovery import workday
    monkeypatch.setattr(
        config_loaders,
        "load_search_config",
        lambda: {},
    )
    def search(employer, text, limit, offset):
        if offset:
            raise limits.RateLimited("HTTP 429")

        return {
            "total": 21,
            "jobPostings": [
                {
                    "title": "Engineer",
                    "locationsText": "Toronto",
                    "externalPath": "/job/one",
                },
            ],
        }
    monkeypatch.setattr(workday, "workday_search", search)
    outcome = {}
    rows = workday.search_employer(
        "acme",
        {"name": "Acme"},
        "Engineer",
        location_filter=False,
        outcome=outcome,
    )

    assert len(rows) == 1
    assert outcome["pages"] == 1 and outcome["error"]


def test_workday_initial_failure_distinguished_from_empty(
    monkeypatch,
):
    from aptivi.vacancies.discovery import workday
    monkeypatch.setattr(
        config_loaders,
        "load_search_config",
        lambda: {},
    )
    def search(*args, **kwargs):
        raise limits.RateLimited("HTTP 429")
    monkeypatch.setattr(workday, "workday_search", search)
    result = workday._process_one(
        "acme",
        {"acme": {"name": "Acme"}},
        "Engineer",
        False,
        [],
        [],
        {},
    )

    assert (
        result["failed"]
        and result["error"]
        and result["found"] == 0
    )


@pytest.fixture
def workday_conn(tmp_path):
    with pipeline_connection(tmp_path / "pipeline.db") as conn:
        yield conn


def test_workday_details_reused_across_queries(
    monkeypatch,
    workday_conn,
):
    from aptivi.vacancies.discovery import workday
    conn = workday_conn
    employer = {
        "name": "Acme",
        "base_url": "https://example.org",
        "tenant": "x",
        "site_id": "y",
    }

    listing = {
        "external_path": "/job/1",
        "title": "Engineer",
        "location": "Toronto",
    }
    calls = []
    def detail(*args):
        calls.append(1)

        return {
            "jobPostingInfo": {
                "jobDescription": "<p>description</p>",
                "externalUrl": "https://example.org/job/1",
            },
        }
    monkeypatch.setattr(workday, "workday_detail", detail)
    first = workday._fetch_one_detail(
        employer,
        dict(listing),
        conn,
        24,
    )

    second = workday._fetch_one_detail(
        employer,
        dict(listing),
        conn,
        24,
    )

    assert calls == [1]
    assert (
        first["full_description"]
        == second["full_description"]
        == "description"
    )


def test_jobspy_one_limited_board_does_not_discard_other_board(
    monkeypatch,
):
    pytest.importorskip("jobspy")
    import pandas as pd
    from aptivi.vacancies.discovery import jobspy
    calls = []
    def scrape(**kwargs):
        site = kwargs["site_name"][0]
        calls.append(site)

        if site == "indeed":
            logging.getLogger("jobspy.indeed").error("response status code 429")

            return pd.DataFrame()

        return pd.DataFrame([{"title": "Engineer"}])
    monkeypatch.setattr(jobspy, "scrape_jobs", scrape)
    data, errors, complete = jobspy._scrape_sites({
        "site_name": ["indeed", "linkedin"],
    })

    assert len(data) == 1 and errors == 1 and complete == 1
    assert limits.budget_for("jobspy:indeed").deferred

    jobspy._scrape_sites({"site_name": ["indeed"]})
    assert calls == ["indeed", "linkedin"]


def test_enrichment_defers_after_429_without_new_navigation():
    from aptivi.vacancies.enrichment import crawler
    calls = []
    class Page:
        def goto(self, url, **kwargs):
            calls.append(url)

            return SimpleNamespace(status=429)
    page = Page()
    first = crawler.scrape_detail_page(
        page,
        "https://example.org/job/1",
    )

    second = crawler.scrape_detail_page(
        page,
        "https://example.org/job/2",
    )

    assert first["status"] == second["status"] == "deferred"
    assert calls == ["https://example.org/job/1"]


def test_partial_failure_counts():
    from aptivi.vacancies.discovery.results import DiscoveryResult
    result = DiscoveryResult.from_provider(
        "workday",
        {
            "attempted": 3,
            "errors": 2,
            "failed": 1,
        },
    )

    assert (
        result.status,
        result.errors,
        result.failed,
        result.partial,
    ) == (
        "partial",
        2,
        1,
        1,
    )
