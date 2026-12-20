import json
import logging
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import quote_plus

import yaml
from sqlalchemy import Connection

from aptivi.automation.ai.llm.parsing import (
    extract_scraping_json as extract_json,
)
from aptivi.runtime.config import loaders as config_loaders
from aptivi.runtime.config.paths import CONFIG_DIR
from aptivi.vacancies.discovery.locations import remote_allowed
from aptivi.vacancies.discovery.smartextract.cleaning import clean_page_html
from aptivi.vacancies.discovery.smartextract.extraction import (
    execute_api_response,
    execute_css_selectors,
    execute_json_ld,
)
from aptivi.vacancies.discovery.smartextract.intelligence import (
    collect_page_intelligence,
    judge_api_responses,
)
from aptivi.vacancies.discovery.smartextract.strategy import (
    STRATEGY_PROMPT,
    ask_llm,
    format_strategy_briefing,
)
from aptivi.vacancies.storage._database import pipeline_connection
from aptivi.vacancies.storage.repository import get_stats, store_jobs

log = logging.getLogger(__name__)


if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    except Exception:
        pass


def _load_location_filter(search_cfg: dict | None = None):
    """Load location accept/reject lists from search config."""

    if search_cfg is None:
        search_cfg = config_loaders.load_search_config()
    accept = search_cfg.get("location_accept", [])
    reject = search_cfg.get("location_reject_non_remote", [])

    return accept, reject


def _location_ok(
    location: str | None,
    accept: list[str],
    reject: list[str],
) -> bool:
    """Check if a job location passes the user's location filter."""

    if not location:
        return True
    loc = location.lower()

    if any(
        r in loc
        for r in (
            "remote",
            "anywhere",
            "work from home",
            "wfh",
            "distributed",
        )
    ):
        return True

    for r in reject:
        if r.lower() in loc:
            return False

    for a in accept:
        if a.lower() in loc:
            return True

    return False


def load_sites() -> list[dict]:
    """Load scraping target sites from config/sites.yaml."""
    path = CONFIG_DIR / "sites.yaml"

    if not path.exists():
        log.warning("sites.yaml not found at %s", path)

        return []
    data = yaml.safe_load(
        path.read_text(encoding="utf-8"),
    )

    return data.get("sites", [])


def _store_jobs_filtered(
    conn: Connection,
    jobs: list[dict],
    site: str,
    strategy: str,
    accept_locs: list[str],
    reject_locs: list[str],
) -> tuple[int, int]:
    """Store jobs with location filtering. Returns (new, existing)."""
    accepted = []
    filtered = 0
    search_cfg = config_loaders.load_search_config()
    exclude_titles = search_cfg.get("exclude_titles", [])

    for job in jobs:
        url = job.get("url")

        if config_loaders.title_excluded(
            job.get("title"),
            exclude_titles,
        ):
             continue

        if not url:
            continue

        if not remote_allowed(
            job.get("location"),
            search_cfg,
        ) or not _location_ok(
            job.get("location"),
            accept_locs,
            reject_locs,
        ):
            filtered += 1
            continue
        accepted.append(job)

    if filtered:
        log.info("Filtered %d jobs (wrong location)", filtered)

    return store_jobs(conn, accepted, site, strategy, search_cfg)


def _run_one_site(name: str, url: str) -> dict:
    from aptivi.runtime.infrastructure.rate_limit import RateLimited

    try:
        return _extract_site(name, url)

    except RateLimited as exc:
        return {
            "name": name,
            "status": "RATE_LIMITED",
            "error": str(exc),
        }

    except Exception as exc:
        log.warning(
            "%s: extraction failed (%s)",
            name,
            type(exc).__name__,
        )

        return {
            "name": name,
            "status": "ERROR",
            "error": type(exc).__name__,
        }


