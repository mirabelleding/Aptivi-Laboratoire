import json
import logging
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from html.parser import HTMLParser

import yaml
from sqlalchemy import Connection, case, func, select
from sqlalchemy.dialects.sqlite import insert

from aptivi.runtime.config import loaders as config_loaders
from aptivi.runtime.config.paths import CONFIG_DIR
from aptivi.runtime.infrastructure.rate_limit import RateLimited, budget_for
from aptivi.vacancies.discovery import workday_cache
from aptivi.vacancies.discovery.locations import remote_allowed
from aptivi.vacancies.exclusions import (
    EmployerExclusions,
    employer_name,
    remember_employer,
)
from aptivi.vacancies.storage._database import pipeline_connection
from aptivi.vacancies.storage.schema import enrichment
from aptivi.vacancies.storage.schema import jobs as jobs_table

log = logging.getLogger(__name__)


# -- Employer registry from YAML --------------------------------------------

def load_employers() -> dict:
    """Load Workday employer registry from config/employers.yaml."""
    path = CONFIG_DIR / "employers.yaml"

    if not path.exists():
        log.warning("employers.yaml not found at %s", path)

        return {}
    data = yaml.safe_load(
        path.read_text(encoding="utf-8"),
    )

    return data.get("employers", {})


# -- Location filtering from search config -----------------------------------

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

    if not location or not location.strip():
        return False

    loc = location.lower()

    # if any(r in loc for r in ("remote", "anywhere", "work from home", "wfh", "distributed")):
    #     return True

    for r in reject:
        if r.lower() in loc:
            return False

    for a in accept:
        if a.lower() in loc:
            return True

    return False


# -- HTML stripper -----------------------------------------------------------

