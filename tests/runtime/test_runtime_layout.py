import os
from pathlib import Path

import pytest
from aptivi.runtime.config import paths as config_paths
from aptivi.runtime.config.environ import initialize_environment
from aptivi.runtime.config.paths import ensure_dirs


@pytest.fixture
def runtime_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Path:
    for key, name in {
        "APP_DIR": "",
        "DB_DIR": "db",
        "SETTINGS_DIR": "settings",
        "LOG_DIR": "logs",
        "CHROME_WORKER_DIR": "chrome-workers",
        "APPLY_WORKER_DIR": "apply-workers",
        "REVIEW_DIR": "reviews",
        "GMAIL_DIR": "gmail",
        "ENV_PATH": "settings/.env",
    }.items():
        monkeypatch.setattr(config_paths, key, tmp_path / name)

    return tmp_path


def test_ensure_dirs_does_not_create_optional_document_dirs(
    runtime_dir: Path,
) -> None:
    ensure_dirs()

    assert (runtime_dir / "db").is_dir()
    assert (runtime_dir / "settings").is_dir()
    assert not (runtime_dir / "tailored_resumes").exists()
    assert not (runtime_dir / "cover_letters").exists()


def test_initialize_environment_without_database_creation(
    runtime_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings_dir = runtime_dir / "settings"
    settings_dir.mkdir()
    monkeypatch.setattr(
        os,
        "environ",
        os.environ.copy(),
    )
    os.environ.pop("APTIVI_TEST_ENVIRONMENT", None)

    (
        settings_dir / ".env"
    ).write_text(
        "APTIVI_TEST_ENVIRONMENT=initialized\n",
        encoding="utf-8",
    )

    initialize_environment()
    initialize_environment()

    assert os.environ["APTIVI_TEST_ENVIRONMENT"] == "initialized"
    assert (runtime_dir / "db").is_dir()
    assert (runtime_dir / "logs").is_dir()

    assert not list(
        (runtime_dir / "db").iterdir()
    )


def test_memory_database_location(tmp_path):
    from aptivi.automation.learning.memory import Memory
    assert Memory(tmp_path).database == tmp_path / "db" / "memory.db"
