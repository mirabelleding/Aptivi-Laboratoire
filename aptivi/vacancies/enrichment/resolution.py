import json
import logging
from urllib.parse import urljoin

from playwright.sync_api import sync_playwright
from sqlalchemy import Connection, select
from sqlalchemy.exc import IntegrityError

from aptivi.vacancies.storage.schema import enrichment, jobs

log = logging.getLogger(__name__)
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"


def _load_base_urls() -> dict[str, str | None]:
    """Load site base URLs from config/sites.yaml."""
    from aptivi.runtime.config.loaders import load_base_urls

    return load_base_urls()


def resolve_url(raw_url: str, site: str) -> str | None:
    """Resolve a stored URL to an absolute URL."""

    if not raw_url:
        return None

    if raw_url.startswith(("http://", "https://")):
        return raw_url

    if site == "WelcomeToTheJungle":
        return None

    if site == "Randstad Canada" and "/" not in raw_url:
        return f"https://www.randstad.ca/jobs/search/{raw_url}"

    if site == "4DayWeek" and raw_url in ("/", "/jobs"):
        return None

    base = _load_base_urls().get(site)

    if not base:
        return None

    if ";jsessionid=" in raw_url:
        raw_url = raw_url.split(";jsessionid=")[0]

    return urljoin(base, raw_url)


def resolve_all_urls(conn: Connection) -> dict:
    """Resolve all relative URLs in the database. Returns stats."""
    rows = conn.execute(
        select(jobs.c.url, jobs.c.site)
    ).all()
    resolved = 0
    failed = 0
    already_absolute = 0

    for row in rows:
        url, site = row[0], row[1]

        if url.startswith(("http://", "https://")):
            already_absolute += 1
            continue

        new_url = resolve_url(url, site)

        if new_url and new_url != url:
            try:
                conn.execute(
                    jobs.update()
                    .where(jobs.c.url == url)
                    .values(url=new_url),
                )
                resolved += 1

            except IntegrityError:
                conn.execute(
                    jobs.delete()
                    .where(jobs.c.url == url)
                )
                resolved += 1

        else:
            failed += 1

    # Also resolve relative application_urls
    app_resolved = 0
    rows = conn.execute(
        select(
            jobs.c.job_id,
            jobs.c.site,
            enrichment.c.application_url,
        )
        .join(
            enrichment,
            jobs.c.job_id == enrichment.c.job_id,
        )
        .where(
            enrichment.c.application_url.is_not(None),
            enrichment.c.application_url != "",
            ~enrichment.c.application_url.like("http%"),
        ),
    ).fetchall()

    for row in rows:
        job_id, site, app_url = row
        new_app = resolve_url(app_url, site)

        if new_app and new_app != app_url:
            conn.execute(
                enrichment
                .update()
                .where(enrichment.c.job_id == job_id)
                .values(application_url=new_app),
            )
            app_resolved += 1

    conn.commit()

    return {
        "resolved": resolved,
        "failed": failed,
        "already_absolute": already_absolute,
        "app_resolved": app_resolved,
    }


def resolve_wttj_urls(conn: Connection) -> int:
    """Re-fetch WTTJ Algolia API to get proper detail URLs and fix slug-as-title.
    Returns count of URLs updated."""
    wttj_jobs = conn.execute(
        select(jobs.c.url, jobs.c.title)
        .where(jobs.c.site == "WelcomeToTheJungle"),
    ).fetchall()

    conn.commit()

    if not wttj_jobs:
        return 0

    algolia_data: dict = {}

    def capture_algolia(response):
        if (
            "algolia.net" in response.url
            and "/queries" in response.url
        ):
            try:
                algolia_data["response"] = json.loads(
                    response.text(),
                )

            except Exception:
                pass

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(user_agent=UA)
        page.on("response", capture_algolia)

        page.goto(
            "https://www.welcometothejungle.com/en/jobs?query=developer&refinementList%5Bremote%5D%5B%5D=fulltime",
            timeout=60000,
        )
        page.wait_for_load_state("networkidle")
        browser.close()

    if not algolia_data.get("response"):
        log.warning("WTTJ: No Algolia response captured")

        return 0

    results = algolia_data["response"].get("results", [])
    slug_map: dict = {}

    for rs in results:
        for hit in rs.get("hits", []):
            slug = hit.get("slug", "")

            org = hit.get("organization", {})
            org_slug = (
                org.get("slug", "")
                if isinstance(org, dict)
                else ""
            )
            name = hit.get("name", "")

            if slug and org_slug:
                detail_url = f"https://www.welcometothejungle.com/en/companies/{org_slug}/jobs/{slug}"
                slug_map[slug] = {
                    "url": detail_url,
                    "name": name,
                }

    updated = 0

    for row in wttj_jobs:
        old_url, old_title = row[0], row[1]
        slug = (
            old_url.split("_DFNS_")[0]
            if "_DFNS_" in old_url
            else old_url
        )
        match = slug_map.get(slug) or slug_map.get(old_url)

        if match:
            try:
                conn.execute(
                    jobs
                    .update()
                    .where(jobs.c.url == old_url)
                    .values(
                        url=match["url"],
                        title=match["name"] or old_title,
                    ),
                )
                updated += 1

            except IntegrityError:
                conn.execute(
                    jobs.delete()
                    .where(jobs.c.url == old_url),
                )
                updated += 1

        else:
            for s, data in slug_map.items():
                if s in old_url or old_url in s:
                    try:
                        conn.execute(
                            jobs
                            .update()
                            .where(jobs.c.url == old_url)
                            .values(
                                url=data["url"],
                                title=data["name"] or old_title,
                            ),
                        )
                        updated += 1

                    except IntegrityError:
                        conn.execute(
                            jobs.delete()
                            .where(jobs.c.url == old_url),
                        )
                        updated += 1
                    break

    conn.commit()

    return updated
