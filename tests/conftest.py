import pytest
from sqlalchemy import select

from aptivi.config import loaders as config_loaders
from aptivi.vacancies import database as _database
from aptivi.vacancies.database import pipeline_connection
from aptivi.vacancies.schema import (
    applications,
    enrichment,
    job_state,
    jobs,
    scores,
)


@pytest.fixture
def pipeline_db(tmp_path, monkeypatch):
    path = tmp_path / "pipeline.db"
    monkeypatch.setattr(_database, "PIPELINE_DB_PATH", path)
    monkeypatch.setattr(
        config_loaders,
        "load_search_config",
        dict,
    )

    monkeypatch.setattr(
        config_loaders,
        "load_blocked_sites",
        lambda: (set(), []),
    )
    monkeypatch.setenv("APTIVI_GMAIL_ENABLED", "false")

    return path


@pytest.fixture
def seed_job(pipeline_db):
    def seed(
        url: str,
        *,
        score: int | None = 8,
        application_url: str | None = None,
        employer: str | None = None,
        site: str = "Test",
        title: str = "Developer",
        application: dict | None = None,
    ) -> int:
        with pipeline_connection() as conn, conn.begin():
            job_id = conn.execute(
                jobs.insert()
                .values(
                    url=url,
                    title=title,
                    description="Synthetic job",
                    site=site,
                    employer=employer,
                )
                .returning(jobs.c.job_id),
            ).scalar_one()

            conn.execute(
                enrichment.insert()
                .values(
                    job_id=job_id,
                    description_complete=1,
                    application_url=application_url or url,
                ),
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

            if application is not None:
                conn.execute(
                    applications.insert()
                    .values(
                        job_id=job_id,
                        **application,
                    ),
                )

            return job_id

    return seed


@pytest.fixture
def read_job(pipeline_db):
    def read(url: str) -> dict:
        with pipeline_connection() as conn:
            row = conn.execute(
                select(job_state)
                .where(job_state.c.url == url),
            ).mappings().one()

            return dict(row)

    return read
