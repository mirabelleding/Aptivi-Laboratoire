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
    region = meta.get("region", "global")
    host = "api.eu.lever.co" if region == "eu" else "api.lever.co"
    payload = []
    # Unfiltered, paginated public postings; repeated pages indicate an incomplete snapshot.
    page_size = 100
    seen_ids = set()

    for offset in range(0, 100000, page_size):
        page = fetch_json(
            f"https://{host}/v0/postings/{slug}",
            {
                "mode": "json",
                "skip": offset,
                "limit": page_size,
            },
        )

        if not isinstance(page, list):
            raise ValueError("invalid Lever snapshot")
        ids = [
            item.get("id") or item.get("hostedUrl")
            for item in page
        ]

        if len(ids) != len(set(ids)) or seen_ids.intersection(ids):
            raise ValueError("repeated Lever page")
        seen_ids.update(ids)
        payload.extend(page)

        if len(page) < page_size:
            break

    else:
        raise ValueError("Lever pagination limit exceeded")
    jobs = []

    for posting in payload:
        cats = posting.get("categories") or {}
        locations = [
            cats.get("location"),
            *(cats.get("allLocations") or []),
            posting.get("workplaceType"),
        ]

        location = " | ".join(
            dict.fromkeys(loc for loc in locations if loc),
        )
        parts = [
            plain_text(
                posting.get("description"),
            ),
        ]

        for section in posting.get("lists") or []:
            parts += [
                plain_text(
                    section.get("text"),
                ),
                plain_text(
                    section.get("content"),
                ),
            ]
        parts.append(
            plain_text(
                posting.get("additional"),
            ),
        )

        job = normalized_job(
            posting.get("text"),
            location,
            "\n".join(p for p in parts if p),
            posting.get("hostedUrl"),
            posting.get("applyUrl"),
            posted_at=timestamp(
                posting.get("createdAt"),
            ),
        )

        if not job:
            raise ValueError(
                "invalid posting in complete board snapshot",
            )
        jobs.append(job)

    return jobs


def run_lever_discovery(
    employers: dict | None = None,
    workers: int = 1,
    stop_event: Event | None = None,
    metrics: DiscoveryRun | None = None,
) -> dict:
    return run_ats_crawl(
        "lever",
        fetch_board,
        employers,
        workers,
        stop_event=stop_event,
        metrics=metrics,
    )