class _HTMLStripper(HTMLParser):
    """Strip HTML tags, keep text content."""

    def __init__(self):
        super().__init__()
        self._parts: list[str] = []
        self._skip = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip = True

        elif tag in (
            "br",
            "p",
            "div",
            "li",
            "tr",
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
        ):
            self._parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = False

        elif tag in ("p", "div", "li", "tr"):
            self._parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self._parts.append(data)

    def get_text(self) -> str:
        text = "".join(self._parts)
        text = re.sub(r"[^\S\n]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text)

        return text.strip()


def strip_html(html: str) -> str:
    """Convert HTML to plain text."""

    if not html:
        return ""
    stripper = _HTMLStripper()
    stripper.feed(html)

    return stripper.get_text()


# -- Proxy -------------------------------------------------------------------

_opener = None


def setup_proxy(proxy_str: str | None) -> None:
    """Configure a global urllib opener with proxy support."""
    global _opener

    if not proxy_str:
        _opener = urllib.request.build_opener()

        return

    parts = proxy_str.split(":")

    if len(parts) == 4:
        host, port, user, passwd = parts
        proxy_url = f"http://{user}:{passwd}@{host}:{port}"

    elif len(parts) == 2:
        proxy_url = f"http://{parts[0]}:{parts[1]}"

    else:
        log.warning(
            "Proxy format not recognized: %s (expected host:port:user:pass or host:port)",
            proxy_str,
        )
        _opener = urllib.request.build_opener()

        return

    proxy_handler = urllib.request.ProxyHandler({
        "http": proxy_url,
        "https": proxy_url,
    })
    _opener = urllib.request.build_opener(proxy_handler)
    log.info("Proxy configured: %s:%s", parts[0], parts[1])


def _urlopen(req, timeout=30):
    """Pace Workday across all employer tenants, respecting server cooldowns."""
    opener = _opener.open if _opener else urllib.request.urlopen

    return budget_for("workday").call(
        lambda: opener(req, timeout=timeout),
    )


# -- Workday API -------------------------------------------------------------

def workday_search(
    employer: dict,
    search_text: str,
    limit: int = 20,
    offset: int = 0,
) -> dict:
    """Search jobs via Workday CXS API. Returns JSON with total + jobPostings."""
    url = f"{employer['base_url']}/wday/cxs/{employer['tenant']}/{employer['site_id']}/jobs"
    payload = json.dumps({
        "appliedFacets": {},
        "limit": limit,
        "offset": offset,
        "searchText": search_text,
    }).encode()

    req = urllib.request.Request(url, data=payload, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json")
    req.add_header(
        "User-Agent",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    )

    with _urlopen(req, timeout=30) as resp:
        return json.loads(
            resp.read(),
        )


def workday_detail(employer: dict, external_path: str) -> dict:
    """Fetch full job detail via Workday CXS API."""
    url = f"{employer['base_url']}/wday/cxs/{employer['tenant']}/{employer['site_id']}{external_path}"

    req = urllib.request.Request(url)
    req.add_header("Accept", "application/json")
    req.add_header(
        "User-Agent",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    )

    with _urlopen(req, timeout=30) as resp:
        return json.loads(
            resp.read(),
        )


# -- Search + paginate -------------------------------------------------------

def search_employer(
    employer_key: str,
    employer: dict,
    search_text: str,
    location_filter: bool = True,
    max_results: int = 0,
    accept_locs: list[str] | None = None,
    reject_locs: list[str] | None = None,
    outcome: dict | None = None,
) -> list[dict]:
    """Search an employer, paginate through all results, optionally filter by location."""
    log.info("%s: searching \"%s\"...", employer["name"], search_text)

    all_jobs: list[dict] = []
    offset = 0
    page_size = 20
    max_pages = 25  # Cap at 500 results
    total = None

    if outcome is None:
        outcome = {}
    outcome.update(pages=0, error=None)
    exclude_titles = config_loaders.load_search_config().get(
        "exclude_titles",
        [],
    )

    while True:
        try:
            data = workday_search(
                employer,
                search_text,
                limit=page_size,
                offset=offset,
            )

        except Exception as e:
            log.error(
                "%s: API error at offset %d: %s",
                employer["name"],
                offset,
                e,
            )
            outcome["error"] = str(e)
            break

        outcome["pages"] += 1

        if total is None:
            total = data.get("total", 0)
            log.info("%s: %d total results", employer["name"], total)

        postings = data.get("jobPostings", [])

        if not postings:
            break

        for j in postings:
            if config_loaders.title_excluded(
                j.get("title"),
                exclude_titles,
            ):
                continue

            loc = j.get("locationsText", "")

            if (
                location_filter
                and accept_locs is not None
                and reject_locs is not None
            ):
                if not _location_ok(loc, accept_locs, reject_locs):
                    continue

            all_jobs.append({
                "title": j.get("title", ""),
                "location": loc,
                "posted": j.get("postedOn", ""),
                "external_path": j.get("externalPath", ""),
                "employer_key": employer_key,
                "employer_name": employer["name"],
            })

        offset += page_size
        page_num = offset // page_size

        if offset >= total:
            break

        if page_num >= max_pages:
            log.info(
                "%s: capped at %d pages (%d results scanned)",
                employer["name"],
                max_pages,
                offset,
            )
            break

        if max_results and len(all_jobs) >= max_results:
            all_jobs = all_jobs[:max_results]
            break

    if outcome.get("error"):
        log.warning(
            "%s: %s search (%d successful pages, %d jobs retained)",
            employer["name"],
            "partial" if outcome["pages"] else "failed",
            outcome["pages"],
            len(all_jobs),
        )

    else:
        log.info(
            "%s: %d jobs found%s",
            employer["name"],
            len(all_jobs),
            " (filtered)" if location_filter else "",
        )

    return all_jobs


# -- Fetch details -----------------------------------------------------------

def _fetch_one_detail(
    employer: dict,
    job: dict,
    conn: Connection | None = None,
    cache_hours=24,
) -> dict:
    """Fetch detail for a single job."""

    try:
        detail = None

        if conn is not None:
            with conn.begin():
                detail = workday_cache.load(
                    conn,
                    employer,
                    job,
                    cache_hours,
                )

        if detail is None:
            detail = workday_detail(employer, job["external_path"])

            if (
                not isinstance(
                    detail.get("jobPostingInfo"),
                    dict,
                )
                or not detail["jobPostingInfo"].get("jobDescription")
            ):
                raise ValueError("missing Workday job detail")

            if conn is not None and cache_hours:
                with conn.begin():
                    workday_cache.save(conn, employer, job, detail)
        info = detail["jobPostingInfo"]

        raw_desc = info.get("jobDescription", "")
        job["full_description"] = strip_html(raw_desc)
        job["apply_url"] = info.get("externalUrl", "")
        job["job_req_id"] = info.get("jobReqId", "")
        job["time_type"] = info.get("timeType", "")
        job["remote_type"] = info.get("remoteType", "")

    except Exception as e:
        job["full_description"] = ""
        job["apply_url"] = ""
        job["detail_error"] = str(e)

    return job


def fetch_details(
    employer: dict,
    jobs: list[dict],
    conn: Connection | None = None,
    cache_hours=24,
) -> list[dict]:
    """Fetch full description + apply URL for each job sequentially."""
    log.info(
        "%s: fetching details for %d jobs...",
        employer["name"],
        len(jobs),
    )

    completed = 0
    errors = 0
    t0 = time.time()

    for job in jobs:
        _fetch_one_detail(employer, job, conn, cache_hours)
        completed += 1

        if "detail_error" in job:
            errors += 1

        if completed % 20 == 0 or completed == len(jobs):
            elapsed = time.time() - t0
            rate = completed / elapsed if elapsed > 0 else 0
            log.info(
                "%s: %d/%d (%d errors) [%.1f jobs/sec]",
                employer["name"],
                completed,
                len(jobs),
                errors,
                rate,
            )

    elapsed = time.time() - t0
    log.info(
        "%s: done in %.1fs (%.1f jobs/sec)",
        employer["name"],
        elapsed,
        len(jobs) / elapsed if elapsed > 0 else 0,
    )

    return jobs


# -- DB storage --------------------------------------------------------------

def store_results(
    conn: Connection,
    jobs: list[dict],
    employers: dict,
    search_cfg: dict | None = None,
) -> tuple[int, int]:
    """Store corporate jobs in DB. Returns (new, existing)."""
    now = datetime.now(timezone.utc).isoformat()
    new = 0
    existing = 0

    exclusions = EmployerExclusions(search_cfg)

    for job in jobs:
        url = job.get("apply_url", "")

        if not url:
            emp = employers.get(
                job.get("employer_key", ""),
                {},
            )

            if emp and job.get("external_path"):
                url = f"{emp['base_url']}/{emp['site_id']}{job['external_path']}"

        if not url:
            continue

        description = job.get("full_description", "")
        short_desc = description[:500] if description else None
        full_description = (
            description
            if len(description) > 200
            else None
        )
        detail_scraped_at = now if full_description else None
        detail_error = job.get("detail_error")

        employer = employer_name(
            job.get("employer_name"),
        )
        site = employer or "Corporate"
        remember_employer(conn, url, employer, authoritative=True)

        if exclusions.matches(
            employer or job.get("employer_key"),
        ):
            continue
        strategy = "workday_api"

        c = jobs_table.c
        job_id = conn.scalar(
            insert(jobs_table)
            .values(
                url=url,
                title=job.get("title"),
                description=short_desc,
                location=job.get("location"),
                site=site,
                strategy=strategy,
                discovered_at=now,
                employer=employer,
            )
            .on_conflict_do_nothing(index_elements=[c.url])
            .returning(c.job_id),
        )

        if job_id is not None:
            conn.execute(
                enrichment.insert()
                .values(
                    job_id=job_id,
                    full_description=full_description,
                    application_url=url,
                    detail_scraped_at=detail_scraped_at,
                    detail_error=detail_error,
                ),
            )
            new += 1
            continue
        existing += 1

        if full_description:
            job_id = conn.scalar(
                select(c.job_id)
                .where(c.url == url),
            )
            conn.execute(
                jobs_table.update()
                .where(c.job_id == job_id)
                .values(
                    description=func.coalesce(
                        c.description,
                        short_desc,
                    ),
                ),
            )
            e = enrichment.c
            stmt = (
                insert(enrichment)
                .values(
                    job_id=job_id,
                    full_description=full_description,
                    application_url=url,
                    detail_scraped_at=now,
                )
            )

            conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=[e.job_id],
                    set_=dict(
                        full_description=func.coalesce(
                            e.full_description,
                            full_description,
                        ),
                        application_url=func.coalesce(
                            e.application_url,
                            url,
                        ),
                        detail_scraped_at=case(
                            (e.full_description.is_(None), now),
                            else_=e.detail_scraped_at,
                        ),
                        detail_error=case(
                            (e.full_description.is_(None), None),
                            else_=e.detail_error,
                        ),
                    ),
                ),
            )

    return new, existing


