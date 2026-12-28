from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from aptivi.domain.acquire.discovery.ats.lifecycle import (
    fresh_enough,
    reconcile_snapshot,
    record_health,
    timestamp,
)
from aptivi.domain.acquire.discovery.locations import location_matches
from aptivi.vacancies.database import pipeline_connection
from aptivi.vacancies.schema import (
    ats_board_health,
    enrichment,
    job_state,
    jobs,
    scores,
)


def test_country_aware_remote():
    cfg = {
        "ats_remote_countries": ["Canada"],
        "location_accept": ["Toronto", "Remote"],
        "location_reject_non_remote": ["US"],
    }

    for loc in (
        "Remote - Canada",
        "Toronto | Remote",
        "Remote - Canada and United States",
        "Worldwide",
        "North America Remote",
        "Toronto Hybrid",
    ):
        assert location_matches(loc, cfg), loc

    for loc in (
        "Remote US",
        "Remote - California",
        "Remote Australia",
        "Remote",
        "Remote except Canada",
        "Remote Canada - US only",
        "Hybrid San Francisco",
    ):
        assert not location_matches(loc, cfg), loc

    assert location_matches(
        "Remote",
        {
            **cfg,
            "ats_allow_unscoped_remote": True,
        },
    )


def test_provider_timestamps():
    assert timestamp(1700000000000) == "2023-11-14T22:13:20+00:00"
    assert (
        timestamp("2026-12-01T00:00:00Z")
        == "2026-12-01T00:00:00+00:00"
    )
    assert timestamp("2026-12-01") is None
    assert fresh_enough({}, 24)

    assert not fresh_enough(
        {"posted_at":"2026-12-01T00:00:00+00:00"},
        24,
        datetime(2026,12,3,tzinfo=timezone.utc),
    )


@pytest.fixture
def conn(tmp_path):
    with pipeline_connection(tmp_path / "pipeline.db") as conn:
        yield conn


@pytest.fixture
def posting():
    return {
        "url": "https://boards.greenhouse.io/acme/jobs/123",
        "application_url": "https://job-boards.greenhouse.io/acme/jobs/123",
        "title": "Engineer",
        "description": "first",
        "location": "Toronto",
    }


def crawl(conn, rows, matches):
    with conn.begin():
        conn.exec_driver_sql("BEGIN IMMEDIATE")

        return reconcile_snapshot(
            conn,
            rows,
            matches,
            "Acme",
            "greenhouse",
            "acme",
        )


def test_snapshot_lifecycle_and_failure(conn, posting):
    c = jobs.c
    state = select(c.is_active, c.ats_missing_count, c.closed_at)

    assert crawl(conn, [posting], [posting]) == (1, 0)
    assert crawl(conn, [posting], []) == (0, 0)

    with conn.begin():
        assert conn.execute(state).one() == (1, 0, None)

    assert crawl(conn, [], []) == (0, 0)

    with conn.begin():
        record_health(
            conn,
            "greenhouse",
            "acme",
            "Acme",
            error="HTTP 429",
        )

        assert conn.execute(state).one() == (1, 1, None)
        assert conn.scalar(
            select(ats_board_health.c.consecutive_failures),
        ) == 1

    assert crawl(conn, [], []) == (0, 0)

    with conn.begin():
        active, count, closed = conn.execute(state).one()

        assert (active, count) == (0, 2)
        assert closed is not None

    assert crawl(conn, [posting], [posting]) == (0, 1)

    with conn.begin():
        assert conn.execute(state).one() == (1, 0, None)
        assert conn.scalar(
            select(ats_board_health.c.consecutive_failures),
        ) == 0


@pytest.mark.parametrize("fit_score", [None, 0, 8])
def test_snapshot_refresh_preserves_scored_description(
    conn,
    posting,
    fit_score,
):
    assert crawl(conn, [posting], [posting]) == (1, 0)

    with conn.begin():
        job_id = conn.scalar(
            select(jobs.c.job_id),
        )

        if fit_score is not None:
            conn.execute(
                scores.insert()
                .values(
                    job_id=job_id,
                    suitability_score=fit_score,
                    desirability_score=fit_score,
                ),
            )
        old = conn.execute(
            select(job_state),
        ).mappings().one()

    changed = {
        **posting,
        "description": "changed",
        "application_url": posting["application_url"] + "/apply",
    }

    assert crawl(conn, [changed], [changed]) == (0, 1)

    with conn.begin():
        row = conn.execute(
            select(job_state),
        ).mappings().one()

        assert row["job_id"] == job_id
        assert row["suitability_score"] == fit_score
        assert row["description"] == (
            "changed" if fit_score is None else "first"
        )

        assert row["detail_scraped_at"] == old["detail_scraped_at"]
        assert row["application_url"] == changed["application_url"]


def test_snapshot_failure_rolls_back_all_stage_writes(conn, posting):
    malformed = {
        **posting,
        "url": "https://boards.greenhouse.io/acme/jobs/456",
        "application_url": "https://boards.greenhouse.io/acme/jobs/456",
        "title": "Another engineer",
    }
    # Force an enrichment failure after source insertion.
    del malformed["application_url"]

    with pytest.raises(KeyError):
        crawl(conn, [posting, malformed], [posting, malformed])

    with conn.begin():
        assert conn.execute(
            select(jobs),
        ).all() == []
        assert conn.execute(
            select(enrichment),
        ).all() == []
        assert conn.execute(
            select(ats_board_health),
        ).all() == []
