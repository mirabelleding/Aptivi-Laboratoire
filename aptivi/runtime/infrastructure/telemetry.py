from __future__ import annotations

import logging
import math
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

from aptivi.automation.ai.agents.backends import get_agent_backend
from aptivi.automation.ai.agents.usage import normalize_usage
from aptivi.runtime.config import paths as config_paths
from aptivi.runtime.config import settings as config_settings
from aptivi.runtime.infrastructure.git import git_version
from aptivi.vacancies.identity import canonical_job_identity

logger = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    agent TEXT NOT NULL,
    model TEXT NOT NULL,
    reasoning_effort TEXT,
    workers INTEGER NOT NULL CHECK (workers > 0),
    dry_run INTEGER NOT NULL CHECK (dry_run IN (0, 1)),
    simplify_enabled INTEGER NOT NULL CHECK (simplify_enabled IN (0, 1)),
    git_version TEXT
);

CREATE TABLE IF NOT EXISTS application_attempts (
    attempt_id INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    worker_id INTEGER NOT NULL,
    job_url TEXT NOT NULL,
    job_title TEXT,
    source TEXT,
    ats TEXT,
    fit_score INTEGER,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    duration_ms INTEGER CHECK (duration_ms >= 0),
    status TEXT NOT NULL DEFAULT 'in_progress',
    reason TEXT,
    tool_calls INTEGER CHECK (tool_calls >= 0),
    input_tokens INTEGER CHECK (input_tokens >= 0),
    cached_input_tokens INTEGER CHECK (cached_input_tokens >= 0),
    output_tokens INTEGER CHECK (output_tokens >= 0),
    reasoning_tokens INTEGER CHECK (reasoning_tokens >= 0),
    cost_usd REAL CHECK (cost_usd >= 0),
    usage_reports INTEGER NOT NULL DEFAULT 0,
    incomplete_usage_reports INTEGER NOT NULL DEFAULT 0,
    terminal_usage_reported INTEGER NOT NULL DEFAULT 0,
    usage_complete INTEGER NOT NULL DEFAULT 0,
    CHECK (cached_input_tokens <= input_tokens),
    CHECK (usage_complete IN (0, 1)),
    CHECK (terminal_usage_reported IN (0, 1))
);

CREATE INDEX IF NOT EXISTS idx_attempts_run
ON application_attempts(run_id, worker_id);

CREATE INDEX IF NOT EXISTS idx_attempts_job
ON application_attempts(job_url);

CREATE VIEW IF NOT EXISTS attempt_usage AS
SELECT
    a.*,
    r.agent, r.model, r.reasoning_effort, r.git_version,
    r.workers, r.dry_run, r.simplify_enabled,
    CASE WHEN a.incomplete_usage_reports = 0
         THEN a.input_tokens - a.cached_input_tokens END AS uncached_input_tokens,
    CASE WHEN a.incomplete_usage_reports = 0
         THEN 1.0 * a.cached_input_tokens / NULLIF(a.input_tokens, 0)
         END AS cache_hit_rate,
    CASE WHEN a.incomplete_usage_reports = 0
         THEN a.input_tokens + a.output_tokens END AS total_tokens
FROM application_attempts AS a
JOIN runs AS r USING (run_id);

CREATE VIEW IF NOT EXISTS run_usage AS
SELECT
    r.run_id,
    datetime(r.started_at, 'localtime') AS started_at,
    datetime(r.finished_at, 'localtime') AS finished_at,
    r.agent, r.model,
    r.reasoning_effort, r.git_version, r.workers, r.dry_run, r.simplify_enabled,
    COUNT(a.attempt_id) AS attempts,
    COUNT(CASE WHEN a.status = 'applied' THEN 1 END) AS applied,
    COUNT(a.input_tokens) AS usage_records,
    COUNT(CASE WHEN a.usage_complete = 1 THEN 1 END) AS complete_usage_records,
    SUM(a.input_tokens) AS input_tokens,
    SUM(a.cached_input_tokens) AS cached_input_tokens,
    SUM(CASE WHEN a.incomplete_usage_reports = 0
             THEN a.input_tokens - a.cached_input_tokens END) AS uncached_input_tokens,
    SUM(a.output_tokens) AS output_tokens,
    SUM(a.reasoning_tokens) AS reasoning_tokens,
    SUM(a.cost_usd) AS cost_usd,
    1.0 * SUM(CASE WHEN a.incomplete_usage_reports = 0
                       AND a.cached_input_tokens IS NOT NULL
                   THEN a.cached_input_tokens END)
        / NULLIF(SUM(CASE WHEN a.incomplete_usage_reports = 0
                              AND a.cached_input_tokens IS NOT NULL
                          THEN a.input_tokens END), 0) AS cache_hit_rate
