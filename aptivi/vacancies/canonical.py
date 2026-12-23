from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from aptivi.vacancies.identity import ats_identity

_JOB_ID = re.compile(
    r"(?:\d{3,}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})$",
    re.I,
)

_JOB_SEGMENTS = {
    "job",
    "jobs",
    "posting",
    "postings",
    "requisition",
    "requisitions",
    "vacancy",
    "vacancies",
    "position",
    "positions",
    "apply",
    "application",
}


def url_key(url):
    if not url:
        return None
    ats = ats_identity(url)

    if ats:
        return "ats:" + ats

    try:
        p = urlsplit(url)
        host = (p.hostname or "").casefold()

        if (
            p.scheme not in {"http", "https"}
            or not host
            or p.username
            or p.password
        ):
            return None

    except ValueError:
        return None
    parts = [part for part in p.path.split("/") if part]

    if (
        (host == "linkedin.com" or host.endswith(".linkedin.com"))
        and parts[:2] == ["jobs", "view"]
        and len(parts) == 3
    ):
        m = re.search(r"(?:^|-)(\d+)$", parts[2])

        return f"linkedin:{m[1]}" if m else None

    # Indeed job keys are site-specific; do not infer identity from a redirect URL.
    if (
        host in {"indeed.com", "www.indeed.com", "ca.indeed.com"}
        and p.path.rstrip("/") == "/viewjob"
    ):
        jk = dict(
            parse_qsl(p.query),
        ).get("jk", "")

        return (
            "indeed:" + jk.casefold()
            if re.fullmatch(r"[0-9a-f]{16}", jk, re.I)
            else None
        )

    named_identifier = any(
        key.casefold() in {"jobid", "job_id", "postingid", "reqid", "requisitionid"}
        and value
        for key, value in parse_qsl(p.query)
    )
    if not named_identifier and not any(
        (
            parts[i].casefold() in _JOB_SEGMENTS
            and _JOB_ID.fullmatch(parts[i+1])
        )
        for i in range(
            len(parts)-1,
        )
    ):
        return None
    query = [
        (k,v)
        for k,v in parse_qsl(p.query, keep_blank_values=True)
        if not (
            k.casefold().startswith("utm_")
            or k.casefold() in {"gclid", "fbclid"}
        )
    ]

    # Preserve unknown query parameters and their order; they may carry job identity.
    return "direct:" + urlunsplit(
        (
            p.scheme,
            p.netloc.lower(),
            p.path,
            urlencode(query),
            "",
        ),
    )


def candidate_keys(row):
    own, apply = url_key(
        row.get("url"),
    ), url_key(
        row.get("application_url"),
    )

    if (
        own
        and apply
        and own.startswith("ats:")
        and apply.startswith("ats:")
        and own != apply
    ):
        # A possibly mis-extracted apply URL must not merge two distinct ATS jobs.
        return {own}

    return {key for key in (own,apply) if key} or {
        "row:" + row["url"],
    }


def _representative_rank(row):
    status = row.get("apply_status")

    # Preserve terminal, review and attempt state before scoring and enrichment.
    return (
        -int(
            bool(
                row.get("applied_at")
                or status == "applied"
            )
        ),
        -int(status == "in_progress"),
        -int(
            status in {
                "needs_review",
                "human_required",
                "manual",
                "excluded",
            }
        ),
        -int(
            bool(
                status
                or row.get("apply_attempts")
            )
        ),
        -int(
            row.get("suitability_score") is not None
            and row.get("desirability_score") is not None
        ),
        -int(
            bool(
                row.get("description_complete")
                and row.get("description")
            )
        ),
        -int(
            bool(
                row.get("ats_provider")
                or ats_identity(row["url"])
            ),
        ),
        row.get("discovered_at") or "9999",
        row["url"],
    )
