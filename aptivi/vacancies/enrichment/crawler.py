import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from urllib.parse import urljoin

from playwright.sync_api import sync_playwright
from sqlalchemy import Connection, select
from sqlalchemy.dialects.sqlite import insert

from aptivi.runtime.infrastructure.rate_limit import RateLimited, browser_budget
from aptivi.vacancies.enrichment.extraction import (
    collect_detail_intelligence,
    extract_apply_url_deterministic,
    extract_description_deterministic,
    extract_from_json_ld,
    extract_with_llm,
)
from aptivi.vacancies.enrichment.resolution import (
    resolve_all_urls,
    resolve_wttj_urls,
)
from aptivi.vacancies.exclusions import (
    prepare_work_queue,
    remember_employer,
    structured_employer,
)
from aptivi.vacancies.storage._database import pipeline_connection
from aptivi.vacancies.storage.schema import enrichment
from aptivi.vacancies.storage.schema import jobs as jobs_table
from aptivi.vacancies.urls import normalize_linkedin_url

log = logging.getLogger(__name__)
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"


SKIP_DETAIL_SITES = {"glassdoor", "google", "Workopolis"}


_PROXY_CONFIG: dict | None = None


def set_proxy(proxy_str: str | None):
    """Set proxy config from an external caller."""
    global _PROXY_CONFIG

    if proxy_str:
        from aptivi.runtime.infrastructure.network import parse_proxy
        _PROXY_CONFIG = parse_proxy(proxy_str)


SITE_DELAYS = {
    "RemoteOK": 3.0,
    "WelcomeToTheJungle": 2.0,
    "Job Bank Canada": 1.5,
    "CareerJet Canada": 3.0,
    "Hacker News Jobs": 1.0,
    "BuiltIn Remote": 2.0,
}


RETRYABLE_STATUSES = {408, 429, 500, 502, 503, 504}


PERMANENT_FAILURES = {404, 410, 451}


def scrape_detail_page(page, url: str) -> dict:
    """Full cascade for one detail page."""
    result: dict = {
        "full_description": None,
        "application_url": None,
        "status": "error",
        "tier_used": None,
        "error": None,
    }
    t0 = time.time()

    try:
        budget = browser_budget(url)
        with budget.slot():
            resp = page.goto(url, timeout=45000)

            if resp and resp.status == 429:
                budget.defer()
                raise RateLimited("HTTP 429")

            if resp and resp.status in PERMANENT_FAILURES:
                result["error"] = f"HTTP {resp.status}"
                result["elapsed"] = time.time() - t0

                return result
            page.wait_for_load_state(
                "domcontentloaded",
                timeout=15000,
            )

            try:
                page.wait_for_load_state(
                    "networkidle",
                    timeout=10000,
                )

            except Exception:
                pass

    except RateLimited as exc:
        result.update(
            status="deferred",
            error=str(exc),
            elapsed=time.time() - t0,
        )

        return result

    except Exception as e:
        err_str = str(e)

        if "timeout" in err_str.lower():
            result["error"] = "timeout"

        else:
            result["error"] = err_str[:200]
        result["elapsed"] = time.time() - t0

        return result

    intel = collect_detail_intelligence(page)
    result["employer"] = structured_employer(
        intel.get("json_ld", [])
    )

    # Tier 1: JSON-LD
    json_ld_result = extract_from_json_ld(intel)

    if (
        json_ld_result
        and json_ld_result.get("full_description")
    ):
        result.update(json_ld_result)
        result["tier_used"] = 1

        if not result.get("application_url"):
            apply = extract_apply_url_deterministic(page)

            if apply:
                result["application_url"] = apply
        result["status"] = (
            "ok"
            if result.get("application_url")
            else "partial"
        )
        result["elapsed"] = time.time() - t0

        return result

    # Tier 2: Deterministic CSS
    desc = extract_description_deterministic(page)
    apply = extract_apply_url_deterministic(page)

    if desc:
        result["full_description"] = desc
        result["application_url"] = apply

        result["tier_used"] = 2
        result["status"] = "ok" if apply else "partial"
        result["elapsed"] = time.time() - t0

        return result

    tier2_apply = apply

    # Tier 3: LLM
    llm_result = extract_with_llm(page, url)
    result["full_description"] = llm_result.get("full_description")

    result["application_url"] = (
        llm_result.get("application_url")
        or tier2_apply
    )
    result["tier_used"] = 3

    if result.get("full_description"):
        result["status"] = (
            "ok"
            if result.get("application_url")
            else "partial"
        )

    elif result.get("application_url"):
        result["status"] = "partial"

    else:
        result["status"] = "error"
        result["error"] = "no data extracted"

    result["elapsed"] = time.time() - t0

    return result


