import logging
from collections.abc import Sequence
from pathlib import Path
from urllib.parse import quote

import httpx
import polars as pl
from jobspy import scrape_jobs

from .types import SourceConfig

logger = logging.getLogger(__name__)


def _retrieve_ats_slug_postings(
    config: SourceConfig,
    slug: str,
) -> list[dict]:
    url = config.base_url.format(
        slug=quote(slug, safe=""),
    )
    response = httpx.get(
        url,
        params=config.params,
        timeout=30,
    )
    response.raise_for_status()

    payload = response.json()

    return (
        payload[config.payload_key]
        if config.payload_key else payload
    )

def retrive_ats_board_postings(
    config: SourceConfig,
    slugs: Sequence[str],
) -> pl.DataFrame:
    postings = []

    for slug in slugs:
        try:
            records = _retrieve_ats_slug_postings(config, slug)
        except httpx.HTTPError as exc:
            logger.warning("Acquisition failed for %s: %s", slug, exc)
            continue

        postings.extend(
            {**record, "employer": slug}
            for record in records
        )

    return (
        pl.DataFrame(
            postings,
            schema={
                **config.schemas,
                "employer": pl.String,
            },
            strict=False,   # compensation format may come in float or int
        )
    )


def _is_jobspy_429(record: logging.LogRecord) -> bool:
    return "status code 429" not in record.getMessage()


def retrieve_jobspy_postings(
    *,
    sites: list[str],
    search_terms: list[str],
    location: str,
    results_per_site: int = 50,
    max_post_age_hours: int | None = None,
    distance: int | None = 50,
    country: str | None = "usa",
    fetch_description: bool = True,
    easy_apply: bool | None = None,
    proxies: str | list[str] | None = None,
    ca_cert: str | Path | None = None,
) -> pl.DataFrame:

    active_sites = sites.copy()
    frames = []

    loggers = [
        logging.getLogger(f"jobspy.{site}")
        for site in sites
    ]

    for log in loggers:
        log.addFilter(_is_jobspy_429)

    try:
        for title in search_terms:
            if not active_sites:
                break

            df = scrape_jobs(
                site_name=active_sites,
                search_term=title,
                location=location,
                distance=distance,
                results_wanted=results_per_site,
                hours_old=max_post_age_hours,
                country_indeed=country,
                fetch_description=fetch_description,
                easy_apply=easy_apply,
                proxies=proxies,
                ca_cert=ca_cert,
                description_format="plain",
            )

            errors = df.attrs.get("errors", {})
            warnings = df.attrs.get("warnings", {})

            for site in active_sites.copy():
                messages = (
                    errors.get(site, ""),
                    *warnings.get(site, []),
                )

                if any("status code 429" in msg for msg in messages):
                    logger.error(
                        "JobSpy - %s rate limit reached (HTTP 429). "
                        "Skipping remaining searches for this site.",
                        site,
                    )
                    active_sites.remove(site)

            frames.append(
                pl.from_pandas(
                    df,
                    schema_overrides={"date_posted": pl.String},
                )
            )

    finally:
        for log in loggers:
            log.removeFilter(_is_jobspy_429)

    if not frames:
        return pl.DataFrame()

    return (
        pl.concat(frames, how="vertical_relaxed")
        .unique(
            subset="job_url",
            keep="first",
            maintain_order=True,
        )
    )