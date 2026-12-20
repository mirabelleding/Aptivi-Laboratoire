import logging
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from urllib.error import HTTPError

import pytest
from aptivi.runtime.infrastructure import rate_limit as limits
from aptivi.vacancies.discovery import workday_cache
from aptivi.vacancies.discovery.jobspy_errors import capture_provider_errors
from aptivi.vacancies.discovery.smartextract.intelligence import (
    _structured_response,
    _unique_structured,
)
from aptivi.vacancies.storage._database import pipeline_connection


def test_retry_after_both_formats():
    assert limits.retry_after_seconds("45") == 45
    assert limits.retry_after_seconds("invalid") is None
    future = format_datetime(
        datetime.now(timezone.utc) + timedelta(seconds=90),
        usegmt=True,
    )

    assert 88 <= limits.retry_after_seconds(future) <= 90


def test_long_retry_after_defers_without_another_request():
    budget = limits.RequestBudget("test", interval=0, max_wait=1)
    calls = []
    def fail():
        calls.append(1)
        raise HTTPError(
            "https://example.org",
            429,
            "Too Many Requests",
            {"Retry-After": "600"},
            None,
        )
    with pytest.raises(limits.RateLimited):
        budget.call(fail)
    with pytest.raises(limits.RateLimited):
        budget.call(fail)
    assert calls == [1]


def test_retry_after_not_shortened(monkeypatch):
    now = [0.0]
    sleeps = []
    monkeypatch.setattr(limits.time, "monotonic", lambda: now[0])
    def sleep(delay):
        sleeps.append(delay)
        now[0] += delay
    monkeypatch.setattr(limits.time, "sleep", sleep)
    budget = limits.RequestBudget(
        "test",
        interval=1,
        max_retries=1,
        max_wait=100,
    )
    calls = []
    def request():
        calls.append(now[0])

        if len(calls) == 1:
            raise HTTPError(
                "https://example.org",
                429,
                "Too Many Requests",
                {"Retry-After": "40"},
                None,
            )

        return "ok"

    assert budget.call(request) == "ok"
    assert calls == [0, 40]
    assert sleeps == [40]


def test_browser_and_direct_provider_share_cooldown():
    limits.configure_discovery({})

    try:
        limits.budget_for("workday").defer()

        assert limits.browser_budget(
            "https://acme.wd1.myworkdayjobs.com/job/1",
        ).deferred
        assert not limits.browser_budget("https://unrelated.example/jobs").deferred
        limits.budget_for("jobspy:indeed").defer()

        assert limits.browser_budget("https://ca.indeed.com/viewjob").deferred

    finally:
        limits.configure_discovery({})


def test_jobspy_logged_429_without_exception():
    with capture_provider_errors() as errors:
        logging.getLogger("jobspy.indeed").error("response status code 429")
    assert errors.failed and errors.limited


def test_jobspy_ignores_other_logger():
    with capture_provider_errors() as errors:
        logging.getLogger("unrelated").error("429")
    assert not errors.failed


@pytest.fixture
def workday_conn(tmp_path):
    with pipeline_connection(tmp_path / "pipeline.db") as conn:
        yield conn


def test_workday_detail_cache(workday_conn):
    conn = workday_conn
    employer = {
        "base_url": "https://example.org",
        "tenant": "x",
        "site_id": "y",
    }

    job = {
        "external_path": "/job/1",
        "title": "Engineer",
        "location": "Toronto",
        "posted": "Today",
    }
    detail = {"jobPostingInfo": {"jobDescription": "example"}}
    assert workday_cache.load(conn, employer, job, 24) is None
    workday_cache.save(conn, employer, job, detail)

    assert workday_cache.load(
        conn,
        employer,
        {
            **job,
            "posted": "Yesterday",
        },
        24,
    ) == detail

    assert workday_cache.load(
        conn,
        employer,
        {
            **job,
            "title": "New title",
        },
        24,
    ) is None
    assert workday_cache.load(conn, employer, job, 0) is None


@pytest.mark.parametrize(
    "kind,mime,url,body",
    [
        (
            "image",
            "image/png",
            "https://example.org/api/logos/company",
            "binary",
        ),
        (
            "fetch",
            "image/svg+xml",
            "https://example.org/api/company",
            "<svg/>",
        ),
        (
            "xhr",
            "text/html",
            "https://example.org/api/jobs",
            "<html/>",
        ),
        (
            "xhr",
            "application/json",
            "https://example.org/api/logos/company",
            '{"logo":"x"}',
        ),
        (
            "xhr",
            "application/json",
            "https://example.org/api/jobs",
            "not json",
        ),
    ],
)
def test_assets_not_sent_to_judge(kind, mime, url, body):
    assert _structured_response(url, 200, kind, mime, body) is None


def test_valid_json_and_distinct_pagination():
    url = "https://example.org/api/jobs"
    data = _structured_response(
        url,
        200,
        "xhr",
        "application/json",
        '[{"title":"Engineer"}]',
    )

    first = {
        "url": url,
        "status": 200,
        "_raw_data": data,
    }

    second = {
        **first,
        "_raw_data": [{"title": "Other"}],
    }

    assert list(_unique_structured([first, first, second])) == [
        first,
        second,
    ]

    assert _structured_response(
        url,
        429,
        "xhr",
        "application/json",
        "{}",
    ) is None