def _extract_site(name: str, url: str) -> dict:
    """Run full smart extraction pipeline on one site URL."""
    log.info("=" * 60)
    log.info("%s: %s", name, url)

    # Step 1: Collect intelligence
    log.info("[1] Collecting page intelligence...")
    t0 = time.time()
    intel = collect_page_intelligence(url)
    collect_time = time.time() - t0

    log.info(
        "Done in %.1fs | JSON-LD: %d | API: %d | testids: %d | cards: %d",
        collect_time,
        len(intel["json_ld"]),
        len(intel["api_responses"]),
        len(intel["data_testids"]),
        len(intel["card_candidates"]),
    )

    # Headful retry if page content is tiny
    full_html = intel.get("full_html", "")
    cleaned_check = clean_page_html(full_html) if full_html else ""
    _captcha_signals = [
        "captcha",
        "are you a human",
        "verify you",
        "unusual requests",
        "access denied",
        "please verify",
        "bot detection",
    ]

    _is_captcha = (
        any(s in full_html.lower() for s in _captcha_signals)
        if full_html
        else False
    )

    if (
        len(cleaned_check) < 5000
        and full_html
        and not _is_captcha
        and not intel.get("rate_limited")
    ):
        log.info(
            "Cleaned HTML only %s chars -- retrying headful...",
            f"{len(cleaned_check):,}",
        )
        intel = collect_page_intelligence(url, headless=False)
        collect_time = time.time() - t0
        log.info(
            "Headful done in %.1fs | JSON-LD: %d | API: %d",
            collect_time,
            len(intel["json_ld"]),
            len(intel["api_responses"]),
        )

    elif _is_captcha:
        log.warning(
            "CAPTCHA/rate-limit detected -- skipping headful retry",
        )

    # Step 1.5: Judge filters API responses
    if intel["api_responses"]:
        log.info("[1.5] Judge filtering API responses...")
        intel["api_responses"] = judge_api_responses(intel["api_responses"])
        log.info(
            "Kept %d relevant responses",
            len(intel["api_responses"]),
        )

    # Step 2: Strategy selection
    briefing = format_strategy_briefing(intel)
    log.info(
        "[2] Phase 1: Strategy selection (%s chars briefing)",
        f"{len(briefing):,}",
    )

    prompt = STRATEGY_PROMPT.format(briefing=briefing)

    try:
        raw, elapsed, meta = ask_llm(prompt)

    except Exception as e:
        log.error("LLM_ERROR: %s", e)

        return {
            "name": name,
            "status": "LLM_ERROR",
            "error": str(e),
        }

    log.info("LLM: %d chars, %.1fs", meta["response_chars"], elapsed)

    try:
        plan = extract_json(raw)

    except Exception as e:
        log.error("PARSE_ERROR: %s | raw: %s", e, raw[:500])

        return {
            "name": name,
            "status": "PARSE_ERROR",
            "error": str(e),
            "raw": raw,
        }

    strategy = plan.get("strategy", "?")
    reasoning = plan.get("reasoning", "?")
    log.info("Strategy: %s | Reasoning: %s", strategy, reasoning)

    # Step 3: Execute
    log.info("[3] Executing %s...", strategy)

    try:
        if strategy == "json_ld":
            log.info(
                "Extraction plan: %s",
                json.dumps(
                    plan.get("extraction", {}),
                )[:300],
            )
            jobs = execute_json_ld(intel, plan)

        elif strategy == "api_response":
            log.info(
                "Extraction plan: %s",
                json.dumps(
                    plan.get("extraction", {}),
                )[:300],
            )
            jobs = execute_api_response(intel, plan)

        elif strategy == "css_selectors":
            log.info(
                "-> Phase 2: Generating selectors from card examples...",
            )
            selectors, jobs = execute_css_selectors(intel)
            plan["extraction"] = selectors

        else:
            log.warning("Unknown strategy: %s", strategy)
            jobs = []

    except Exception as e:
        log.error("EXECUTION_ERROR: %s", e)

        return {
            "name": name,
            "status": "EXEC_ERROR",
            "error": str(e),
            "plan": plan,
        }

    # Step 4: Report
    titles = sum(1 for j in jobs if j.get("title"))
    total = len(jobs)
    status = (
        "PASS"
        if total > 0 and titles / max(total, 1) >= 0.8
        else "FAIL"
        if total == 0
        else "PARTIAL"
    )

    if intel.get("rate_limited") and status == "PASS":
        status = "PARTIAL"

    urls = sum(1 for j in jobs if j.get("url"))
    salaries = sum(1 for j in jobs if j.get("salary"))
    descs = sum(1 for j in jobs if j.get("description"))
    log.info(
        "RESULT: %s -- %d jobs, %d titles, %d urls, %d salaries, %d descriptions",
        status,
        total,
        titles,
        urls,
        salaries,
        descs,
    )

    for j in jobs[:3]:
        log.info(
            "  - %s | loc: %s | salary: %s",
            str(
                j.get("title") or "?",
            )[:55],
            str(
                j.get("location") or "?",
            )[:25],
            str(
                j.get("salary") or "-",
            )[:20],
        )

    return {
        "name": name,
        "status": status,
        "strategy": strategy,
        "total": total,
        "titles": titles,
        "plan": plan,
        "jobs": jobs,
        "sample": jobs[:5],
    }


def build_scrape_targets(
    sites: list[dict] | None = None,
    search_cfg: dict | None = None,
) -> list[dict]:
    """Build the full list of (name, url) targets from sites + search config queries.

    - "search" sites get expanded: 1 URL per query from search config
    - "static" sites get scraped once as-is

    Placeholders in URLs:
      {query_encoded} -> URL-encoded search query
      {location_encoded} -> URL-encoded location
      {query} -> raw search query (for simple substitution)
    """

    if sites is None:
        sites = load_sites()

    if search_cfg is None:
        search_cfg = config_loaders.load_search_config()

    queries_cfg = search_cfg.get("queries", [])
    queries = [q["query"] for q in queries_cfg]
    locs = search_cfg.get("locations", [])
    default_location = locs[0]["location"] if locs else ""

    targets: list[dict] = []

    for site in sites:
        site_url = site.get("url", "")
        site_name = site.get("name", "Unknown")
        site_type = site.get("type", "static")

        if site_type == "search" and queries:
            for query in queries:
                expanded_url = site_url
                expanded_url = expanded_url.replace(
                    "{query_encoded}",
                    quote_plus(query),
                )

                expanded_url = expanded_url.replace(
                    "{query}",
                    quote_plus(query),
                )

                expanded_url = expanded_url.replace(
                    "{location_encoded}",
                    quote_plus(default_location),
                )

                targets.append({
                    "name": site_name,
                    "url": expanded_url,
                    "query": query,
                })

        else:
            expanded_url = site_url
            expanded_url = expanded_url.replace(
                "{location_encoded}",
                quote_plus(default_location),
            )

            targets.append({
                "name": site_name,
                "url": expanded_url,
                "query": None,
            })

    return targets


