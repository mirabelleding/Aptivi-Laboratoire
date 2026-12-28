import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from threading import Event
from urllib.parse import urljoin

from playwright.sync_api import sync_playwright
from sqlalchemy import Connection, select

from aptivi.domain.acquire.enrichment.extraction import (
    collect_detail_intelligence,
    extract_apply_url_deterministic,
    extract_description_deterministic,
    extract_from_json_ld,
    extract_with_llm,
)
from aptivi.domain.acquire.enrichment.persistence import (
    pending_detail_jobs,
    pending_fields,
    persist_detail,
)
from aptivi.domain.acquire.enrichment.resolution import (
    resolve_all_urls,
    resolve_wttj_urls,
)
from aptivi.domain.acquire.requirements import valid_destination
from aptivi.runtime.network import parse_proxy
from aptivi.runtime.rate_limit import RateLimited, browser_budget
from aptivi.vacancies.database import pipeline_connection
from aptivi.vacancies.employers import structured_employer
from aptivi.vacancies.identity import normalize_linkedin_url
from aptivi.vacancies.schema import jobs as jobs_table

log = logging.getLogger(__name__)
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"


SITE_DELAYS = {
    "RemoteOK": 3.0,
    "WelcomeToTheJungle": 2.0,
    "Job Bank Canada": 1.5,
    "CareerJet Canada": 3.0,
    "Hacker News Jobs": 1.0,
    "BuiltIn Remote": 2.0,
}


PERMANENT_FAILURES = {404, 410, 451}


def scrape_detail_page(
    page, url: str,
    required: frozenset[str] = frozenset({"description", "application_url"}),
) -> dict:
    """Full cascade for one detail page."""
    result: dict = {
        "description": None,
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

    remaining = set(required)
    structured = extract_from_json_ld(intel) or {}
    if "description" in remaining and structured.get("description"):
        result["description"] = structured["description"]
        remaining.discard("description")
        result["tier_used"] = 1

    if "application_url" in remaining and structured.get("application_url"):
        destination = urljoin(page.url, structured["application_url"])
        if valid_destination(destination):
            result["application_url"] = destination
            remaining.discard("application_url")
            result["tier_used"] = 1

    if "description" in remaining:
        description = extract_description_deterministic(page)
        if description:
            result["description"] = description
            remaining.discard("description")
            result["tier_used"] = 2

    if "application_url" in remaining:
        destination = extract_apply_url_deterministic(page)
        if destination and valid_destination(urljoin(page.url, destination)):
            result["application_url"] = destination
            remaining.discard("application_url")
            result["tier_used"] = 2

    if remaining:
        extracted = extract_with_llm(page, url, frozenset(remaining))
        result["tier_used"] = 3

        if "description" in remaining and extracted.get("description"):
            result["description"] = extracted["description"]
            remaining.discard("description")

        if "application_url" in remaining and extracted.get("application_url"):
            destination = extracted["application_url"]
            if valid_destination(urljoin(page.url, destination)):
                result["application_url"] = destination
                remaining.discard("application_url")

    result["status"] = (
        "ok" if not remaining
        else "partial" if remaining != set(required)
        else "error"
    )
    if remaining:
        result["error"] = "missing " + ", ".join(sorted(remaining))

    result["elapsed"] = time.time() - t0

    return result


def scrape_site_batch(
    conn: Connection | None,
    site: str,
    jobs: list[tuple],
    delay: float = 2.0,
    max_jobs: int | None = None,
    proxy: dict | None = None,
    stop_event: Event | None = None,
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

    if not jobs or (stop_event is not None and stop_event.is_set()):
        return stats

    if conn is None:
        with pipeline_connection() as worker_conn:
            return scrape_site_batch(
                worker_conn,
                site,
                jobs,
                delay=delay,
                proxy=proxy,
                stop_event=stop_event,
            )

    now = datetime.now(timezone.utc).isoformat()

    with sync_playwright() as p:
        launch_opts: dict = {"headless": True}

        if proxy is not None:
            launch_opts["proxy"] = proxy["playwright"]

        browser = p.chromium.launch(**launch_opts)
        context = browser.new_context(user_agent=UA)
        page = context.new_page()

        for i, (url, title) in enumerate(jobs):
            if stop_event is not None and stop_event.is_set():
                break

            log.info(
                "[%d/%d] %s",
                i + 1,
                len(jobs),
                title[:50] if title else url[:50],
            )

            with conn.begin():
                required = pending_fields(conn, url)

            if not required:
                continue

            result = scrape_detail_page(page, url, required)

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
                result.get("description") or "",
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
                    description=result.get("description"),
                    application_url=result.get("application_url"),
                    detail_scraped_at=now,
                    detail_error=result.get("error"),
                    detail_status=status,
                )

            elif status == "deferred":
                stats["deferred"] += 1
                values = dict(
                    detail_error=result.get("error", "rate limited"),
                    detail_status="deferred",
                    detail_scraped_at=now,
                )

            else:
                stats["error"] += 1
                values = dict(
                    detail_error=result.get("error", "unknown"),
                    detail_scraped_at=now,
                    detail_status=(
                        "unavailable"
                        if result.get("error") in {
                            f"HTTP {code}" for code in PERMANENT_FAILURES
                        }
                        else "error"
                    ),
                )
            persisted = persist_detail(conn, url, result, values)

            if not persisted:
                stats["deferred"] += 1

            if i < len(jobs) - 1 and status != "deferred":
                if stop_event is None:
                    time.sleep(delay)
                elif stop_event.wait(delay):
                    break

        browser.close()

    return stats


def _run_detail_scraper(
    conn: Connection,
    sites: list[str] | None = None,
    max_per_site: int | None = None,
    workers: int = 1,
    attempted: set[str] | None = None,
    proxy: dict | None = None,
    stop_event: Event | None = None,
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
                proxy=proxy,
                stop_event=stop_event,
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
                proxy=proxy,
                stop_event=stop_event,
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


def run_enrichment(
    limit: int = 100,
    workers: int = 1,
    attempted: set[str] | None = None,
    proxy: dict | None = None,
    stop_event: Event | None = None,
    resolve_urls: bool = True,
    hold_attempts: set[str] | None = None,
) -> dict:
    """Main entry point for detail page enrichment.

    Fetches active vacancies missing a complete description or destination,
    resolves relative URLs, then runs the three-tier extraction cascade on
    each detail page.

    Args:
        limit: Maximum number of jobs per site to process.
        workers: Number of parallel threads for site batch processing. Default 1 (sequential).

    Returns:
        Dict with stats: processed, ok, partial, error, tiers.
    """
    from aptivi.config.loaders import load_search_config

    if proxy is None:
        proxy = parse_proxy(load_search_config().get("proxy"))

    with pipeline_connection() as conn:
        if resolve_urls:
            # URL resolution first
            url_stats = resolve_all_urls(conn, hold_attempts)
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
            proxy=proxy,
            stop_event=stop_event,
        )

        if stats.get("deferred"):
            log.warning(
                "Enrichment: %d deferred jobs remain pending for a later run",
                stats["deferred"],
            )

        return stats