def scrape_site_batch(
    conn: Connection | None,
    site: str,
    jobs: list[tuple],
    delay: float = 2.0,
    max_jobs: int | None = None,
) -> dict:
    """Process all jobs for one site using shared browser context.

    If conn is None, creates its own DB connection.
    """
    stats: dict = {
        "processed": 0,
        "ok": 0,
        "partial": 0,
        "error": 0,
        "deferred": 0,
        "attempted_urls": [],
        "tiers": {
            1: 0,
            2: 0,
            3: 0,
        },
    }

    if max_jobs:
        jobs = jobs[:max_jobs]

    if not jobs:
        return stats

    if conn is None:
        with pipeline_connection() as worker_conn:
            return scrape_site_batch(
                worker_conn,
                site,
                jobs,
                delay=delay,
            )

    now = datetime.now(timezone.utc).isoformat()

    with sync_playwright() as p:
        launch_opts: dict = {"headless": True}

        if _PROXY_CONFIG:
            launch_opts["proxy"] = _PROXY_CONFIG["playwright"]

        browser = p.chromium.launch(**launch_opts)
        context = browser.new_context(user_agent=UA)
        page = context.new_page()

        for i, (url, title) in enumerate(jobs):
            log.info(
                "[%d/%d] %s",
                i + 1,
                len(jobs),
                title[:50] if title else url[:50],
            )

            result = scrape_detail_page(page, url)

            if result.get("application_url"):
                result["application_url"] = normalize_linkedin_url(
                    urljoin(
                        page.url,
                        result["application_url"],
                    )
                )

            stats["processed"] += 1
            stats["attempted_urls"].append(url)

            tier = result.get("tier_used")
            status = result["status"]
            elapsed = result.get("elapsed", 0)

            if tier:
                stats["tiers"][tier] = (
                    stats["tiers"].get(tier, 0)
                    + 1
                )

            tier_str = f"T{tier}" if tier else "--"
            desc_len = len(
                result.get("full_description") or "",
            )
            apply_str = (
                "yes"
                if result.get("application_url")
                else "no"
            )

            err_str = (
                f" | err={result.get('error')}"
                if result.get("error")
                else ""
            )

            log.info(
                "  %s | %s | desc=%s chars | apply=%s | %.1fs%s",
                status,
                tier_str,
                f"{desc_len:,}",
                apply_str,
                elapsed,
                err_str,
            )

            if status in ("ok", "partial"):
                stats[status] += 1
                values = dict(
                    full_description=result.get("full_description"),
                    application_url=result.get("application_url"),
                    detail_scraped_at=now,
                    detail_error=None,
                )

            elif status == "deferred":
                stats["deferred"] += 1
                values = dict(
                    detail_error=result.get("error", "rate limited"),
                )

            else:
                stats["error"] += 1
                values = dict(
                    detail_error=result.get("error", "unknown"),
                    detail_scraped_at=now,
                )
            with conn.begin():
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                remember_employer(
                    conn,
                    url,
                    result.get("employer"),
                    authoritative=True,
                )

                job_id = conn.scalar(
                    select(jobs_table.c.job_id)
                    .where(jobs_table.c.url == url),
                )

                if job_id is not None:
                    conn.execute(
                        insert(enrichment)
                        .values(job_id=job_id, **values)
                        .on_conflict_do_update(
                            index_elements=[enrichment.c.job_id],
                            set_=values,
                        ),
                    )

            if i < len(jobs) - 1 and status != "deferred":
                time.sleep(delay)

        browser.close()

    return stats


def pending_detail_jobs(
    conn: Connection,
    attempted: set[str] | None = None,
) -> list:
    queue = prepare_work_queue(conn)
    c = queue.c

    rows = conn.execute(
        select(c.url, c.title, c.site)
        .where(
            c.detail_scraped_at.is_(None),
            c.site.not_in(SKIP_DETAIL_SITES),
        )
        .order_by(c.site),
    ).all()

    return [
        row for row in rows
        if attempted is None
        or row.url not in attempted
    ]