def _run_all(
    targets: list[dict],
    accept_locs: list[str],
    reject_locs: list[str],
    workers: int = 1,
) -> dict:
    """Run smart extract on all targets.

    Sequential by default. When workers > 1, scrapes multiple sites in parallel
    using ThreadPoolExecutor. DB storage is still serialized after each result.
    """
    with pipeline_connection() as conn:
        with conn.begin():
            pre_stats = get_stats(conn)
        log.info(
            "Database: %d jobs already stored, %d pending detail scrape",
            pre_stats["total"],
            pre_stats["pending_detail"],
        )

        results: list[dict] = []
        total_new = 0
        total_existing = 0

        def _process_result(r: dict, target: dict) -> None:
            nonlocal total_new, total_existing
            jobs = r.get("jobs", [])

            if jobs:
                with conn.begin():
                    new, existing = _store_jobs_filtered(
                        conn,
                        jobs,
                        target["name"],
                        r.get("strategy", "?"),
                        accept_locs,
                        reject_locs,
                    )
                total_new += new
                total_existing += existing
                log.info(
                    "DB: +%d new, %d already existed",
                    new,
                    existing,
                )

        if workers > 1 and len(targets) > 1:
            # Parallel mode
            with ThreadPoolExecutor(
                max_workers=min(
                    workers,
                    len(targets),
                ),
            ) as pool:
                future_to_target = {
                    pool.submit(
                        _run_one_site,
                        target["name"],
                        target["url"],
                    ): target
                    for target in targets
                }

                for future in as_completed(future_to_target):
                    target = future_to_target[future]
                    r = future.result()
                    results.append(r)
                    _process_result(r, target)

        else:
            # Sequential mode (default)
            for i, target in enumerate(targets):
                label = target["name"]

                if target.get("query"):
                    label = f"{target['name']} [{target['query']}]"
                log.info(
                    "[%d/%d] %s",
                    i + 1,
                    len(targets),
                    label,
                )

                r = _run_one_site(target["name"], target["url"])
                results.append(r)
                _process_result(r, target)

        # Summary
        for r in results:
            strategy = r.get("strategy", "?")

            if r["status"] in ("PASS", "PARTIAL", "FAIL"):
                detail = (
                    f"{r['total']} jobs, {r['titles']} titles, "
                    f"strategy={strategy}"
                )

            else:
                detail = r.get("error", "")[:60]
            log.info(
                "%-10s | %-25s | %s",
                r["status"],
                r["name"],
                detail,
            )

        passed = sum(1 for r in results if r["status"] == "PASS")
        log.info(
            "%d/%d PASS",
            passed,
            len(results),
        )

        return {
            "total_new": total_new,
            "total_existing": total_existing,
            "passed": passed,
            "total": len(results),
            "attempted": len(results),
            "errors": len(results) - passed,
            "failed": sum(
                r["status"] not in ("PASS", "PARTIAL")
                for r in results
            ),
        }


def run_smart_extract(
    sites: list[dict] | None = None,
    workers: int = 1,
) -> dict:
    """Main entry point for AI-powered smart extraction.

    Loads sites from config/sites.yaml and search queries from the user's
    search config, then runs the extraction pipeline on all targets.

    Args:
        sites: Override the site list. If None, loads from YAML.
        workers: Number of parallel threads for site scraping. Default 1 (sequential).

    Returns:
        Dict with stats: total_new, total_existing, passed, total.
    """
    search_cfg = config_loaders.load_search_config()
    accept_locs, reject_locs = _load_location_filter(search_cfg)

    targets = build_scrape_targets(sites=sites, search_cfg=search_cfg)

    if not targets:
        log.warning(
            "No scrape targets configured. Create config/sites.yaml and searches.yaml.",
        )

        return {
            "total_new": 0,
            "total_existing": 0,
            "passed": 0,
            "total": 0,
        }

    search_sites = sum(
        1
        for s in (sites or load_sites())
        if s.get("type") == "search"
    )

    static_sites = sum(
        1
        for s in (sites or load_sites())
        if s.get("type") != "search"
    )

    log.info(
        "Sites: %d searchable, %d static | Total targets: %d (workers=%d)",
        search_sites,
        static_sites,
        len(targets),
        workers,
    )

    return _run_all(
        targets,
        accept_locs,
        reject_locs,
        workers=workers,
    )
