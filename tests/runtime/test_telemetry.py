import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from types import SimpleNamespace

import pytest
from aptivi.runtime.config import paths as config_paths
from aptivi.runtime.config import settings as config_settings
from aptivi.runtime.infrastructure import telemetry

RUN_ID = "20261210_192229_183225"
JOB = {
    "url": "https://job-boards.greenhouse.io/example/jobs/123",
    "title": "Data Engineer",
    "site": "Example source",
    "fit_score": 8,
}


@pytest.fixture
def run(monkeypatch, tmp_path):
    path = tmp_path / "telemetry.db"
    monkeypatch.setattr(config_paths, "TELEMETRY_DB_PATH", path)
    monkeypatch.setattr(config_settings, "SIMPLIFY_ENABLED", True)
    monkeypatch.setattr(
        telemetry,
        "get_agent_backend",
        lambda *args, **kwargs: SimpleNamespace(
            name="codex",
            model="gpt-6-luna",
        ),
    )

    monkeypatch.setattr(
        telemetry,
        "git_version",
        lambda: "abc123-dirty",
    )

    assert telemetry.start_run(
        RUN_ID,
        agent="codex",
        model="gpt-6-luna",
        workers=4,
        dry_run=False,
    ) == RUN_ID

    return path


def rows(path, sql, parameters=()):
    with closing(
        sqlite3.connect(path),
    ) as conn:
        conn.row_factory = sqlite3.Row

        return [
            dict(row)
            for row in conn.execute(sql, parameters)
        ]


def test_run_and_attempt_lifecycle(run):
    attempt_id = telemetry.start_attempt(RUN_ID, 0, JOB)
    telemetry.record_usage_report(
        attempt_id,
        "codex",
        {
            "input_tokens": 1000,
            "cached_input_tokens": 900,
            "output_tokens": 50,
            "reasoning_output_tokens": 20,
        },
        terminal=True,
    )
    telemetry.finish_execution(attempt_id, 12, normal_exit=True)
    telemetry.finish_attempt(attempt_id, "applied", None, 1500)
    telemetry.finish_run(RUN_ID)

    attempt = rows(run, "SELECT * FROM attempt_usage")[0]
    summary = rows(run, "SELECT * FROM run_usage")[0]

    assert attempt["run_id"] == RUN_ID
    assert attempt["ats"] == "greenhouse"

    assert attempt["worker_id"] == 0
    assert attempt["git_version"] == "abc123-dirty"
    assert attempt["status"] == "applied"
    assert attempt["duration_ms"] == 1500

    assert attempt["tool_calls"] == 12
    assert attempt["reasoning_tokens"] == 20
    assert attempt["cost_usd"] is None
    assert attempt["usage_complete"] == 1

    assert attempt["uncached_input_tokens"] == 100
    assert attempt["cache_hit_rate"] == pytest.approx(0.9)
    assert attempt["total_tokens"] == 1050
    assert summary["attempts"] == summary["applied"] == 1

    assert summary["complete_usage_records"] == 1
    assert summary["finished_at"] is not None


def test_run_usage_localtime_and_existing_view_migration(run):
    started = "2026-12-11T03:32:33.883868+00:00"
    with closing(
        sqlite3.connect(run),
    ) as conn, conn:
        conn.execute(
            "UPDATE runs SET started_at = ?, finished_at = NULL",
            (started,),
        )
        conn.execute("DROP VIEW run_usage")
        conn.execute("CREATE VIEW run_usage AS SELECT * FROM runs")

    telemetry.initialize()
    telemetry.initialize()  # The migration is idempotent.
    raw = rows(run, "SELECT started_at FROM runs")[0]["started_at"]
    summary = rows(
        run,
        "SELECT started_at, finished_at, attempts FROM run_usage",
    )[0]

    expected = rows(
        run,
        "SELECT datetime(?, 'localtime') AS value",
        (started,),
    )[0]["value"]

    assert raw == started
    assert summary == {
        "started_at": expected,
        "finished_at": None,
        "attempts": 0,
    }
    assert len(summary["started_at"]) == 19


@pytest.mark.parametrize("normal_exit", [True, False])
def test_missing_usage_is_not_zero(run, normal_exit):
    attempt_id = telemetry.start_attempt(RUN_ID, 0, JOB)
    telemetry.finish_execution(
        attempt_id,
        120,
        normal_exit=normal_exit,
    )

    telemetry.finish_attempt(
        attempt_id,
        "needs_review",
        "tool_call_limit",
        1000,
    )
    attempt = rows(run, "SELECT * FROM application_attempts")[0]

    assert attempt["input_tokens"] is None
    assert attempt["cached_input_tokens"] is None

    assert attempt["output_tokens"] is None
    assert attempt["usage_reports"] == 0
    assert attempt["usage_complete"] == 0


