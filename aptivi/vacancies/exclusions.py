from __future__ import annotations

import re
import unicodedata

from sqlalchemy import Connection, Subquery, func, select

_SUFFIXES = {
    "inc",
    "incorporated",
    "corp",
    "corporation",
    "ltd",
    "limited",
    "llc",
    "llp",
    "plc",
    "gmbh",
    "ulc",
}

_UNKNOWN = {
    "",
    "nan",
    "none",
    "null",
    "unknown",
    "not disclosed",
    "n/a",
    "<na>",
}


def employer_name(value: object) -> str | None:
    """Accept an explicit textual employer, not a source site or guessed name."""

    if isinstance(value, dict):
        value = value.get("name")

    if not isinstance(value, str):
        return None
    value = " ".join(
        value.split(),
    )

    return value if value.casefold() not in _UNKNOWN else None


def normalize_employer(value: object) -> str:
    name = employer_name(value)

    if name is None:
        return ""
    name = unicodedata.normalize("NFKC", name).casefold()
    words = re.sub(r"[^\w]+", " ", name).split()

    while len(words) > 1 and words[-1] in _SUFFIXES:
        words.pop()

    return " ".join(words)


class EmployerExclusions:
    def __init__(self, search: dict | None = None):
        if search is None:
            from aptivi.runtime.config import loaders as config_loaders
            search = config_loaders.load_search_config()
        self.names = frozenset(
            filter(
                None,
                map(
                    normalize_employer,
                    search.get("exclude_employers", []),
                ),
            )
        )

    def matches(self, *names: object) -> bool:
        return any(
            normalize_employer(name) in self.names
            for name in names
        )


def structured_employer(entries: list) -> str | None:
    """Read hiringOrganization only from explicit JobPosting JSON-LD metadata."""
    names = {}

    def visit(value):
        if isinstance(value, list):
            for item in value:
                visit(item)

        elif isinstance(value, dict):
            types = value.get("@type", [])

            if (
                types == "JobPosting"
                or (isinstance(types, list) and "JobPosting" in types)
            ) and (name := employer_name(
                value.get("hiringOrganization"),
            )):
                names[normalize_employer(name)] = name

            if "@graph" in value:
                visit(value["@graph"])

    visit(entries)

    return (
        next(
            iter(
                names.values()
            )
        )
        if len(names) == 1
        else None
    )


def remember_employer(
    conn: Connection,
    url: str,
    name: object,
    *,
    authoritative: bool = False,
) -> None:
    """Backfill a rediscovered row without changing its application history."""
    from aptivi.vacancies.storage.schema import jobs

    if name := employer_name(name):
        expression = (
            name
            if authoritative
            else func.coalesce(
                func.nullif(
                    jobs.c.employer,
                    "",
                ),
                name,
            )
        )

        conn.execute(
            jobs.update()
            .where(jobs.c.url == url)
            .values(employer=expression),
        )


def prepare_work_queue(
    conn: Connection,
    search: dict | None = None,
) -> Subquery:
    """Return the policy-filtered queue for the caller's transaction."""
    from aptivi.vacancies.canonical import refresh_canonical_jobs
    from aptivi.vacancies.storage.schema import (
        canonical_vacancies,
        job_aliases,
        job_state,
        jobs,
    )
    refresh_canonical_jobs(conn)
    exclusions = EmployerExclusions(search)
    stmt = (
        select(
            job_state,
            canonical_vacancies.c.canonical_id,
        )
        .join(
            canonical_vacancies,
            canonical_vacancies.c.representative_job_id
            == job_state.c.job_id,
        )
        .where(
            canonical_vacancies.c.is_active == 1
        )
    )

    if exclusions.names:
        # Normalize each distinct observed name once. The resulting query has
        # no connection-local SQL function or temporary view dependencies.
        excluded = [
            name
            for name in conn.scalars(
                select(jobs.c.employer)
                .where(
                    jobs.c.employer.is_not(None),
                )
                .distinct(),
            )
            if exclusions.matches(name)
        ]

        if excluded:
            excluded_alias = (
                select(1)
                .select_from(job_aliases)
                .join(
                    jobs,
                    jobs.c.job_id == job_aliases.c.job_id,
                )
                .where(
                    job_aliases.c.canonical_id
                    == canonical_vacancies.c.canonical_id,
                    jobs.c.employer.in_(excluded),
                )
                .correlate(canonical_vacancies)
                .exists()
            )
            stmt = stmt.where(~excluded_alias)

    return stmt.subquery("eligible_jobs_work_queue")
