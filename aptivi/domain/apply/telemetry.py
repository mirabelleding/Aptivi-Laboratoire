from __future__ import annotations

import logging
import math
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

from aptivi.config import paths as config_paths
from aptivi.config import settings as config_settings
from aptivi.ml.agents.backends import get_agent_backend
from aptivi.ml.agents.usage import normalize_token_usage
from aptivi.runtime.git import git_version
from aptivi.vacancies.identity import canonical_job_identity

logger = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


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
                ats, started_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                worker_id,
                job["url"],
                job.get("title"),
                job.get("site"),
                ats,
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
    normalized = normalize_token_usage(backend, raw)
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
