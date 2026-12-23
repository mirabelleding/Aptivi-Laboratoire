import pytest

from aptivi.config import loaders as config_loaders
from aptivi.vacancies.database import open_pipeline_database
from aptivi.vacancies.reconciliation import reconcile_batch
from aptivi.vacancies.repository import get_stats
from aptivi.vacancies.schema import (
    applications,
    job_sources,
    jobs,
    scores,
)

DIRECT = "https://boards.greenhouse.io/acme/jobs/123"
ALIAS = "https://job-boards.greenhouse.io/acme/jobs/123"


@pytest.fixture
def status_db(tmp_path, monkeypatch):
    monkeypatch.setattr(
        config_loaders,
        "load_search_config",
        lambda: {"exclude_employers": ["Excluded Employer"]},
    )
    db = open_pipeline_database(tmp_path / "pipeline.db")
    rows = [
        ("ready7", 7, None, None, 0),
        (DIRECT, 9, None, None, 0),
        ("low_score", 6, None, None, 0),
        ("unscored", None, None, None, 0),
        ("failed", 9, "failed", None, 1),
        ("dry_run", 9, "dry_run", None, 0),
        ("manual", 9, "manual", None, 0),
        ("human", 9, "human_required", None, 0),
        ("new_status", 9, "custom_status", None, 0),
        ("applied", 9, "applied", "2026-12-01", 0),
        ("legacy_applied", 9, None, "2026-12-01", 0),
        ("inactive", 9, None, None, 0),
        (ALIAS, 9, None, None, 0),
        ("reset", 8, None, None, 99),
    ]

    try:
        with db.engine.begin() as conn:
            for url, score, status, applied, attempts in rows:
                destination = (
                    DIRECT if url in {DIRECT, ALIAS}
                    else f"https://example.org/jobs/{url}"
                )
                if url == ALIAS:
                    reconcile_batch(conn, [{"url": url, "application_url": DIRECT}])
                    continue

                reconcile_batch(conn, [{
                    "url": url,
                    "application_url": destination,
                    "description": "description",
                    "description_complete": 1,
                    "is_active": int(url != "inactive"),
                }])
                job_id = conn.scalar(
                    jobs.select().with_only_columns(jobs.c.job_id)
                    .where(jobs.c.url == url),
                )

                if score is not None:
                    conn.execute(
                        scores.insert()
                        .values(
                            job_id=job_id,
                            suitability_score=score,
                            desirability_score=score,
                        ),
                    )

                if status or applied or attempts:
                    conn.execute(
                        applications.insert()
                        .values(
                            job_id=job_id,
                            apply_status=status,
                            applied_at=applied,
                            apply_attempts=attempts,
                        ),
                    )

            yield conn

    finally:
        db.dispose()


def test_dynamic_application_counts(status_db):
    stats = get_stats(status_db)
    assert stats["application_counts"] == {
        "applied": 1,
        "custom_status": 1,
        "dry_run": 1,
        "failed": 1,
        "human_required": 1,
        "manual": 1,
    }
    assert stats["human_required"] == 1
    assert stats["manual"] == 1

    assert stats["applied"] == 2
    assert stats["total"] == 13
    assert stats["source_records"] == 14

    assert stats["active_vacancies"] == 12
    assert stats["with_description"] == 13
    assert stats["scored"] == 12
    assert stats["unscored"] == 1
    assert stats["pending_detail"] == 0
    assert stats["score_distribution"] == [
        (9, 9),
        (8, 1),
        (7, 1),
        (6, 1),
    ]

    assert stats["applied_score_distribution"] == [
        (9, 2),
        (8, 0),
        (7, 0),
        (6, 0),
    ]


@pytest.mark.parametrize(
    "threshold,expected",
    [
        (6, 4),
        (7, 3),
        (8, 2),
        (9, 1),
        (10, 0),
    ],
)
def test_ready_to_apply_threshold(status_db, threshold, expected):
    assert (
        get_stats(status_db, min_score=threshold)["ready_to_apply"]
        == expected
    )


def test_default_threshold(status_db):
    assert (
        get_stats(status_db)
        == get_stats(status_db, min_score=7)
    )


def test_attempt_counter_does_not_define_readiness(status_db):
    before = get_stats(status_db)
    status_db.execute(
        applications.update()
        .values(apply_attempts=100),
    )
    assert get_stats(status_db) == before


def test_reset_reflected_immediately(status_db):
    status_db.execute(
        applications.update()
        .where(applications.c.apply_status == "human_required")
        .values(apply_status=None),
    )
    stats = get_stats(status_db)
    assert "human_required" not in stats["application_counts"]
    assert stats["human_required"] == 0
    assert stats["ready_to_apply"] == 4


def test_employer_exclusion_through_alias(status_db):
    status_db.execute(
        job_sources.update()
        .where(job_sources.c.source_url == ALIAS)
        .values(employer="Excluded Employer"),
    )
    stats = get_stats(status_db)
    assert stats["excluded_by_employer"] == 1
    assert stats["ready_to_apply"] == 2
    assert stats["total"] == 13
