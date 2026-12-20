import logging
import re
import threading
from datetime import datetime, timezone

from jobspy import scrape_jobs
from sqlalchemy import Connection, func, select
from sqlalchemy.dialects.sqlite import insert

from aptivi.runtime.config import loaders as config_loaders
from aptivi.runtime.infrastructure.rate_limit import (
    RateLimited,
    budget_for,
    http_failure,
)
from aptivi.vacancies.discovery.jobspy_errors import capture_provider_errors
from aptivi.vacancies.discovery.locations import remote_allowed
from aptivi.vacancies.exclusions import (
    EmployerExclusions,
    employer_name,
    remember_employer,
)
from aptivi.vacancies.storage._database import pipeline_connection
from aptivi.vacancies.storage.schema import enrichment, job_state, jobs

log = logging.getLogger(__name__)
_jobspy_lock = threading.Lock()


# -- Proxy parsing -----------------------------------------------------------

from aptivi.runtime.infrastructure.network import parse_proxy

# -- Retry wrapper -----------------------------------------------------------

def _scrape_provider(kwargs):
    """Return data and an error flag; never discard partial DataFrames."""
    site = kwargs["site_name"][0]
    budget = budget_for(f"jobspy:{site}")

    def scrape():
        with capture_provider_errors() as observed:
            try:
                df = scrape_jobs(**kwargs)

            except Exception as exc:
                status, _ = http_failure(exc)
                # A real HTTP exception exposes its header to the shared retry policy.
                # An opaque exception/log does not; stop instead of guessing a delay.
                if (observed.limited or re.search(
                    r"\b429\b|too many requests|rate.limit",
                    str(exc),
                    re.I,
                )) and status != 429:
                    budget.defer()
                    raise RateLimited(f"JobSpy {site}: HTTP 429") from exc
                raise

        if observed.limited:
            budget.defer()

        return df, observed.failed

    # JobSpy uses internal worker threads and global logging configuration.
    # Keep one outer call active so its error records belong to this provider.
    with _jobspy_lock:
        return budget.call(scrape)


def _scrape_sites(kwargs):
    """Isolate providers to retain valid results when another is rate limited."""
    import pandas as pd
    frames = []
    failures = 0
    complete = 0

    for site in kwargs["site_name"]:
        options = dict(kwargs, site_name=[site])

        if site != "linkedin":
            options.pop("linkedin_fetch_description", None)

        try:
            df, failed = _scrape_provider(options)
            failures += int(failed)
            complete += int(
                not failed or len(df) > 0,
            )
            frames.append(df)

        except Exception as exc:
            failures += 1
            log.warning("JobSpy %s: %s", site, exc)

    return (
        (
            pd.concat(frames, ignore_index=True)
            if frames
            else pd.DataFrame()
        ),
        failures,
        complete,
    )


# -- Location filtering ------------------------------------------------------

def _load_location_config(
    search_cfg: dict,
) -> tuple[
    list[str],
    list[str],
]:
    """Extract accept/reject location lists from search config.

    Falls back to sensible defaults if not defined in the YAML.
    """
    accept = search_cfg.get("location_accept", [])
    reject = search_cfg.get("location_reject_non_remote", [])

    return accept, reject


def _location_ok(
    location: str | None,
    accept: list[str],
    reject: list[str],
) -> bool:
    """Check if a job location passes the user's location filter.

    Remote jobs are always accepted. Non-remote jobs must match an accept
    pattern and not match a reject pattern.
    """

    if not location:
        return True  # unknown location -- keep it, let scorer decide

    loc = location.lower()

    # # Remote jobs always OK
    # if any(r in loc for r in ("remote", "anywhere", "work from home", "wfh", "distributed")):
    #     return True

    # Reject non-remote matches
    for r in reject:
        if r.lower() in loc:
            return False

    # Accept matches
    for a in accept:
        if a.lower() in loc:
            return True

    # No match -- reject unknown
    return False


# -- DB storage (JobSpy DataFrame -> SQLite) ---------------------------------

def _jobspy_location(row) -> str | None:
    location = row.get("location")
    location = (
        None
        if str(location).casefold() in ("none", "nan", "<na>", "")
        else str(location)
    )

    if str(
        row.get("is_remote", False),
    ).casefold() in (
        "true",
        "1",
        "1.0",
    ):
        return f"{location} (Remote)" if location else "Remote"

    return location


