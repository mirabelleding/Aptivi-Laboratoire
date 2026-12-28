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
        f"https://api.ashbyhq.com/posting-api/job-board/{slug}",
    )
    jobs = []
    postings = payload["jobs"]

    if not isinstance(postings, list):
        raise ValueError("invalid Ashby snapshot")

    for posting in postings:
        locations = [
            posting.get("location"),
            posting.get("workplaceType"),
        ]

        for location in posting.get("secondaryLocations") or []:
            locations.append(
                (
                    location.get("location")
                    if isinstance(location, dict)
                    else location
                ),
            )

        if posting.get("isRemote"):
            locations.append("Remote")
        location = " | ".join(
            dict.fromkeys(loc for loc in locations if loc),
        )
        description = (
            posting.get("descriptionPlain")
            or plain_text(
                posting.get("descriptionHtml"),
            )
        )

        job = normalized_job(
            posting.get("title"),
            location,
            description,
            posting.get("jobUrl"),
            posting.get("applyUrl"),
            posted_at=timestamp(
                posting.get("publishedAt"),
            ),
            is_listed=posting.get("isListed", True),
        )

        if not job:
            raise ValueError(
                "invalid posting in complete board snapshot",
            )
        jobs.append(job)

    return jobs


def run_ashby_discovery(
    employers: dict | None = None,
    workers: int = 1,
    stop_event: Event | None = None,
    metrics: DiscoveryRun | None = None,
) -> dict:
    return run_ats_crawl(
        "ashby",
        fetch_board,
        employers,
        workers,
        stop_event=stop_event,
        metrics=metrics,
    )