def _process_one(
    employer_key: str,
    employers: dict,
    search_text: str,
    location_filter: bool,
    accept_locs: list[str],
    reject_locs: list[str],
    search_cfg: dict | None = None,
) -> dict:
    """Search one employer, fetch details, store results."""
    emp = employers[employer_key]
    outcome = {}

    try:
        jobs = search_employer(
            employer_key,
            emp,
            search_text,
            location_filter=location_filter,
            accept_locs=accept_locs,
            reject_locs=reject_locs,
            outcome=outcome,
        )

    except Exception as e:
        log.error(
            "%s: ERROR searching '%s': %s",
            emp["name"],
            search_text,
            e,
        )

        return {
            "employer": emp["name"],
            "query": search_text,
            "found": 0,
            "new": 0,
            "existing": 0,
            "error": str(e),
            "failed": True,
        }

    if not jobs:
        return {
            "employer": emp["name"],
            "query": search_text,
            "found": 0,
            "new": 0,
            "existing": 0,
            **({
                "error": outcome["error"],
                "failed": not outcome.get("pages"),
            }
               if outcome.get("error") else {}),
        }

    search_cfg = (
        config_loaders.load_search_config()
        if search_cfg is None
        else search_cfg
    )
    with pipeline_connection() as conn:
        detail_error = None

        try:
            jobs = fetch_details(
                emp,
                jobs,
                conn,
                search_cfg.get("discovery", {}).get(
                    "workday_detail_cache_hours",
                    24,
                ),
            )

        except Exception as e:
            log.error(
                "%s: ERROR fetching details for '%s': %s",
                emp["name"],
                search_text,
                e,
            )
            detail_error = str(e)

        detail_failures = sum(
            bool(job.get("detail_error"))
            for job in jobs
        )

        jobs = [
            job for job in jobs
            if remote_allowed(
                " | ".join(
                    str(
                        job.get(key) or "",
                    )
                    for key in ("location", "remote_type")
                ),
                search_cfg,
            )
        ]
        with conn.begin():
            new, existing = store_results(
                conn,
                jobs,
                employers,
                search_cfg,
            )
    log.info(
        "%s: %d new, %d already in DB",
        emp["name"],
        new,
        existing,
    )

    return {
        "employer": emp["name"],
        "query": search_text,
        "found": len(jobs),
        "new": new,
        "existing": existing,
        **({
            "error": (
                outcome.get("error")
                or detail_error
                or f"{detail_failures} detail failures"
            ),
            "failed": False,
        } if outcome.get("error") or detail_error or detail_failures else {}),
    }