def store_jobspy_results(
    conn: Connection,
    df,
    source_label: str,
    search_cfg: dict | None = None,
) -> tuple[int, int]:
    """Store JobSpy DataFrame results into the DB. Returns (new, existing)."""
    now = datetime.now(timezone.utc).isoformat()
    new = 0
    existing = 0
    search_cfg = (
        config_loaders.load_search_config()
        if search_cfg is None
        else search_cfg
    )
    exclude_titles = search_cfg.get("exclude_titles", [])
    exclusions = EmployerExclusions(search_cfg)

    for _, row in df.iterrows():
        url = str(
            row.get("job_url", ""),
        )

        if not url or url == "nan":
            continue

        title = (
            str(
                row.get("title", ""),
            )
            if str(
                row.get("title", ""),
            ) != "nan"
            else None
        )

        company = employer_name(
            row.get("company"),
        )
        remember_employer(conn, url, company)

        if exclusions.matches(company) or config_loaders.title_excluded(
            title,
            exclude_titles,
        ):
            continue
        location_str = _jobspy_location(row)

        if not remote_allowed(location_str, search_cfg):
            continue

        # Build salary string from min/max
        salary = None
        min_amt = row.get("min_amount")
        max_amt = row.get("max_amount")
        interval = (
            str(
                row.get("interval", ""),
            )
            if str(
                row.get("interval", ""),
            ) != "nan"
            else ""
        )

        currency = (
            str(
                row.get("currency", ""),
            )
            if str(
                row.get("currency", ""),
            ) != "nan"
            else ""
        )

        if min_amt and str(min_amt) != "nan":
            if max_amt and str(max_amt) != "nan":
                salary = f"{currency}{int(float(min_amt)):,}-{currency}{int(float(max_amt)):,}"

            else:
                salary = f"{currency}{int(float(min_amt)):,}"

            if interval:
                salary += f"/{interval}"

        description = (
            str(
                row.get("description", ""),
            )
            if str(
                row.get("description", ""),
            ) != "nan"
            else None
        )

        site_name = str(
            row.get("site", source_label),
        )
        site_label = f"{site_name}"

        strategy = "jobspy"

        # If JobSpy gave us a full description, promote it directly
        full_description = None
        detail_scraped_at = None

        if description and len(description) > 200:
            full_description = description
            detail_scraped_at = now

        # Extract apply URL if JobSpy provided it
        apply_url = (
            str(
                row.get("job_url_direct", ""),
            )
            if str(
                row.get("job_url_direct", ""),
            ) != "nan"
            else None
        )

        job_id = conn.scalar(
            insert(jobs)
            .values(
                url=url,
                title=title,
                salary=salary,
                description=description,
                location=location_str,
                site=site_label,
                strategy=strategy,
                discovered_at=now,
                employer=company,
            )
            .on_conflict_do_nothing(index_elements=[jobs.c.url])
            .returning(jobs.c.job_id),
        )

        if job_id is None:
            existing += 1
            continue
        conn.execute(
            enrichment.insert()
            .values(
                job_id=job_id,
                full_description=full_description,
                application_url=apply_url,
                detail_scraped_at=detail_scraped_at,
            ),
        )
        new += 1

    return new, existing


# -- Single search execution -------------------------------------------------

