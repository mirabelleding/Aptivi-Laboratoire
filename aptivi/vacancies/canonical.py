from __future__ import annotations

import re
from collections import defaultdict
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import Connection, or_, select

from aptivi.vacancies.identity import ats_identity
from aptivi.vacancies.storage.schema import (
    canonical_sync,
    canonical_vacancies,
    job_aliases,
    job_state,
    jobs,
)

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
}


def url_key(url):
    """Only recognize strong, vacancy-specific identifiers, never generic career pages."""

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

    if not any(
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
        if not ((
            k.casefold().startswith("utm_")
            or k.casefold() in {"gclid", "fbclid"}
        ))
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


def _key_rank(key):
    return (
        (
            0
            if key.startswith("ats:")
            else 1
            if key.startswith("direct:")
            else 2
            if not key.startswith("row:")
            else 3
        ),
        key,
    )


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
            row.get("fit_score") is not None
        ),
        -int(
            bool(
                row.get("full_description")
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


def _groups(rows):
    """Union strong identifiers, refusing to bridge conflicting known ATS identities."""
    parents = list(
        range(
            len(rows),
        ),
    )
    keys = [candidate_keys(row) for row in rows]
    ats_keys = [
        {
            k for k in row_keys
            if k.startswith("ats:")
        }
        for row_keys in keys
    ]
    def root(i):
        while i != parents[i]:
            parents[i] = parents[parents[i]]
            i = parents[i]

        return i
    owners = defaultdict(list)

    for i,row_keys in enumerate(keys):
        for key in sorted(row_keys, key=_key_rank):
            for other in owners[key]:
                a,b = root(i),root(other)

                if a == b:
                    continue

                if (
                    ats_keys[a]
                    and ats_keys[b]
                    and ats_keys[a] != ats_keys[b]
                ):
                    continue

                parents[b] = a
                ats_keys[a] |= ats_keys[b]

            owners[key].append(i)

    groups = defaultdict(list)

    for i,row in enumerate(rows):
        groups[root(i)].append((row,keys[i]))

    return groups.values()


def refresh_canonical_jobs(conn: Connection) -> None:
    """Refresh derived identity tables without committing the transaction."""
    # SQLAlchemy's logical autobegin need not start a SQLite transaction.
    # Reserve the writer before reading the dirty marker or source records.
    # A caller that has already begun a transaction owns its reservation.
    if not conn.connection.driver_connection.in_transaction:
        conn.exec_driver_sql("BEGIN IMMEDIATE")

    if not conn.scalar(
        select(canonical_sync.c.dirty)
        .where(canonical_sync.c.id == 1),
    ):
        return
    rows = [
        dict(row)
        for row in conn.execute(
            select(job_state)
            .order_by(job_state.c.url),
        ).mappings()
    ]
    vacancies, aliases = [], []

    for group in _groups(rows):
        members = [row for row, _ in group]
        identity = min(
            set.union(
                *(keys for _, keys in group)
            ),
            key=_key_rank,
        )
        rep = min(members, key=_representative_rank)
        checked = [
            row for row in members
            if (
                row.get("ats_provider")
                and row.get("last_checked_at")
            )
        ]
        # Confirmed ATS snapshots take precedence over aggregator status.
        active = any(
            row["is_active"]
            for row in (checked or members)
        )

        vacancies.append(
            {
                "canonical_id": identity,
                "representative_job_id": rep["job_id"],
                "is_active": int(active),
                "alias_count": len(members),
            }
        )

        aliases.extend(
            {
                "job_id": row["job_id"],
                "canonical_id": identity,
            } for row in members
        )

    conn.execute(
        job_aliases.delete()
    )
    conn.execute(
        canonical_vacancies.delete()
    )

    if vacancies:
        conn.execute(
            canonical_vacancies.insert(),
            vacancies,
        )

        conn.execute(
            job_aliases.insert(),
            aliases,
        )

    conn.execute(
        canonical_sync.update()
        .where(canonical_sync.c.id == 1)
        .values(dirty=0),
    )


def is_current_work_item(conn: Connection, url: str) -> bool:
    """Recheck eligibility before costly processing."""

    from aptivi.vacancies.exclusions import prepare_work_queue
    queue = prepare_work_queue(conn)

    return conn.scalar(
        select(queue.c.job_id)
        .where(queue.c.url == url),
    ) is not None


def resolve_target(conn: Connection, target: str) -> str | None:
    """Resolve an exact source alias or a strong vacancy identity."""

    refresh_canonical_jobs(conn)
    representative = jobs.alias("representative")
    stmt = (
        select(representative.c.url)
        .select_from(canonical_vacancies)
        .join(
            representative,
            representative.c.job_id
            == canonical_vacancies.c.representative_job_id,
        )
    )

    exact = conn.scalars(
        stmt.join(
            job_aliases,
            job_aliases.c.canonical_id
            == canonical_vacancies.c.canonical_id,
        )
        .join(
            job_state,
            job_state.c.job_id == job_aliases.c.job_id,
        )
        .where(
            or_(
                job_state.c.url == target,
                job_state.c.application_url == target,
            ),
        )
        .distinct(),
    ).all()

    if len(exact) == 1:
        return exact[0]

    if exact:
        return None
    key = url_key(target)

    if not key:
        return None

    return conn.scalar(
        stmt.where(canonical_vacancies.c.canonical_id == key),
    )