FROM runs AS r
LEFT JOIN application_attempts AS a USING (run_id)
GROUP BY r.run_id;
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(config_paths.TELEMETRY_DB_PATH, timeout=2)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 2000")

    return conn


def initialize() -> None:
    """Create the independent database before launching parallel workers."""
    config_paths.TELEMETRY_DB_PATH.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    with closing(
        _connect(),
    ) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(_SCHEMA)

        # Existing databases retain old CREATE VIEW IF NOT EXISTS definitions.
        # Replace only the outdated view, atomically; raw UTC records are untouched.
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            columns = {
                row[1]
                for row in conn.execute(
                    "PRAGMA table_info(attempt_usage)",
                )
            }

            if "workers" not in columns:
                conn.execute("DROP VIEW attempt_usage")
                conn.execute(
                    _SCHEMA[
                        _SCHEMA.index("CREATE VIEW IF NOT EXISTS attempt_usage AS"):
                        _SCHEMA.index("CREATE VIEW IF NOT EXISTS run_usage AS")
                    ].strip(),
                )
            view_sql = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'view' AND name = 'run_usage'"
            ).fetchone()[0]

            if "datetime(r.started_at, 'localtime')" not in view_sql:
                conn.execute("DROP VIEW run_usage")
                conn.execute(
                    _SCHEMA[_SCHEMA.index(
                        "CREATE VIEW IF NOT EXISTS run_usage AS",
                    ):],
                )


def _write(
    sql: str,
    parameters: tuple[object, ...] | dict[str, object] = (),
) -> int | None:
    """Commit immediately; instrumentation must never stop an application."""

    try:
        with closing(
            _connect(),
        ) as conn, conn:
            cursor = conn.execute(sql, parameters)

            return cursor.lastrowid

    except (
        sqlite3.Error,
        OSError,
        ValueError,
        TypeError,
        OverflowError,
    ) as exc:
        logger.warning(
            "Telemetry write failed (%s)",
            type(exc).__name__,
        )

        return None


def start_run(
    run_id: str,
    *,
    agent: str | None,
    model: str,
    workers: int,
    dry_run: bool,
) -> str | None:
    """Register a run using the existing log directory identifier."""

    try:
        initialize()
        backend = get_agent_backend(agent, model=model)
        inserted = _write(
            """
            INSERT INTO runs (
                run_id, started_at, agent, model, workers, dry_run,
                simplify_enabled, git_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                _now(),
                backend.name,
                backend.model,
                workers,
                int(dry_run),
                int(config_settings.SIMPLIFY_ENABLED),
                git_version(),
            ),
        )

        return run_id if inserted is not None else None

    except Exception as exc:
        logger.warning(
            "Telemetry initialization failed (%s)",
            type(exc).__name__,
        )

        return None


def finish_run(run_id: str | None) -> None:
    if run_id is not None:
        _write(
            "UPDATE runs SET finished_at = ? WHERE run_id = ?",
            (_now(), run_id),
        )


def start_attempt(
    run_id: str | None,
    worker_id: int,
    job: dict,
) -> int | None:
    if run_id is None:
        return None

    try:
        identity = canonical_job_identity(
            job.get("url"),
            job.get("application_url"),
        )
        ats = identity.partition(":")[0] if identity else None

        return _write(
            """
            INSERT INTO application_attempts (
                run_id, worker_id, job_url, job_title, source,
                ats, fit_score, started_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                worker_id,
                job["url"],
                job.get("title"),
                job.get("site"),
                ats,
                job.get("fit_score"),
                _now(),
            ),
        )

    except Exception as exc:
        logger.warning(
            "Telemetry attempt setup failed (%s)",
            type(exc).__name__,
        )

        return None


def _count(value: object) -> int | None:
    return (
        value
        if type(value) is int and 0 <= value < 2**63
        else None
    )


def _cost(value: object) -> float | None:
    if type(value) not in (int, float):
        return None

    try:
        cost = float(value)

    except OverflowError:
        return None

    return cost if math.isfinite(cost) and cost >= 0 else None


