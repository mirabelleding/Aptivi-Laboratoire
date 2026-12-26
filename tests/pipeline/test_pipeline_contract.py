import sqlite3
import threading
from contextlib import closing
from unittest.mock import Mock

import pytest

from aptivi.config import loaders
from aptivi.pipeline import runner


def test_pipeline_bootstraps_before_concurrent(pipeline_db, monkeypatch):
    monkeypatch.setattr(runner, "initialize_environment", lambda: None)

    def execute(*args, **kwargs):
        assert pipeline_db.exists()

        with closing(sqlite3.connect(pipeline_db)) as conn:
            assert conn.execute(
                "PRAGMA journal_mode",
            ).fetchone()[0] == "wal"
            assert conn.execute(
                "SELECT COUNT(*) FROM jobs",
            ).fetchone()[0] == 0

        return {"stages": [], "errors": {}, "elapsed": 0.0}

    monkeypatch.setattr(runner, "_run_concurrent", execute)
    runner.run_pipeline(concurrent=True)


def test_concurrent_durations_are_independent(monkeypatch):
    short_done = threading.Event()

    def stage(
        name, tracker, stop_event,
        discovery_workers, enrichment_workers, sources,
    ):
        if name == "acquire":
            assert short_done.wait(2)
            threading.Event().wait(0.12)
        else:
            short_done.set()

        tracker.mark_done(name, {"status": "ok"})

    monkeypatch.setattr(runner, "_run_stage_concurrent", stage)
    result = runner._run_concurrent(["acquire", "score"])
    durations = {stage["stage"]: stage["elapsed"] for stage in result["stages"]}

    assert result["errors"] == {}
    assert durations["acquire"] - durations["score"] >= 0.1


def test_concurrent_interrupt_joins_active_work(monkeypatch):
    import _thread

    shutdown = threading.Event()
    completed = threading.Event()

    def stage(
        name, tracker, stop_event,
        discovery_workers, enrichment_workers, sources,
    ):
        threading.Event().wait(0.05)
        _thread.interrupt_main()
        assert stop_event.wait(2)
        shutdown.set()
        threading.Event().wait(0.05)
        tracker.mark_done(name, {"status": "interrupted"})
        completed.set()

    monkeypatch.setattr(runner, "_run_stage_concurrent", stage)
    result = runner._run_concurrent(["acquire"])

    assert shutdown.is_set()
    assert completed.is_set()
    assert result["errors"] == {"acquire": "interrupted"}


@pytest.mark.parametrize("concurrent", [False, True])
@pytest.mark.parametrize("workers", [1, 4])
def test_acquisition_worker_counts(
    pipeline_db,
    monkeypatch,
    concurrent: bool,
    workers: int,
) -> None:
    monkeypatch.setattr(
        runner,
        "initialize_environment",
        lambda: None,
    )
    acquire = Mock(return_value={"status": "ok"})
    monkeypatch.setitem(
        runner._STAGE_RUNNERS,
        "acquire",
        acquire,
    )

    result = runner.run_pipeline(
        stages=["acquire"],
        concurrent=concurrent,
        workers=workers,
    )

    assert result["errors"] == {}

    kwargs = acquire.call_args.kwargs
    assert kwargs["workers"] == workers
    assert kwargs["enrichment_workers"] == workers


def test_cancelled_concurrent_run_cannot_report_success(monkeypatch):
    import _thread

    def stage(
        name, tracker, stop_event,
        discovery_workers, enrichment_workers, sources,
    ):
        _thread.interrupt_main()
        assert stop_event.wait(2)
        tracker.mark_done(name, {"status": "ok"})

    monkeypatch.setattr(runner, "_run_stage_concurrent", stage)
    result = runner._run_concurrent(["acquire"])

    assert result["errors"] == {"pipeline": "interrupted"}