def test_partial_usage_survives_interruption(run):
    attempt_id = telemetry.start_attempt(RUN_ID, 0, JOB)
    telemetry.record_usage_report(
        attempt_id,
        "codex",
        {
            "input_tokens": 100,
            "cached_input_tokens": 90,
            "output_tokens": 5,
        },
    )
    before = rows(run, "SELECT * FROM application_attempts")[0]

    assert before["finished_at"] is None
    assert before["status"] == "in_progress"
    assert before["input_tokens"] == 100
    telemetry.finish_execution(attempt_id, 5, normal_exit=False)
    telemetry.finish_attempt(
        attempt_id,
        "usage_exhausted",
        None,
        1000,
    )
    after = rows(run, "SELECT * FROM application_attempts")[0]

    assert after["input_tokens"] == 100
    assert after["usage_complete"] == 0
    assert after["reasoning_tokens"] is None


def test_incomplete_report_does_not_claim_complete_usage(run):
    attempt_id = telemetry.start_attempt(RUN_ID, 0, JOB)
    telemetry.record_usage_report(
        attempt_id,
        "codex",
        {
            "input_tokens": 100,
            "output_tokens": 10,
        },
    )

    telemetry.record_usage_report(
        attempt_id,
        "codex",
        {
            "input_tokens": 200,
            "cached_input_tokens": 150,
            "output_tokens": 20,
        },
        terminal=True,
    )
    telemetry.finish_execution(attempt_id, 1, normal_exit=True)
    attempt = rows(run, "SELECT * FROM attempt_usage")[0]

    assert attempt["input_tokens"] == 300
    assert attempt["cached_input_tokens"] == 150
    assert attempt["output_tokens"] == 30
    assert attempt["usage_complete"] == 0
    assert attempt["incomplete_usage_reports"] == 1

    assert attempt["cache_hit_rate"] is None
    assert attempt["uncached_input_tokens"] is None


def test_claude_normalized_usage_and_cost(run):
    attempt_id = telemetry.start_attempt(RUN_ID, 0, JOB)
    telemetry.record_usage_report(
        attempt_id,
        "claude",
        {
            "input_tokens": 10,
            "cache_read_input_tokens": 70,
            "cache_creation_input_tokens": 20,
            "output_tokens": 5,
        },
        cost_usd=0.15,
        terminal=True,
    )
    telemetry.finish_execution(attempt_id, 2, normal_exit=True)
    attempt = rows(run, "SELECT * FROM attempt_usage")[0]

    assert attempt["input_tokens"] == 100
    assert attempt["cached_input_tokens"] == 70
    assert attempt["uncached_input_tokens"] == 30
    assert attempt["cost_usd"] == pytest.approx(0.15)
    assert attempt["usage_complete"] == 1


def test_concurrent_workers_and_repeated_job(run):
    def worker(worker_id):
        attempt_id = telemetry.start_attempt(RUN_ID, worker_id, JOB)
        telemetry.record_usage_report(
            attempt_id,
            "codex",
            {
                "input_tokens": 10,
                "cached_input_tokens": 8,
                "output_tokens": 1,
            },
            terminal=True,
        )
        telemetry.finish_execution(attempt_id, 2, normal_exit=True)
        telemetry.finish_attempt(attempt_id, "applied", None, 1000)

        return attempt_id

    with ThreadPoolExecutor(max_workers=4) as executor:
        attempt_ids = list(
            executor.map(
                worker,
                range(16),
            ),
        )

    assert None not in attempt_ids
    assert len(set(attempt_ids)) == 16
    summary = rows(run, "SELECT * FROM run_usage")[0]

    assert summary["attempts"] == summary["applied"] == 16
    assert summary["input_tokens"] == 160
    assert summary["cached_input_tokens"] == 128
    assert summary["output_tokens"] == 16
    assert summary["complete_usage_records"] == 16


def test_invalid_reports_and_unavailable_db_do_not_break_jobs(
    run,
    monkeypatch,
):
    attempt_id = telemetry.start_attempt(RUN_ID, 0, JOB)
    telemetry.record_usage_report(
        attempt_id,
        "codex",
        {
            "input_tokens": -1,
            "output_tokens": None,
        },
        terminal=True,
    )
    telemetry.finish_execution(attempt_id, 0, normal_exit=True)
    attempt = rows(run, "SELECT * FROM application_attempts")[0]

    assert attempt["input_tokens"] is None
    assert attempt["output_tokens"] is None
    assert attempt["usage_complete"] == 0
    monkeypatch.setattr(
        config_paths,
        "TELEMETRY_DB_PATH",
        run.parent / "missing" / "x.db",
    )

    assert telemetry.start_attempt(RUN_ID, 1, JOB) is None
    telemetry.finish_run(RUN_ID)
