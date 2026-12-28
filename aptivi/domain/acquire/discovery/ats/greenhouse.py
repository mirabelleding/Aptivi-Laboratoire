from threading import Event

from aptivi.domain.acquire.discovery.ats.crawler import (
    fetch_json,
    normalized_job,
    plain_text,
    run_ats_crawl,
)
from aptivi.domain.acquire.discovery.ats.lifecycle import timestamp
from aptivi.vacancies.observations import DiscoveryRun


def fetch_board(slug: str, meta: dict) -> list[dict]:
    payload = fetch_json(
        f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs",
        {"content": "true"},
    )
    postings = payload["jobs"]

    if (
        not isinstance(postings, list)
        or (payload.get("meta", {}).get("total") not in (
            None,
            len(postings),
        ))
    ):
        raise ValueError("incomplete Greenhouse snapshot")
    jobs = []

    for posting in postings:
        url = posting.get("absolute_url")
        job_id = posting.get("id")

        if job_id is not None and str(job_id).isdigit():
            # Keep the employer's posting URL for discovery, but use a
            # stable ATS URL for deduplication when the posting is custom-hosted.
            canonical_url = f"https://job-boards.greenhouse.io/{slug}/jobs/{job_id}"

        else:
            canonical_url = url

        job = normalized_job(
            posting.get("title"),
            (posting.get("location") or {}).get("name"),
            plain_text(
                posting.get("content"),
            ),
            url or canonical_url,
            canonical_url,
            source_updated_at=timestamp(
                posting.get("updated_at"),
            ),
        )

        if not job:
            raise ValueError(
                "invalid posting in complete board snapshot",
            )
        jobs.append(job)

    return jobs


def run_greenhouse_discovery(
    employers: dict | None = None,
    workers: int = 1,
    stop_event: Event | None = None,
    metrics: DiscoveryRun | None = None,
) -> dict:
    return run_ats_crawl(
        "greenhouse",
        fetch_board,
        employers,
        workers,
        stop_event=stop_event,
        metrics=metrics,
    )
