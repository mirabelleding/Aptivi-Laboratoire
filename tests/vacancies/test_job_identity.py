import pytest
from sqlalchemy import func, select

from aptivi.domain.apply.claims import register_identity_claim_predicate
from aptivi.vacancies.database import pipeline_connection
from aptivi.vacancies.identity import canonical_job_identity
from aptivi.vacancies.schema import applications, job_state


def test_greenhouse_job_and_apply_aliases():
    key = canonical_job_identity(
        "https://boards.greenhouse.io/acme/jobs/123?utm_source=a",
    )

    assert (
        key
        == canonical_job_identity(
            "https://job-boards.greenhouse.io/acme/jobs/123",
        )
    )

    assert (
        key
        == canonical_job_identity(
            "https://example.com/posting",
            "https://boards.greenhouse.io/acme/jobs/123",
        )
    )

    assert (
        key
        != canonical_job_identity(
            "https://boards.greenhouse.io/other/jobs/123",
        )
    )

    assert (
        canonical_job_identity("https://example.com/careers")
        is None
    )


@pytest.mark.parametrize(
    "application",
    [
        {"apply_status": "in_progress"},
        {"apply_status": "applied"},
        {"apply_status": "needs_review"},
        {"apply_status": "human_required"},
        {"apply_status": "manual"},
        {"applied_at": "2026-01-01T00:00:00+00:00"},
        {
            "apply_status": "excluded",
            "apply_error": "already_applied",
        },
    ],
)
def test_guard_blocks_cross_source(seed_job, application):
    url = "https://boards.greenhouse.io/acme/jobs/123"
    alias = "https://example.com/job"
    seed_job(url, application=application)
    seed_job(alias, application_url=url)

    with pipeline_connection() as conn, conn.begin():
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        register_identity_claim_predicate(conn)
        candidate = func.unique_application_candidate(
            job_state.c.url,
            job_state.c.application_url,
        )

        eligible = conn.scalars(
            select(job_state.c.url)
            .where(candidate),
        ).all()

        assert eligible == [url]

        conn.execute(
            applications.update()
            .values(
                applied_at=None,
                apply_status=None,
                apply_error=None,
            ),
        )
        register_identity_claim_predicate(conn)
        eligible = conn.scalars(
            select(job_state.c.url)
            .where(candidate),
        ).all()

        assert set(eligible) == {url, alias}