def _run_one_search(
    conn: Connection,
    search: dict,
    sites: list[str],
    results_per_site: int,
    hours_old: int,
    proxy_config: dict | None,
    defaults: dict,
    accept_locs: list[str],
    reject_locs: list[str],
    glassdoor_map: dict,
    search_cfg: dict | None = None,
) -> dict:
    """Run a single search query and store results in DB."""
    s = search
    label = f"\"{s['query']}\" in {s['location']} {'(remote)' if s.get('remote') else ''}"

    if "tier" in s:
        label += f" [tier {s['tier']}]"

    # Split sites: Glassdoor needs simplified location, others use original
    gd_location = glassdoor_map.get(
        s["location"],
        s["location"].split(",")[0],
    )
    has_glassdoor = "glassdoor" in sites
    other_sites = [si for si in sites if si != "glassdoor"]

    all_dfs = []
    failed_groups = 0
    complete_groups = 0

    # Run non-Glassdoor sites with original location
    if other_sites:
        kwargs = {
            "site_name": other_sites,
            "search_term": s["query"],
            "location": s["location"],
            "results_wanted": results_per_site,
            "hours_old": hours_old,
            "description_format": "markdown",
            "country_indeed": defaults.get("country_indeed", "usa"),
            "verbose": 0,
        }

        if s.get("remote"):
            kwargs["is_remote"] = True

        if proxy_config:
            kwargs["proxies"] = [proxy_config["jobspy"]]

        if "linkedin" in other_sites:
            kwargs["linkedin_fetch_description"] = True

        try:
            df, failures, complete = _scrape_sites(kwargs)
            failed_groups += failures
            complete_groups += complete
            all_dfs.append(df)

        except Exception as e:
            failed_groups += 1
            log.error("[%s] (non-gd): %s", label, e)

    # Run Glassdoor separately with simplified location
    if has_glassdoor:
        gd_kwargs = {
            "site_name": ["glassdoor"],
            "search_term": s["query"],
            "location": gd_location,
            "results_wanted": results_per_site,
            "hours_old": hours_old,
            "description_format": "markdown",
            "verbose": 0,
        }

        if s.get("remote"):
            gd_kwargs["is_remote"] = True

        if proxy_config:
            gd_kwargs["proxies"] = [proxy_config["jobspy"]]

        try:
            gd_df, failures, complete = _scrape_sites(gd_kwargs)
            failed_groups += failures
            complete_groups += complete
            all_dfs.append(gd_df)

        except Exception as e:
            failed_groups += 1
            log.error("[%s] (glassdoor): %s", label, e)

    if not all_dfs or not complete_groups:
        log.error("[%s]: all sites failed", label)

        return {
            "new": 0,
            "existing": 0,
            "errors": 1,
            "failed": 1,
            "filtered": 0,
            "total": 0,
            "label": label,
        }

    import warnings

    import pandas as pd
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", FutureWarning)
        df = (
            pd.concat(all_dfs, ignore_index=True)
            if len(all_dfs) > 1
            else all_dfs[0]
        )

    if len(df) == 0:
        log.info("[%s] 0 results", label)

        return {
            "new": 0,
            "existing": 0,
            "errors": int(bool(failed_groups)),
            "failed": 0,
            "filtered": 0,
            "total": 0,
            "label": label,
        }

    # Filter by location before storing
    before = len(df)
    df = df[df.apply(
        lambda row: _location_ok(
            _jobspy_location(row),
            accept_locs,
            reject_locs,
        ),
        axis=1,
    )]
    filtered = before - len(df)

    with conn.begin():
        new, existing = store_jobspy_results(
            conn,
            df,
            s["query"],
            search_cfg=search_cfg,
        )

    msg = f"[{label}] {before} results -> {new} new, {existing} dupes"

    if filtered:
        msg += f", {filtered} filtered (location)"
    log.info(msg)

    return {
        "new": new,
        "existing": existing,
        "errors": int(bool(failed_groups)),
        "failed": 0,
        "filtered": filtered,
        "total": before,
        "label": label,
    }


# -- Single query search -----------------------------------------------------

def search_jobs(
    query: str,
    location: str,
    sites: list[str] | None = None,
    remote_only: bool = False,
    results_per_site: int = 50,
    hours_old: int = 72,
    proxy: str | None = None,
    country_indeed: str = "usa",
) -> dict:
    """Run a single job search via JobSpy and store results in DB."""

    if sites is None:
        sites = ["indeed", "linkedin", "zip_recruiter"]

    proxy_config = parse_proxy(proxy) if proxy else None

    log.info(
        "Search: \"%s\" in %s | sites=%s | remote=%s",
        query,
        location,
        sites,
        remote_only,
    )

    kwargs = {
        "site_name": sites,
        "search_term": query,
        "location": location,
        "results_wanted": results_per_site,
        "hours_old": hours_old,
        "description_format": "markdown",
        "country_indeed": country_indeed,
        "verbose": 2,
    }

    if remote_only:
        kwargs["is_remote"] = True

    if proxy_config:
        kwargs["proxies"] = [proxy_config["jobspy"]]

    if "linkedin" in sites:
        kwargs["linkedin_fetch_description"] = True

    try:
        df, failures, complete = _scrape_sites(kwargs)

        if not complete:
            return {
                "error": "all JobSpy sites failed or deferred",
                "total": 0,
                "new": 0,
                "existing": 0,
            }

    except Exception as e:
        log.error("JobSpy search failed: %s", e)

        return {
            "error": str(e),
            "total": 0,
            "new": 0,
            "existing": 0,
        }

    total = len(df)
    log.info("JobSpy returned %d results", total)

    if total == 0:
        return {
            "total": 0,
            "new": 0,
            "existing": 0,
            "errors": failures,
        }

    if "site" in df.columns:
        site_counts = df["site"].value_counts()

        for site, count in site_counts.items():
            log.info("  %s: %d", site, count)

    with pipeline_connection() as conn, conn.begin():
        new, existing = store_jobspy_results(conn, df, query)
        db_total = conn.scalar(
            select(
                func.count(),
            )
            .select_from(jobs),
        )

        pending = conn.scalar(
            select(
                func.count(),
            )
            .select_from(job_state)
            .where(
                job_state.c.detail_scraped_at.is_(None),
            ),
        )
    log.info("Stored: %d new, %d already in DB", new, existing)
    log.info(
        "DB total: %d jobs, %d pending detail scrape",
        db_total,
        pending,
    )

    return {
        "total": total,
        "new": new,
        "existing": existing,
        "errors": failures,
    }


