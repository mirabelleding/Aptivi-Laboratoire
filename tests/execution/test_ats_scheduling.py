from concurrent.futures import ThreadPoolExecutor

import pytest
from aptivi.automation.apply.execution.scheduling import (
    acquire_job,
    ats_provider,
    mark_result,
)


@pytest.mark.parametrize(
    ("url", "application_url", "expected"),
    [
        (
            "https://www.linkedin.com/jobs/view/1",
            "https://job-boards.greenhouse.io/a/jobs/1",
            "greenhouse",
        ),
        (
            "https://boards.eu.greenhouse.io/b/jobs/2",
            None,
            "greenhouse",
        ),
        ("https://jobs.lever.co/a/1", None, "lever"),
        ("https://jobs.eu.lever.co/b/2", None, "lever"),
        ("https://jobs.ashbyhq.com/a/1", None, "ashby"),
        (
            "https://a.wd1.myworkdayjobs.com/en-US/careers/job/1",
            None,
            "workday",
        ),
        ("https://a.icims.com/jobs/1", None, "icims"),
        ("https://greenhouse.io.example.com/a", None, "unknown"),
        ("https://jobs.example.com/a", None, "unknown"),
        (
            "https://boards.greenhouse.io/a/jobs/1",
            "https://jobs.example.com/a",
            "unknown",
        ),
        (None, None, "unknown"),
        ("http://[invalid", None, "unknown"),
    ],
)
def test_provider(url, application_url, expected):
    assert ats_provider(url, application_url) == expected


def test_atomic_capacity_and_release(seed_job):
    urls = [
        "https://boards.greenhouse.io/a/jobs/1",
        "https://boards.eu.greenhouse.io/b/jobs/2",
        "https://jobs.lever.co/c/3",
        "https://jobs.eu.lever.co/d/4",
        "https://jobs.ashbyhq.com/e/5",
        "https://jobs.example.com/f",
        "https://careers.example.org/g",
    ]

    for url in urls:
        seed_job(url)

    def claim(worker_id):
        return acquire_job(worker_id=worker_id)

    with ThreadPoolExecutor(max_workers=7) as executor:
        claimed = list(
            executor.map(
                claim,
                range(7),
            ),
        )

    providers = [
        ats_provider(job["url"])
        for job in claimed
        if job is not None
    ]

    assert sorted(providers) == [
        "ashby",
        "greenhouse",
        "lever",
        "unknown",
    ]
    assert acquire_job() is None

    active_greenhouse = next(
        job["url"]
        for job in claimed
        if job and ats_provider(job["url"]) == "greenhouse"
    )
    mark_result(active_greenhouse, "human_required")
    next_job = acquire_job()

    assert next_job is not None
    assert next_job["url"] != active_greenhouse
    assert ats_provider(next_job["url"]) == "greenhouse"