def _run_detail_scraper(
    conn: Connection,
    sites: list[str] | None = None,
    max_per_site: int | None = None,
    workers: int = 1,
    attempted: set[str] | None = None,
) -> dict:
    """Groups pending jobs by site and processes each batch.

    Sequential by default. When workers > 1, processes multiple site batches
    in parallel using ThreadPoolExecutor (each thread gets its own browser
    and DB connection).

    Returns aggregate stats dict.
    """
    with conn.begin():
        rows = pending_detail_jobs(conn, attempted)

    if not rows:
        log.info("No pending jobs to scrape.")

        return {
            "processed": 0,
            "ok": 0,
            "partial": 0,
            "error": 0,
            "deferred": 0,
        }

    site_jobs: dict[str, list[tuple]] = {}

    for row in rows:
        url, title, site = row[0], row[1], row[2]

        if sites and site not in sites:
            continue
        site_jobs.setdefault(site, []).append((url, title))

    log.info(
        "Pending: %d jobs across %d sites (workers=%d)",
        len(rows),
        len(site_jobs),
        workers,
    )

    for site, jobs in site_jobs.items():
        log.info(
            "  %s: %d jobs",
            site,
            len(jobs),
        )

    known_order = [
        "RemoteOK",
        "Job Bank Canada",
        "BuiltIn Remote",
        "WelcomeToTheJungle",
        "CareerJet Canada",
        "Hacker News Jobs",
    ]

    order = [
        s for s
        in known_order
        if s in site_jobs
    ]

    order += [
        s
        for s
        in sorted(
            site_jobs.keys(),
        )
        if s not in order
    ]

    total_stats: dict = {
        "processed": 0,
        "ok": 0,
        "partial": 0,
        "error": 0,
        "deferred": 0,
        "attempted_urls": [],
        "tiers": {
            1: 0,
            2: 0,
            3: 0,
        },
    }

    def _merge_stats(stats: dict) -> None:
        for k in (
            "processed",
            "ok",
            "partial",
            "error",
            "deferred",
        ):
            total_stats[k] += stats[k]

        total_stats["attempted_urls"].extend(stats["attempted_urls"])

        if attempted is not None:
            attempted.update(
                stats["attempted_urls"]
            )

        for t, count in stats["tiers"].items():
            total_stats["tiers"][t] = (
                total_stats["tiers"].get(t, 0)
                + count
            )

    if workers > 1 and len(order) > 1:
        # Parallel mode: each site batch runs in its own thread with its own
        # DB connection (conn=None tells scrape_site_batch to create one)
        def _scrape_site(site: str) -> dict:
            jobs = site_jobs[site]
            delay = SITE_DELAYS.get(site, 2.0)
            log.info(
                "%s -- %d jobs (delay=%.1fs)",
                site,
                len(jobs),
                delay,
            )

            stats = scrape_site_batch(
                None,
                site,
                jobs,
                delay=delay,
                max_jobs=max_per_site,
            )

            log.info(
                "%s summary: %d ok, %d partial, %d error | T1=%d T2=%d T3=%d",
                site,
                stats["ok"],
                stats["partial"],
                stats["error"],
                stats["tiers"].get(1, 0),
                stats["tiers"].get(2, 0),
                stats["tiers"].get(3, 0),
            )

            return stats

        with ThreadPoolExecutor(
            max_workers=min(
                workers,
                len(order),
            ),
        ) as pool:
            futures = {
                pool.submit(_scrape_site, site): site
                for site in order
            }

            for future in as_completed(futures):
                _merge_stats(
                    future.result(),
                )

    else:
        # Sequential mode (default)
        for site in order:
            jobs = site_jobs[site]
            delay = SITE_DELAYS.get(site, 2.0)
            log.info(
                "%s -- %d jobs (delay=%.1fs)",
                site,
                len(jobs),
                delay,
            )

            stats = scrape_site_batch(
                conn,
                site,
                jobs,
                delay=delay,
                max_jobs=max_per_site,
            )
            _merge_stats(stats)

            log.info(
                "Site summary: %d ok, %d partial, %d error | T1=%d T2=%d T3=%d",
                stats["ok"],
                stats["partial"],
                stats["error"],
                stats["tiers"].get(1, 0),
                stats["tiers"].get(2, 0),
                stats["tiers"].get(3, 0),
            )

    log.info(
        "TOTAL: %d processed | %d ok | %d partial | %d error",
        total_stats["processed"],
        total_stats["ok"],
        total_stats["partial"],
        total_stats["error"],
    )

    log.info(
        "Tier distribution: T1=%d T2=%d T3=%d",
        total_stats["tiers"].get(
            1,
            0,
        ),
        total_stats["tiers"].get(2, 0),
        total_stats["tiers"].get(3, 0),
    )

    llm_calls = total_stats["tiers"].get(3, 0)
    total = total_stats["processed"]

    if total > 0:
        savings = ((total - llm_calls) / total) * 100
        log.info(
            "LLM calls: %d/%d (%.0f%% saved)",
            llm_calls,
            total,
            savings,
        )

    return total_stats


