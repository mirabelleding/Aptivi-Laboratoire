import pytest
from sqlalchemy.exc import CompileError

from aptivi.enrichment.persistence import persist_detail
from aptivi.vacancies.database import pipeline_connection


def test_enrichment_commit_preserves_application_state(seed_job, read_job):
    url = "https://example.invalid/jobs/123"
    seed_job(
        url,
        employer="Original",
        application={"apply_status": "failed", "apply_attempts": 2},
    )

    with pipeline_connection() as conn:
        persist_detail(
            conn, url,
            {"employer": "Verified"},
            {
                "full_description": "New description",
                "detail_error": None,
            },
        )

    result = read_job(url)
    assert result["employer"] == "Verified"
    assert result["full_description"] == "New description"
    assert result["apply_status"] == "failed"
    assert result["apply_attempts"] == 2
    assert result["suitability_score"] == 8


def test_enrichment_rolls_back_employer_on_failed_write(
    seed_job, read_job,
):
    url = "https://example.invalid/jobs/123"
    seed_job(url, employer="Original")

    with pipeline_connection() as conn:
        with pytest.raises(CompileError):
            persist_detail(
                conn, url,
                {"employer": "Verified"},
                {"invalid_column": "invalid"},
            )

    result = read_job(url)
    assert result["employer"] == "Original"
    assert result["full_description"] == "Synthetic job"
