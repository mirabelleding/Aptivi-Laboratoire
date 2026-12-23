from collections.abc import Mapping
from urllib.parse import parse_qsl, urlsplit

from sqlalchemy import and_, func, or_


def valid_destination(url: str | None) -> bool:
    if (
        not isinstance(url, str)
        or not url.strip()
        or any(char.isspace() for char in url)
    ):
        return False

    try:
        parsed = urlsplit(url)

    except ValueError:
        return False

    segments = [part.casefold() for part in parsed.path.split("/") if part]
    generic = {
        "jobs", "careers", "career", "apply", "search", "home",
        "vacancies", "positions",
    }

    identifiers = {
        "jobid", "job_id", "job", "postingid", "posting_id",
        "gh_jid", "jk", "reqid", "requisitionid", "id",
    }
    specific_query = any(
        key.casefold() in identifiers and value
        for key, value in parse_qsl(parsed.query)
    )

    return bool(
        parsed.scheme in {"http", "https"}
        and parsed.hostname
        and not parsed.username
        and not parsed.password
        and (
            any(part not in generic for part in segments)
            or specific_query
        )
    )


def missing_fields(record: Mapping) -> frozenset[str]:
    missing = set()

    if not (
        record.get("description_complete")
        and (record.get("description") or "").strip()
    ):
        missing.add("description")

    if not valid_destination(record.get("application_url")):
        missing.add("application_url")

    return frozenset(missing)


def needs_enrichment(columns):
    return or_(
        columns.description_complete.is_not(1),
        columns.description.is_(None),
        func.trim(columns.description) == "",
        func.valid_application_destination(columns.application_url) == 0,
    )


def ready_for_scoring(columns):
    return and_(
        columns.description_complete == 1,
        columns.description.is_not(None),
        func.trim(columns.description) != "",
        func.valid_application_destination(columns.application_url) == 1,
    )