# -- Main orchestrator -------------------------------------------------------

def scrape_employers(
    search_text: str,
    employers: dict,
    employer_keys: list[str] | None = None,
    location_filter: bool = True,
    max_results: int = 0,
    accept_locs: list[str] | None = None,
    reject_locs: list[str] | None = None,
    workers: int = 1,
    search_cfg: dict | None = None,
) -> dict:
    """Run full scrape: search -> filter -> detail -> store.

    Sequential by default. When workers > 1, processes employers in parallel
    using ThreadPoolExecutor.
    """

    if employer_keys is None:
        employer_keys = list(employers.keys())

    if accept_locs is None:
        accept_locs = []

    if reject_locs is None:
        reject_locs = []

    total_new = 0
    total_existing = 0
    total_found = 0
    errors = 0
    failed = 0
    t0 = time.time()

    exclusions = EmployerExclusions(search_cfg)
    valid_keys = [k for k in employer_keys if k in employers
                  and not exclusions.matches(
                      (
                          employers[k].get("name")
                          or k
                      ),
                  )]

    if workers > 1 and len(valid_keys) > 1:
        # Parallel mode
        completed = 0
        with ThreadPoolExecutor(
            max_workers=min(
                workers,
                len(valid_keys),
            ),
        ) as pool:
            futures = {
                pool.submit(
                    _process_one,
                    key,
                    employers,
                    search_text,
                    location_filter,
                    accept_locs,
                    reject_locs,
                    search_cfg,
                ): key
                for key in valid_keys
            }

            for future in as_completed(futures):
                result = future.result()
                completed += 1
                total_new += result["new"]
                total_existing += result["existing"]
                total_found += result["found"]

                if "error" in result:
                    errors += 1
                    failed += int(
                        result.get("failed", True),
                    )

                if completed % 10 == 0 or completed == len(valid_keys):
                    elapsed = time.time() - t0
                    log.info(
                        '[%s] Progress: %d/%d employers (%d new, %d dupes, %d errors) '
                        '[%.0fs]',
                        search_text,
                        completed,
                        len(valid_keys),
                        total_new,
                        total_existing,
                        errors,
                        elapsed,
                    )

    else:
        # Sequential mode (default)
        completed = 0

        for key in valid_keys:
            result = _process_one(
                key,
                employers,
                search_text,
                location_filter,
                accept_locs,
                reject_locs,
                search_cfg,
            )
            completed += 1
            total_new += result["new"]
            total_existing += result["existing"]
            total_found += result["found"]

            if "error" in result:
                errors += 1
                failed += int(
                    result.get("failed", True),
                )

            if completed % 10 == 0 or completed == len(valid_keys):
                elapsed = time.time() - t0
                log.info(
                    "[%s] Progress: %d/%d employers (%d new, %d dupes, %d errors) [%.0fs]",
                    search_text,
                    completed,
                    len(valid_keys),
                    total_new,
                    total_existing,
                    errors,
                    elapsed,
                )

    elapsed = time.time() - t0
    log.info(
        "[%s] Done: %d found, %d new, %d dupes in %.0fs",
        search_text,
        total_found,
        total_new,
        total_existing,
        elapsed,
    )

    return {
        "found": total_found,
        "new": total_new,
        "existing": total_existing,
        "errors": errors,
        "failed": failed,
        "attempted": len(valid_keys),
    }


