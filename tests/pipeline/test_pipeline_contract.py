import sqlite3
import threading
from contextlib import closing

from aptivi.config import loaders
from aptivi.pipeline import runner


def test_dry_run_does_not_initialize_or_access_database(monkeypatch):
    monkeypatch.setattr(loaders, "load_search_config", dict)

    def forbidden(*args, **kwargs):
        raise AssertionError("dry run must not perform this operation")

    monkeypatch.setattr(runner, "pipeline_connection", forbidden)
    monkeypatch.setattr(runner, "open_pipeline_database", forbidden)
    monkeypatch.setattr(runner, "initialize_environment", forbidden)
    monkeypatch.setattr(runner, "_run_streaming", forbidden)
    monkeypatch.setattr(runner, "_run_sequential", forbidden)

    result = runner.run_pipeline(dry_run=True, stream=True)
    assert result == {"stages": [], "errors": {}, "elapsed": 0.0}


def test_pipeline_bootstraps_before_streaming(pipeline_db, monkeypatch):
    monkeypatch.setattr(runner, "initialize_environment", lambda: None)

    def stream(*args, **kwargs):
        assert pipeline_db.exists()

        with closing(sqlite3.connect(pipeline_db)) as conn:
            assert conn.execute(
                "PRAGMA journal_mode",
            ).fetchone()[0] == "wal"
            assert conn.execute(
                "SELECT COUNT(*) FROM jobs",
            ).fetchone()[0] == 0

        return {"stages": [], "errors": {}, "elapsed": 0.0}

    monkeypatch.setattr(runner, "_run_streaming", stream)
    runner.run_pipeline(stream=True)


def test_streaming_durations_are_independent(monkeypatch):
    short_done = threading.Event()

    def stage(name, tracker, stop_event, workers, sources, enrichment_workers):
        if name == "acquire":
            assert short_done.wait(2)
            threading.Event().wait(0.12)
        else:
            short_done.set()

        tracker.mark_done(name, {"status": "ok"})

    monkeypatch.setattr(runner, "_run_stage_streaming", stage)
    result = runner._run_streaming(["acquire", "score"])
    durations = {stage["stage"]: stage["elapsed"] for stage in result["stages"]}

    assert result["errors"] == {}
    assert durations["acquire"] - durations["score"] >= 0.1


def test_streaming_interrupt_joins_active_work(monkeypatch):
    import _thread

    shutdown = threading.Event()
    completed = threading.Event()

    def stage(name, tracker, stop_event, workers, sources, enrichment_workers):
        threading.Event().wait(0.05)
        _thread.interrupt_main()
        assert stop_event.wait(2)
        shutdown.set()
        threading.Event().wait(0.05)
        tracker.mark_done(name, {"status": "interrupted"})
        completed.set()

    monkeypatch.setattr(runner, "_run_stage_streaming", stage)
    result = runner._run_streaming(["acquire"])

    assert shutdown.is_set()
    assert completed.is_set()
    assert result["errors"] == {"acquire": "interrupted"}
