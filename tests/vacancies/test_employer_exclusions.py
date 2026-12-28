import pytest
from sqlalchemy import func, select

from aptivi.config import loaders as config_loaders
from aptivi.domain.apply import claims as scheduling
from aptivi.vacancies.database import pipeline_connection
from aptivi.vacancies.employers import (
    normalize_employer,
    structured_employer,
)
from aptivi.vacancies.exclusions import EmployerExclusions
from aptivi.vacancies.queue import prepare_work_queue
from aptivi.vacancies.repository import get_jobs_by_stage, remember_employer, store_jobs
from aptivi.vacancies.schema import (
    applications,
    jobs,
)


def test_employer_matching():
    policy = EmployerExclusions({
        "exclude_employers": ["Acme Inc.", "TCS"],
    })

    assert policy.matches(" ACME, Incorporated ")
    assert policy.matches("tcs")
    assert not policy.matches("Acme Research", "not disclosed", None)
    assert normalize_employer("N/A") == ""


def test_structured_employer():
    assert structured_employer([
        {
            "@graph": [
                {
                    "@type": "JobPosting",
                    "hiringOrganization": {"name": "Acme"},
                },
            ],
        },
    ]) == "Acme"

    assert structured_employer([
        {
            "@type": "Organization",
            "name": "Acme",
        },
    ]) is None

    assert structured_employer([
        {
            "@type": "JobPosting",
            "hiringOrganization": {"name": "A"},
        },
        {
            "@type": "JobPosting",
            "hiringOrganization": {"name": "B"},
        },
    ]) is None


@pytest.fixture
def excluded_search(pipeline_db, monkeypatch):
    search = {"exclude_employers": ["Acme"]}
    monkeypatch.setattr(
        config_loaders,
        "load_search_config",
        lambda: search,
    )

    return search


def test_discovery_and_reversible_queues(excluded_search, seed_job):
    with pipeline_connection() as conn, conn.begin():
        assert store_jobs(
            conn,
            [
                {
                    "url": "https://example.com/1",
                    "employer": "Acme Ltd",
                },
                {
                    "url": "https://example.com/2",
                    "employer": "Other",
                },
                {"url": "https://example.com/3"},
            ],
            "board",
            "css_selectors",
        ) == (2, 0)

    seed_job(
        "https://example.com/legacy",
        employer="Acme",
        score=9,
    )

    with pipeline_connection() as conn, conn.begin():
        assert conn.scalar(
            select(
                func.count()
            )
            .select_from(jobs),
        ) == 3

        queue = prepare_work_queue(conn)

        assert conn.scalar(
            select(
                func.count()
            )
            .select_from(queue),
        ) == 2

        assert get_jobs_by_stage(
            conn,
            "pending_apply",
            min_score=7,
        ) == []

        excluded_search["exclude_employers"] = []
        queue = prepare_work_queue(conn)

        assert conn.scalar(
            select(
                func.count()
            )
            .select_from(queue),
        ) == 3

        assert len(
            get_jobs_by_stage(
                conn,
                "pending_apply",
                min_score=7,
            )
        ) == 1


def test_alias_exclusion_and_targeted_application(
    excluded_search,
    seed_job,
):
    url = "https://boards.greenhouse.io/example/jobs/123"
    alias = "https://job-boards.greenhouse.io/example/jobs/123"
    seed_job(url, score=9)
    from aptivi.vacancies.reconciliation import reconcile_batch

    with pipeline_connection() as conn, conn.begin():
        reconcile_batch(conn, [
            {"url": url, "application_url": url},
            {"url": alias, "application_url": url, "employer": "Acme Inc."},
        ])

    with pipeline_connection() as conn, conn.begin():
        queue = prepare_work_queue(conn)

        assert conn.scalar(
            select(
                func.count()
            )
            .select_from(jobs),
        ) == 1

        assert conn.scalar(
            select(
                func.count()
            )
            .select_from(queue),
        ) == 0

    assert scheduling.acquire_job(target_url=url) is None
    assert scheduling.acquire_job() is None

    with pipeline_connection() as conn:
        assert conn.scalar(
            select(
                func.count()
            )
            .select_from(applications),
        ) == 0

    excluded_search["exclude_employers"] = []
    assert scheduling.acquire_job(target_url=url) is not None


def test_skips_excluded_ats_boards_before_network():
    from aptivi.domain.acquire.discovery.ats.crawler import run_ats_crawl

    def unexpected(*args):
        pytest.fail("An excluded board should not be fetched")
    result = run_ats_crawl(
        "greenhouse",
        unexpected,
        employers={"acme": {"name": "Acme Inc."}},
        search={
            "exclude_employers": ["Acme"],
            "queries": [
                {
                    "query": "engineer",
                    "tier": 1,
                },
            ],
        },
    )

    assert result["status"] == "skipped"


def test_skips_excluded_workday_employers_before_network(monkeypatch):
    from aptivi.domain.acquire.discovery import workday

    def unexpected(*args, **kwargs):
        pytest.fail("An excluded employer should not be fetched")
    monkeypatch.setattr(workday, "_process_one", unexpected)
    result = workday.scrape_employers(
        "engineer",
        {"acme": {"name": "Acme Inc."}},
        search_cfg={"exclude_employers": ["Acme"]},
    )

    assert result["attempted"] == 0


def test_employer_backfill_preserves_application_state(
    seed_job,
    read_job,
):
    url = "https://example.com/corporate"
    seed_job(
        url,
        application={
            "apply_status": "failed",
            "apply_attempts": 2,
        },
    )
    other = "https://example.com/board"
    seed_job(other)

    with pipeline_connection() as conn, conn.begin():
        remember_employer(conn, url, "Acme")

    state = read_job(url)

    assert state["employer"] == "Acme"
    assert state["apply_status"] == "failed"
    assert state["apply_attempts"] == 2
    assert read_job(other)["employer"] is None