def stream_detail(
    upstream_done,
    my_done,
    proxy_str: str | None = None,
    poll_interval: float = 5.0,
) -> None:
    """Streaming detail scraper: polls DB for un-scraped jobs, scrapes sites sequentially.

    Args:
        upstream_done: Event set when discover+extract done. None = run once.
        my_done: Event to set when this stage completes.
        proxy_str: Proxy in host:port:user:pass format.
        poll_interval: Seconds to sleep when no pending jobs found.
    """

    if proxy_str:
        set_proxy(proxy_str)

    with pipeline_connection() as conn:
        url_stats = resolve_all_urls(conn)
        log.info(
            "URL resolution: %d resolved, %d absolute",
            url_stats['resolved'],
            url_stats['already_absolute'],
        )

        total_ok = 0
        total_err = 0
        t0 = time.time()

        try:
            attempted = set()

            while True:
                with conn.begin():
                    rows = pending_detail_jobs(conn, attempted)[:200]

                if rows:
                    site_jobs: dict[str, list[tuple]] = {}

                    for row in rows:
                        url, title, site = row[0], row[1], row[2]
                        site_jobs.setdefault(site, []).append((url, title))

                    for site, jobs in site_jobs.items():
                        delay = SITE_DELAYS.get(site, 2.0)
                        log.info(
                            "%s: %d jobs (delay=%.1fs)",
                            site,
                            len(jobs),
                            delay,
                        )

                        try:
                            stats = scrape_site_batch(
                                conn,
                                site,
                                jobs,
                                delay=delay,
                            )
                            attempted.update(stats["attempted_urls"])
                            total_ok += stats["ok"] + stats["partial"]
                            total_err += stats["error"]

                            log.info(
                                "%s: %d ok, %d partial, %d error",
                                site,
                                stats['ok'],
                                stats['partial'],
                                stats['error'],
                            )

                        except Exception as e:
                            log.error("%s: CRASHED: %s", site, e)

                upstream_finished = (
                    upstream_done is None
                    or upstream_done.is_set()
                )

                if upstream_finished and not rows:
                    break

                if not rows:
                    time.sleep(poll_interval)

        finally:
            elapsed = time.time() - t0

            if total_ok or total_err:
                log.info(
                    "DONE: %d ok, %d errors in %.1fs",
                    total_ok,
                    total_err,
                    elapsed,
                )
            my_done.set()


def run_enrichment(
    limit: int = 100,
    workers: int = 1,
    attempted: set[str] | None = None,
) -> dict:
    """Main entry point for detail page enrichment.

    Fetches pending jobs from the database (those without full_description),
    resolves relative URLs, then runs the three-tier extraction cascade on
    each detail page.

    Args:
        limit: Maximum number of jobs per site to process.
        workers: Number of parallel threads for site batch processing. Default 1 (sequential).

    Returns:
        Dict with stats: processed, ok, partial, error, tiers.
    """
    with pipeline_connection() as conn:
        # URL resolution first
        url_stats = resolve_all_urls(conn)
        log.info(
            "URL resolution: %d resolved, %d absolute, %d failed",
            url_stats["resolved"],
            url_stats["already_absolute"],
            url_stats["failed"],
        )

        # WTTJ special handling
        sample = conn.scalar(
            select(jobs_table.c.url)
            .where(
                jobs_table.c.site == "WelcomeToTheJungle"
            )
            .limit(1),
        )
        conn.commit()

        if sample and not sample.startswith("http"):
            updated = resolve_wttj_urls(conn)
            log.info("WTTJ: %d URLs updated", updated)

        # Run the detail scraper
        stats = _run_detail_scraper(
            conn,
            max_per_site=limit,
            workers=workers,
            attempted=attempted,
        )

        if stats.get("deferred"):
            log.warning(
                "Enrichment: %d deferred jobs remain pending for a later run",
                stats["deferred"],
            )

        return stats
