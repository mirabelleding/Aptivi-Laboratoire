from __future__ import annotations

import hashlib
import re
import sqlite3
from urllib.parse import SplitResult, urlsplit

SCHEMA = """CREATE TABLE IF NOT EXISTS accounts (
    identity TEXT NOT NULL, portal_id TEXT NOT NULL, employer TEXT NOT NULL,
    status TEXT NOT NULL, created_at TEXT, last_login_at TEXT,
    last_seen TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (identity, portal_id))"""

EVENTS = {
    "registered",
    "verification_pending",
    "login_confirmed",
    "login_failed",
}

_HOST = re.compile(
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}",
)
_PATH = re.compile(r"(?:/[A-Za-z0-9][A-Za-z0-9_-]{0,63}){0,4}")
_WORKDAY_LOCALE = re.compile(r"[a-z]{2}-[a-z]{2}", re.IGNORECASE)
# A provider-wide origin or an aggregator does not identify a tenant.
_SHARED_DOMAINS = (
    "greenhouse.io",
    "greenhouse.com",
    "grnh.se",
    "lever.co",
    "ashbyhq.com",
    "myworkdayjobs.com",
    "myworkday.com",
    "workday.com",
    "smartrecruiters.com",
    "workable.com",
    "jobvite.com",
    "icims.com",
    "taleo.net",
    "oraclecloud.com",
    "adp.com",
    "bamboohr.com",
    "successfactors.com",
    "indeed.com",
    "indeed.ca",
    "linkedin.com",
    "glassdoor.com",
    "glassdoor.ca",
    "ziprecruiter.com",
    "google.com",
    "jobbank.gc.ca",
    "careerjet.ca",
)


def portal_identity(profile: dict) -> str:
    credentials = profile.get("portal_credentials", {})
    email = (
        credentials.get("email")
        if isinstance(credentials, dict)
        else None
    )

    if (
        not isinstance(email, str)
        or not email.strip()
        or "@" not in email
    ):
        return ""

    return hashlib.sha256(
        email.strip().casefold().encode(),
    ).hexdigest()


def canonical_portal(value: object) -> str:
    """Accept only HTTPS origin plus stable tenant segments, never login URLs with tokens."""

    if (
        not isinstance(value, str)
        or len(value) > 300
        or any(c.isspace() for c in value)
    ):
        return ""

    try:
        parts = urlsplit(value)
        host = parts.hostname or ""
        path = parts.path.rstrip("/")

        if (parts.scheme != "https" or not _HOST.fullmatch(host)
            or parts.username is not None or (
                parts.password
                is not None
            )
            or parts.port not in (None, 443) or parts.query or parts.fragment
            or "?" in value or "#" in value or not _PATH.fullmatch(path)):
            return ""

    except ValueError:
        return ""

    return f"https://{host}{path}"


def record_accounts(
    connection: sqlite3.Connection,
    profile: dict,
    observations: list[dict],
) -> None:
    identity = portal_identity(profile)

    if not identity:
        return

    for item in observations:
        portal = item["portal_id"]
        event = item["event"]

        if event == "login_failed":
            # A failure neither proves that an account exists nor invalidates one.
            connection.execute(
                "UPDATE accounts SET last_seen=CURRENT_TIMESTAMP "
                                   "WHERE identity=? AND portal_id=?",
                (identity, portal),
            )

            continue

        status = "confirmed" if event == "login_confirmed" else event
        created = event in {"registered", "verification_pending"}
        logged_in = event == "login_confirmed"
        connection.execute(
            """INSERT INTO accounts (identity, portal_id, employer, status, created_at, last_login_at)
               VALUES (?, ?, ?, ?, CASE WHEN ? THEN CURRENT_TIMESTAMP END,
                       CASE WHEN ? THEN CURRENT_TIMESTAMP END)
               ON CONFLICT(identity, portal_id) DO UPDATE SET
                   employer=CASE WHEN excluded.employer != '' THEN excluded.employer ELSE accounts.employer END,
                   status=CASE WHEN accounts.status='confirmed' OR excluded.status='confirmed' THEN 'confirmed'
                               WHEN accounts.status='verification_pending' OR excluded.status='verification_pending'
                               THEN 'verification_pending' ELSE 'registered' END,
                   created_at=COALESCE(accounts.created_at, excluded.created_at),
                   last_login_at=COALESCE(excluded.last_login_at, accounts.last_login_at),
                   last_seen=CURRENT_TIMESTAMP""",
            (
                identity,
                portal,
                item["employer"],
                status,
                created,
                logged_in,
            ),
        )


def _realm_url(value: object) -> SplitResult | None:
    if not isinstance(value, str) or not value:
        return None

    try:
        parts = urlsplit(value)

        if (parts.scheme == "https" and parts.hostname and (
            parts.port
            in (None, 443)
        )
            and parts.username is None and parts.password is None):
            return parts

    except ValueError:
        pass

    return None


def _realm_path(url: SplitResult) -> tuple[str, ...]:
    parts = (
        tuple(url.path.strip("/").split("/"))
        if url.path.strip("/")
        else ()
    )

    if (
        (url.hostname or "").endswith(".myworkdayjobs.com")
        and parts
        and _WORKDAY_LOCALE.fullmatch(parts[0])
    ):
        return parts[1:]

    return parts


def _matches_realm(portal: SplitResult, target: SplitResult) -> bool:
    if portal.hostname != target.hostname:
        return False

    realm = _realm_path(portal)

    if realm:
        return _realm_path(target)[:len(realm)] == realm

    host = portal.hostname or ""

    return not any(
        host == domain or host.endswith("." + domain)
        for domain in _SHARED_DOMAINS
    )


def known_accounts(
    connection: sqlite3.Connection,
    profile: dict,
    job: dict | None = None,
) -> list[dict]:
    """Return all records for inspection, or only job-relevant account hints."""
    identity = portal_identity(profile)

    if not identity:
        return []

    rows = [dict(row) for row in connection.execute(
        """SELECT portal_id, employer, status, created_at, last_login_at, last_seen FROM accounts
           WHERE identity=? ORDER BY last_seen DESC, portal_id""", (identity,)
    )]

    if job is None:
        return rows

    targets = tuple(target for key in ("application_url", "url")
                    if (
                        (target := _realm_url(
                            job.get(key),
                        ))
                        is not None
                    ))

    employer = str(
        job.get("company") or "",
    ).strip().casefold()
    matches = []
    employer_hints = []

    for row in rows:
        portal = _realm_url(row["portal_id"])

        if portal is None:
            continue

        if any(
            _matches_realm(portal, target)
            for target in targets
        ):
            matches.append(row)

        elif (employer and (
            row["employer"].strip().casefold()
            == employer
        )
              and not any(
                  portal.hostname == target.hostname
                  for target in targets
              )):
            # An explicit employer name can identify a separate login origin,
            # but never overrides a conflicting tenant on the same host.
            employer_hints.append(row)

    return matches + employer_hints
