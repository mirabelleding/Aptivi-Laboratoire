from __future__ import annotations

import re
import unicodedata
from urllib.parse import urlsplit

from aptivi.vacancies.identity import canonical_job_identity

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


_AGGREGATORS = {
    "indeed.com",
    "indeed.ca",
    "linkedin.com",
    "glassdoor.com",
    "glassdoor.ca",
    "ziprecruiter.com",
    "google.com",
    "jobbank.gc.ca",
    "careerjet.ca",
}


ATS_DOMAINS = {
    "greenhouse": (
        "greenhouse.io", "greenhouse.com",
        "greenhouse-mail.io",
    ),
    "lever": ("lever.co",),
    "lever-eu": ("lever.co",),
    "ashby": ("ashbyhq.com",),
    "workday": ("myworkday.com", "myworkdayjobs.com", "workday.com"),
}


def _host(url: str | None) -> str:
    try:
        parsed = urlsplit(url or "")

        return (
            (parsed.hostname or "").casefold()
            if parsed.scheme in ("http", "https")
            else ""
        )

    except ValueError:
        return ""


def domain_matches(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def resolve_employer_scope(
    url: str | None,
    application_url: str | None,
    site: str | None = None,
) -> dict | None:
    """
    Identify an employer-specific application scope from an ATS tenant
    or a direct career-site hostname.
    """
    identity = canonical_job_identity(url, application_url)

    if identity:
        parts = identity.split(":")
        provider = parts[0]

        if provider == "greenhouse":
            tenant = parts[2]
            key = ":".join(parts[:3])

        elif provider == "workday":
            tenant = parts[1].split(".")[0]
            key = ":".join(parts[:2])

        else:
            tenant = parts[1]
            key = ":".join(parts[:2])

        return {
            "key": key,
            "tenant": tenant,
            "provider": provider,
            "host": "",
        }

    host = _host(application_url) or _host(url)

    if (
        not host
        or any(
            domain_matches(host, domain)
            for domain in _AGGREGATORS
        )
    ):
        return None

    # An unrecognized shared ATS host cannot identify an employer safely.
    if any(
        domain_matches(host, domain)
        for domains in ATS_DOMAINS.values()
        for domain in domains
    ):
        return None

    return {
        "key": "host:" + host,
        "tenant": "",
        "provider": "direct",
        "host": host,
    }
