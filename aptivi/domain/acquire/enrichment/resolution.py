import json
import logging
from urllib.parse import urljoin

from playwright.sync_api import sync_playwright
from sqlalchemy import Connection, select

from aptivi.domain.acquire.requirements import valid_destination
from aptivi.vacancies.reconciliation import (
    JobReconciliationError,
    matching_ids,
    merge_jobs,
    read_job,
    record_source,
)
from aptivi.vacancies.schema import enrichment, jobs

log = logging.getLogger(__name__)
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"


def _load_base_urls() -> dict[str, str | None]:
    """Load site base URLs from config/sites.yaml."""
    from aptivi.config.loaders import load_base_urls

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


def _resolve_source(
    conn: Connection,
    url: str,
    destination: str,
    title: str | None = None,
) -> bool:
    job_id = conn.scalar(
        select(jobs.c.job_id).where(jobs.c.url == url),
    )

    if job_id is None:
        return False

    try:
        with conn.begin_nested():
            row = read_job(conn, job_id)

            if row["apply_status"] == "in_progress":
                return False

            record_source(conn, job_id, row)
            record = {**row, "url": destination}
            ids = matching_ids(conn, record) | {job_id}
            target = merge_jobs(conn, ids)
            record_source(conn, target, record)
            current = read_job(conn, target)

            if current["url"] == url:
                conn.execute(
                    jobs.update().where(jobs.c.job_id == target)
                    .values(url=destination, title=title or current["title"]),
                )

    except JobReconciliationError:
        log.warning("URL resolution deferred: %s", url)
        return False

    return True


def resolve_all_urls(
    conn: Connection,
    hold_attempts: set[str] | None = None,
) -> dict:
    """Resolve relative URLs without deleting application or score history."""
    from sqlalchemy import func

    from aptivi.vacancies.reconciliation import reconcile_batch

    conn.exec_driver_sql("BEGIN IMMEDIATE")
    relative = (
        ~jobs.c.url.like("https://%") & ~jobs.c.url.like("http://%")
    )
    rows = conn.execute(
        select(jobs.c.url, jobs.c.site).where(relative),
    ).all()
    already_absolute = conn.scalar(
        select(func.count()).select_from(jobs).where(~relative),
    )
    resolved = failed = app_resolved = 0

    for url, site in rows:
        new_url = resolve_url(url, site)

        if new_url and _resolve_source(conn, url, new_url):
            resolved += 1

        else:
            failed += 1

    rows = conn.execute(
        select(jobs.c.job_id, jobs.c.site, enrichment.c.application_url)
        .join(enrichment, jobs.c.job_id == enrichment.c.job_id)
        .where(
            enrichment.c.application_url.is_not(None),
            enrichment.c.application_url != "",
            ~enrichment.c.application_url.like("http%"),
        ),
    ).all()

    for job_id, site, app_url in rows:
        new_app = resolve_url(app_url, site)

        if valid_destination(new_app):
            existing_id = conn.scalar(
                select(jobs.c.job_id).where(jobs.c.job_id == job_id),
            )

            if existing_id is None:
                continue

            row = read_job(conn, job_id)
            _, existing = reconcile_batch(
                conn,
                [{**row, "application_url": new_app}],
            )
            app_resolved += existing

            if hold_attempts is not None:
                hold_attempts.add(row["url"])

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
    conn.exec_driver_sql("BEGIN IMMEDIATE")

    for old_url, old_title in wttj_jobs:
        slug = old_url.split("_DFNS_")[0]
        match = slug_map.get(slug) or slug_map.get(old_url)

        if match and _resolve_source(
            conn, old_url, match["url"], match["name"] or old_title,
        ):
            updated += 1

    conn.commit()

    return updated
