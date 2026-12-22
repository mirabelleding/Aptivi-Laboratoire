import pytest
from sqlalchemy import func, select

from aptivi.config import loaders as config_loaders
from aptivi.vacancies.canonical import refresh_canonical_jobs, url_key
from aptivi.vacancies.database import open_pipeline_database
from aptivi.vacancies.queue import (
    is_current_work_item,
    prepare_work_queue,
    resolve_target,
)
from aptivi.vacancies.schema import (
    applications,
    canonical_sync,
    canonical_vacancies,
    enrichment,
    job_aliases,
    jobs,
    scores,
)

DIRECT = "https://job-boards.greenhouse.io/acme/jobs/123"
ALIAS = "https://www.linkedin.com/jobs/view/123456789"


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(
        config_loaders,
        "load_search_config",
        lambda: {"exclude_employers": ["Excluded Employer"]},
    )
    db = open_pipeline_database(tmp_path / "pipeline.db")

    try:
        yield db

    finally:
        db.dispose()


def add(conn, url, app=None, **fields):
    job_id = conn.execute(
        jobs.insert()
        .values(
            url=url,
            title="Software Engineer",
            site="Acme",
            **{
                key: value
                for key, value in fields.items()
                if key in jobs.c
            },
        ),
    ).inserted_primary_key[0]

    conn.execute(
        enrichment.insert()
        .values(
            job_id=job_id,
            application_url=app,
            full_description=fields.get("full_description"),
        ),
    )

    if "fit_score" in fields:
        conn.execute(
            scores.insert()
            .values(
                job_id=job_id,
                suitability_score=fields["fit_score"],
                desirability_score=fields["fit_score"],
            ),
        )

    return job_id


def test_canonical_index_preserves_source_rows_and_scores(db):
    with db.engine.begin() as conn:
        direct_id = add(
            conn,
            DIRECT,
            DIRECT,
            full_description="job",
            ats_provider="greenhouse",
        )

        alias_id = add(
            conn,
            ALIAS,
            DIRECT,
            full_description="job",
            fit_score=8,
        )
        queue = prepare_work_queue(conn)

        assert conn.execute(
            select(
                queue.c.job_id,
                queue.c.url,
                queue.c.suitability_score,
            ),
        ).all() == [(alias_id, ALIAS, 8)]

        assert conn.scalar(
            select(
                func.count(),
            )
            .select_from(jobs)
        ) == 2

        assert conn.scalar(
            select(
                func.count(),
            )
            .select_from(canonical_vacancies),
        ) == 1
        assert resolve_target(conn, DIRECT) == ALIAS
        assert not is_current_work_item(conn, DIRECT)
        assert is_current_work_item(conn, ALIAS)

        assert set(
            conn.scalars(
                select(job_aliases.c.job_id),
            ),
        ) == {
            direct_id,
            alias_id,
        }


def test_late_enrichment_and_review_preserve_identity(db):
    with db.engine.begin() as conn:
        direct_id = add(conn, DIRECT, DIRECT)
        alias_id = add(conn, ALIAS, fit_score=9)
        refresh_canonical_jobs(conn)
        assert conn.scalar(
            select(
                func.count(),
            )
            .select_from(canonical_vacancies),
        ) == 2

        conn.execute(
            applications
            .insert()
            .values(
                job_id=direct_id,
                apply_status="needs_review",
            ),
        )

        conn.execute(
            enrichment.update()
            .where(enrichment.c.job_id == alias_id)
            .values(application_url=DIRECT),
        )
        queue = prepare_work_queue(conn)
        assert conn.scalars(
            select(queue.c.url),
        ).all() == [DIRECT]
        conn.execute(
            applications.insert()
            .values(
                job_id=alias_id,
                applied_at="now",
                apply_status="applied",
            ),
        )
        queue = prepare_work_queue(conn)

        assert conn.scalars(
            select(queue.c.url)
        ).all() == [ALIAS]


def test_closed_board_excludes_alias_without_deleting_history(db):
    with db.engine.begin() as conn:
        direct_id = add(
            conn,
            DIRECT,
            DIRECT,
            ats_provider="greenhouse",
            last_checked_at="now",
            is_active=0,
        )
        add(conn, ALIAS, DIRECT, fit_score=8)
        queue = prepare_work_queue(conn)

        assert not conn.execute(
            select(queue),
        ).all()

        assert conn.scalar(
            select(
                func.count(),
            )
            .select_from(jobs),
        ) == 2

        conn.execute(
            jobs.update()
            .where(jobs.c.job_id == direct_id)
            .values(is_active=1),
        )
        queue = prepare_work_queue(conn)
        assert conn.scalar(
            select(
                func.count(),
            )
            .select_from(queue)
        ) == 1


def test_no_fuzzy_merging_or_generic_apply_url(db):
    with db.engine.begin() as conn:
        add(
            conn,
            "https://example.com/a",
            "https://example.com/careers/apply",
        )

        add(
            conn,
            "https://example.com/b",
            "https://example.com/careers/apply",
        )
        refresh_canonical_jobs(conn)

        assert conn.scalar(
            select(
                func.count(),
            )
            .select_from(canonical_vacancies),
        ) == 2

        assert resolve_target(
            conn,
            "https://example.com/careers/apply",
        ) is None

        assert (
            url_key("https://example.com/jobs/123?utm_source=x")
            == url_key("https://example.com/jobs/123?utm_source=y")
        )


def test_conflicting_ats_urls_do_not_merge(db):
    other = "https://job-boards.greenhouse.io/acme/jobs/456"

    with db.engine.begin() as conn:
        add(conn, DIRECT, other)
        add(conn, other, other)
        refresh_canonical_jobs(conn)
        assert conn.scalar(
            select(
                func.count(),
            )
            .select_from(canonical_vacancies),
        ) == 2


def test_refresh_respects_caller_transaction(db):
    with db.engine.begin() as conn:
        add(conn, DIRECT, DIRECT)

    with db.engine.connect() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        refresh_canonical_jobs(conn)

        assert conn.in_transaction()
        assert conn.scalar(
            select(canonical_sync.c.dirty)
        ) == 0

        conn.rollback()

    with db.engine.begin() as conn:
        assert conn.scalar(
            select(canonical_sync.c.dirty),
        ) == 1
        assert conn.scalar(
            select(
                func.count(),
            )
            .select_from(canonical_vacancies),
        ) == 0

        refresh_canonical_jobs(conn)
        assert conn.in_transaction()

    with db.engine.connect() as conn:
        assert conn.scalar(
            select(canonical_sync.c.dirty)
        ) == 0

        assert conn.scalar(
            select(
                func.count(),
            )
            .select_from(canonical_vacancies),
        ) == 1


def test_empty_refresh_clears_removed_vacancies(db):
    with db.engine.begin() as conn:
        job_id = add(conn, DIRECT, DIRECT)
        refresh_canonical_jobs(conn)
        conn.execute(
            jobs.delete()
            .where(jobs.c.job_id == job_id)
        )
        refresh_canonical_jobs(conn)

        assert conn.scalar(
            select(canonical_sync.c.dirty),
        ) == 0
        assert conn.scalar(
            select(
                func.count(),
            )
            .select_from(canonical_vacancies),
        ) == 0

        assert conn.scalar(
            select(
                func.count(),
            )
            .select_from(job_aliases)
        ) == 0
