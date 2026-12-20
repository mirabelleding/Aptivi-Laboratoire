import logging
import os
import subprocess
import sys

import pytest
from aptivi.automation.apply.execution.lifecycle import (
    RunAlreadyActiveError,
    application_run_lock,
    initialize_worker_logs,
    run_logging,
)
from aptivi.runtime.config import loaders as config_loaders
from aptivi.runtime.config import paths as config_paths


def test_lock_rejects_other_process_and_releases(tmp_path):
    command = [
        sys.executable,
        "-c",
        "import sys; from pathlib import Path; "
        "from aptivi.automation.apply.execution.lifecycle "
        "import application_run_lock; "
        "lock = application_run_lock(Path(sys.argv[1])); "
        "lock.__enter__(); lock.__exit__(None, None, None)",
        str(tmp_path),
    ]

    with application_run_lock(tmp_path):
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
        )

        assert result.returncode != 0
        assert "RunAlreadyActiveError" in result.stderr

    result = subprocess.run(command, capture_output=True, text=True)

    assert result.returncode == 0, result.stderr
    assert (tmp_path / ".apply.lock").exists()


def test_lock_releases_on_exception(tmp_path):
    with pytest.raises(RuntimeError, match="failure"):
        with application_run_lock(tmp_path):
            raise RuntimeError("failure")

    with application_run_lock(tmp_path):
        pass


def test_run_logs_survive_empty_queue_and_redact(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(
        config_loaders,
        "load_profile",
        lambda: {
            "portal_credentials": {"password": "test-password-123"},
        },
    )
    monkeypatch.setenv("OPENAI_API_KEY", "test-api-key-456")
    package_logger = logging.getLogger("aptivi")
    original_handlers = list(package_logger.handlers)
    original_level = package_logger.level

    worker = logging.LoggerAdapter(
        logging.getLogger("aptivi.test.worker"),
        {"worker_id": 0},
    )

    with run_logging(tmp_path):
        initialize_worker_logs(tmp_path, 2)
        worker.info("Queue empty")

        try:
            raise ValueError("test-password-123 test-api-key-456")

        except ValueError:
            worker.exception("Launcher failed")

    pipeline = (tmp_path / "pipeline.log").read_text()
    transcript = (tmp_path / "worker-0.log").read_text()
    idle = (tmp_path / "worker-1.log").read_text()

    for text in (pipeline, transcript):
        assert "Queue empty" in text
        assert "Launcher failed" in text
        assert "ValueError" in text
        assert "[REDACTED]" in text

        assert "test-password-123" not in text
        assert "test-api-key-456" not in text

    assert "initialized" in idle
    assert "Launcher failed" not in idle
    assert "Application run ended" in pipeline
    assert package_logger.handlers == original_handlers
    assert package_logger.level == original_level

    if os.name == "posix":
        for path in tmp_path.glob("*.log"):
            assert path.stat().st_mode & 0o777 == 0o600


def test_early_exception_persisted(tmp_path, monkeypatch):
    monkeypatch.setattr(config_loaders, "load_profile", lambda: {})

    with pytest.raises(ValueError, match="startup"):
        with run_logging(tmp_path):
            raise ValueError("startup failure")

    text = (tmp_path / "pipeline.log").read_text()

    assert "Application run failed" in text
    assert "ValueError: startup failure" in text
    assert "Application run ended" in text


def test_runner_rejects_second_run_before_creating_logs(
    tmp_path,
    monkeypatch,
):
    from aptivi.automation.apply.execution import runner

    monkeypatch.setattr(config_paths, "APP_DIR", tmp_path)
    monkeypatch.setattr(config_paths, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(
        config_paths,
        "ensure_dirs",
        lambda: config_paths.LOG_DIR.mkdir(exist_ok=True),
    )
    monkeypatch.setattr(config_loaders, "load_profile", lambda: {})
    calls = []

    monkeypatch.setattr(runner, "_run", lambda *a, **k: calls.append(1))

    with application_run_lock(tmp_path):
        with pytest.raises(
            SystemExit,
            match="Another application run",
        ):
            runner.main()

    assert not list(config_paths.LOG_DIR.iterdir())
    assert not calls
    runner.main()

    assert calls == [1]

    assert len(
        list(config_paths.LOG_DIR.glob("*/pipeline.log")),
    ) == 1


def test_empty_worker_writes_diagnostics(tmp_path, monkeypatch):
    from aptivi.automation.apply.execution import worker

    monkeypatch.setattr(config_loaders, "load_profile", lambda: {})
    monkeypatch.setattr(worker, "acquire_job", lambda **kwargs: None)

    class Dashboard:
        def update_state(self, *args, **kwargs):
            pass

        def add_event(self, *args, **kwargs):
            pass

    with run_logging(tmp_path):
        initialize_worker_logs(tmp_path, 1)
        assert worker.worker_loop(
            dashboard=Dashboard(),
            browser_manager=object(),
            log_dir=tmp_path,
        ) == (0, 0)

    assert "Queue empty" in (tmp_path / "worker-0.log").read_text()


def test_acquisition_failure_is_logged(tmp_path, monkeypatch):
    from aptivi.automation.apply.execution import worker

    monkeypatch.setattr(config_loaders, "load_profile", lambda: {})

    def fail(**kwargs):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(worker, "acquire_job", fail)

    class Dashboard:
        def update_state(self, *args, **kwargs):
            pass

    with pytest.raises(RuntimeError, match="database unavailable"):
        with run_logging(tmp_path):
            initialize_worker_logs(tmp_path, 1)
            worker.worker_loop(
                dashboard=Dashboard(),
                browser_manager=object(),
                log_dir=tmp_path,
            )

    text = (tmp_path / "worker-0.log").read_text()

    assert "Vacancy acquisition failed" in text
    assert "RuntimeError: database unavailable" in text