# -- Public entry point ------------------------------------------------------

def run_workday_discovery(
    employers: dict | None = None,
    workers: int = 1,
) -> dict:
    """Main entry point for Workday-based corporate job discovery.

    Loads employer registry from config/employers.yaml (or uses the provided
    dict), then loads search queries from the user's search config to run
    a full crawl across all employers.

    Args:
        employers: Override the employer registry. If None, loads from YAML.
        workers: Number of parallel threads for employer scraping. Default 1 (sequential).

    Returns:
        Dict with stats: found, new, existing, queries.
    """

    if employers is None:
        employers = load_employers()

    if not employers:
        log.warning(
            "No employers configured. Create config/employers.yaml.",
        )

        return {
            "found": 0,
            "new": 0,
            "existing": 0,
            "queries": 0,
        }

    search_cfg = config_loaders.load_search_config()
    queries_cfg = search_cfg.get("queries", [])
    accept_locs, reject_locs = _load_location_filter(search_cfg)

    # Default to tier 1-2 queries for workday scraping
    max_tier = search_cfg.get("workday_max_tier", 2)
    queries = [
        q["query"]
        for q in queries_cfg
        if q.get("tier", 99) <= max_tier
    ]

    if not queries:
        # Fallback: use all queries
        queries = [q["query"] for q in queries_cfg]

    if not queries:
        log.warning("No search queries configured in searches.yaml.")

        return {
            "found": 0,
            "new": 0,
            "existing": 0,
            "queries": 0,
        }

    proxy = search_cfg.get("proxy")

    if proxy:
        setup_proxy(proxy)

    location_filter = search_cfg.get("workday_location_filter", True)

    log.info(
        "Workday crawl: %d queries x %d employers (workers=%d)",
        len(queries),
        len(employers),
        workers,
    )

    grand_new = 0
    grand_existing = 0
    grand_found = 0
    grand_errors = 0
    grand_failed = 0
    grand_attempted = 0

    deferred_queries = 0

    for i, query in enumerate(queries, 1):
        if budget_for("workday").deferred:
            deferred_queries = len(queries) - i + 1
            log.warning(
                "Workday: deferring %d remaining query rounds",
                deferred_queries,
            )
            break
        log.info(
            "Query %d/%d: \"%s\"",
            i,
            len(queries),
            query,
        )

        result = scrape_employers(
            search_text=query,
            employers=employers,
            location_filter=location_filter,
            accept_locs=accept_locs,
            reject_locs=reject_locs,
            workers=workers,
            search_cfg=search_cfg,
        )
        grand_new += result["new"]
        grand_existing += result["existing"]
        grand_found += result["found"]
        grand_errors += result["errors"]

        grand_failed += result["failed"]
        grand_attempted += result["attempted"]

    log.info(
        'Workday crawl done: %d found, %d new, %d existing across %d queries x %d '
        'employers',
        grand_found,
        grand_new,
        grand_existing,
        len(queries),
        len(employers),
    )

    return {
        "found": grand_found,
        "new": grand_new,
        "existing": grand_existing,
        "queries": len(queries),
        "errors": grand_errors,
        "failed": grand_failed,
        "attempted": grand_attempted,
        "deferred_queries": deferred_queries,
        "status": (
            "partial"
            if (
                deferred_queries
                and grand_failed < grand_attempted
            )
            else "failed" if deferred_queries else "ok"
        ),
    }