# -- Full crawl (all queries x all locations) --------------------------------

def _full_crawl(
    search_cfg: dict,
    tiers: list[int] | None = None,
    locations: list[str] | None = None,
    sites: list[str] | None = None,
    results_per_site: int = 100,
    hours_old: int = 72,
    proxy: str | None = None,
) -> dict:
    """Run all search queries from search config across all locations."""

    if sites is None:
        sites = ["indeed", "linkedin", "zip_recruiter"]

    # Build search combinations from config
    queries = search_cfg.get("queries", [])
    locs = search_cfg.get("locations", [])
    defaults = search_cfg.get("defaults", {})
    glassdoor_map = search_cfg.get("glassdoor_location_map", {})
    accept_locs, reject_locs = _load_location_config(search_cfg)

    if tiers:
        queries = [q for q in queries if q.get("tier") in tiers]

    if locations:
        locs = [loc for loc in locs if loc.get("label") in locations]

    searches = []

    for q in queries:
        for loc in locs:
            if (
                loc.get("remote", False)
                and not search_cfg.get("include_remote", True)
            ):
                continue
            searches.append({
                "query": q["query"],
                "location": loc["location"],
                "remote": loc.get("remote", False),
                "tier": q.get("tier", 0),
            })

    proxy_config = parse_proxy(proxy) if proxy else None

    log.info(
        "Full crawl: %d search combinations",
        len(searches),
    )

    log.info(
        "Sites: %s | Results/site: %d | Hours old: %d",
        ", ".join(sites),
        results_per_site,
        hours_old,
    )

    total_new = 0
    total_existing = 0
    total_errors = 0
    total_failed = 0
    completed = 0

    with pipeline_connection() as conn:
        for s in searches:
            result = _run_one_search(
                conn,
                s,
                sites,
                results_per_site,
                hours_old,
                proxy_config,
                defaults,
                accept_locs,
                reject_locs,
                glassdoor_map,
                search_cfg=search_cfg,
            )
            completed += 1
            total_new += result["new"]
            total_existing += result["existing"]
            total_errors += result["errors"]
            total_failed += result.get("failed", 0)

            if completed % 5 == 0 or completed == len(searches):
                log.info(
                    "Progress: %d/%d queries done (%d new, %d dupes, %d errors)",
                    completed,
                    len(searches),
                    total_new,
                    total_existing,
                    total_errors,
                )

        # Final stats
        db_total = conn.scalar(
            select(
                func.count(),
            )
            .select_from(jobs),
        )

    log.info(
        "Full crawl complete: %d new | %d dupes | %d errors | %d total in DB",
        total_new,
        total_existing,
        total_errors,
        db_total,
    )

    return {
        "new": total_new,
        "existing": total_existing,
        "errors": total_errors,
        "failed": total_failed,
        "attempted": len(searches),
        "db_total": db_total,
        "queries": len(searches),
    }


# -- Public entry point ------------------------------------------------------

def run_discovery(cfg: dict | None = None) -> dict:
    """Main entry point for JobSpy-based job discovery.

    Loads search queries and locations from the user's search config YAML,
    then runs a full crawl across all configured job boards.

    Args:
        cfg: Override the search configuration dict. If None, loads from
             the user's searches.yaml file.

    Returns:
        Dict with stats: new, existing, errors, db_total, queries.
    """

    if cfg is None:
        cfg = config_loaders.load_search_config()

    if not cfg:
        log.warning(
            "No search configuration found. Run `aptivi init` to create one.",
        )

        return {
            "new": 0,
            "existing": 0,
            "errors": 0,
            "db_total": 0,
            "queries": 0,
        }

    proxy = cfg.get("proxy")
    sites = cfg.get("sites")

    if sites == []:
        return {
            "status": "skipped",
            "new": 0,
            "existing": 0,
            "errors": 0,
            "attempted": 0,
        }
    results_per_site = min(
        cfg.get("defaults", {}).get("results_per_site", 100),
        cfg.get("discovery", {}).get(
            "jobspy_max_results_per_site",
            50,
        ),
    )
    hours_old = cfg.get("defaults", {}).get("hours_old", 72)
    tiers = cfg.get("tiers")
    locations = cfg.get("location_labels")

    return _full_crawl(
        search_cfg=cfg,
        tiers=tiers,
        locations=locations,
        sites=sites,
        results_per_site=results_per_site,
        hours_old=hours_old,
        proxy=proxy,
    )