def record_usage_report(
    attempt_id: int | None,
    backend: str,
    raw_usage: object,
    *,
    cost_usd: object = None,
    terminal: bool = False,
) -> None:
    """Persist reported counters; absent counters are not zero usage."""

    if attempt_id is None:
        return

    raw = raw_usage if isinstance(raw_usage, dict) else {}
    normalized = normalize_usage(backend, raw)
    input_reported = _count(
        raw.get("input_tokens"),
    ) is not None
    output = _count(
        raw.get("output_tokens"),
    )

    cache_key = (
        "cache_read_input_tokens"
        if backend == "claude"
        else "cached_input_tokens"
    )

    cache_read = _count(
        raw.get(cache_key),
    )
    # Preserve the existing Claude convention for omitted cache counters.
    cache_valid = cache_read is not None or (
        backend == "claude" and cache_key not in raw
    )
    cache_creation_valid = (
        backend != "claude"
        or "cache_creation_input_tokens" not in raw
        or _count(raw["cache_creation_input_tokens"]) is not None
    )

    input_tokens = (
        _count(normalized.input_tokens)
        if (
            input_reported
            and cache_creation_valid
            and (backend != "claude" or cache_valid)
        )
        else None
    )

    if backend != "claude" and cache_read is not None:
        cache_valid = (
            input_tokens is not None
            and cache_read <= input_tokens
        )

    cached = (
        _count(normalized.cached_input_tokens)
        if input_tokens is not None and cache_valid
        else None
    )

    reasoning = _count(
        raw.get("reasoning_output_tokens"),
    )

    if reasoning is None:
        reasoning = _count(
            raw.get("reasoning_tokens"),
        )

    cost = _cost(cost_usd)
    counters = {
        "input_tokens": input_tokens,
        "cached_input_tokens": cached,
        "output_tokens": output,
        "reasoning_tokens": reasoning,
        "cost_usd": cost,
    }

    if all(value is None for value in counters.values()):
        return

    complete_report = all(
        value is not None for value in (input_tokens, cached, output)
    )
    terminal_report = int(terminal and complete_report)
    # A sum with missing reports is a lower bound, not a complete total.
    # Keep optional counters unknown until they have actually been reported.
    _write(
        """
        UPDATE application_attempts SET
            input_tokens = COALESCE(
                input_tokens + :input_tokens, input_tokens, :input_tokens
            ),
            cached_input_tokens = COALESCE(
                cached_input_tokens + :cached_input_tokens,
                cached_input_tokens, :cached_input_tokens
            ),
            output_tokens = COALESCE(
                output_tokens + :output_tokens, output_tokens, :output_tokens
            ),
            reasoning_tokens = COALESCE(
                reasoning_tokens + :reasoning_tokens,
                reasoning_tokens, :reasoning_tokens
            ),
            cost_usd = COALESCE(
                cost_usd + :cost_usd, cost_usd, :cost_usd
            ),
            usage_reports = usage_reports + 1,
            incomplete_usage_reports = incomplete_usage_reports + :incomplete,
            terminal_usage_reported = MAX(terminal_usage_reported, :terminal)
        WHERE attempt_id = :attempt_id
        """,
        {
            **counters,
            "incomplete": int(not complete_report),
            "terminal": terminal_report,
            "attempt_id": attempt_id,
        },
    )


def finish_execution(
    attempt_id: int | None,
    tool_calls: int,
    *,
    normal_exit: bool,
) -> None:
    """Only a normal exit with terminal usage establishes complete counters."""

    if attempt_id is not None:
        _write(
            """
            UPDATE application_attempts SET
                tool_calls = ?,
                usage_complete = CASE WHEN ? AND incomplete_usage_reports = 0
                                      THEN terminal_usage_reported ELSE 0 END
            WHERE attempt_id = ?
            """,
            (tool_calls, int(normal_exit), attempt_id),
        )


def finish_attempt(
    attempt_id: int | None,
    status: str,
    reason: str | None,
    duration_ms: int,
) -> None:
    if attempt_id is not None:
        _write(
            """
            UPDATE application_attempts
            SET finished_at = ?, status = ?, reason = ?, duration_ms = ?
            WHERE attempt_id = ? AND finished_at IS NULL
            """,
            (_now(), status, reason, duration_ms, attempt_id),
        )
