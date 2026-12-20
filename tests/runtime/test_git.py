import json
import subprocess
from importlib.metadata import PackageNotFoundError
from types import SimpleNamespace

import pytest
from aptivi.runtime.infrastructure import git

COMMIT = "a" * 40


def metadata(monkeypatch, data):
    def distribution(name):
        assert name == "aptivi-laboratoire"

        return SimpleNamespace(read_text=lambda filename: data)

    monkeypatch.setattr(git, "distribution", distribution)


@pytest.mark.parametrize(
    "data, expected",
    [
        (
            json.dumps({
                "vcs_info": {
                    "vcs": "git",
                    "commit_id": COMMIT,
                },
            }),
            COMMIT,
        ),
        (
            json.dumps({
                "vcs_info": {
                    "vcs": "git",
                    "commit_id": "B" * 64,
                },
            }),
            "b" * 64,
        ),
        (
            json.dumps({
                "vcs_info": {
                    "vcs": "git",
                    "commit_id": "main",
                },
            }),
            None,
        ),
        (
            json.dumps({
                "vcs_info": {
                    "vcs": "svn",
                    "commit_id": COMMIT,
                },
            }),
            None,
        ),
        (json.dumps({"dir_info": {"editable": True}}), None),
        (json.dumps({"vcs_info": []}), None),
        ("[]", None),
        ("not JSON", None),
        (None, None),
    ],
)
def test_installed_commit(monkeypatch, data, expected):
    metadata(monkeypatch, data)
    assert git.installed_git_commit() == expected


def test_missing_distribution(monkeypatch):
    def missing(name):
        raise PackageNotFoundError(name)

    monkeypatch.setattr(git, "distribution", missing)
    assert git.installed_git_commit() is None


def test_checkout_version(tmp_path):
    def run_git(*args):
        return subprocess.run(
            ["git", *args],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    run_git("init")
    run_git("config", "user.email", "test@example.invalid")
    run_git("config", "user.name", "Test")
    source = tmp_path / "source.py"
    source.write_text("pass\n", encoding="utf-8")

    run_git("add", "source.py")
    run_git("commit", "-m", "initial")
    commit = run_git("rev-parse", "HEAD")
    assert git.checkout_git_version(tmp_path) == commit

    source.write_text("# changed\n", encoding="utf-8")
    assert (
        git.checkout_git_version(tmp_path)
        == f"{commit}-dirty"
    )
    run_git("restore", "source.py")
    (tmp_path / "new.py").touch()

    assert (
        git.checkout_git_version(tmp_path)
        == f"{commit}-dirty"
    )


def test_source_checkout_precedes_metadata(monkeypatch, tmp_path):
    source = (
        (
            tmp_path / "aptivi" / "runtime"
            / "infrastructure"
        )
        / "git.py"
    )

    monkeypatch.setattr(
        git,
        "__file__",
        str(source),
    )

    monkeypatch.setattr(
        git,
        "installed_git_commit",
        lambda: COMMIT,
    )

    assert git.git_version() == COMMIT
    # A Git worktree has a .git file rather than a directory.
    (tmp_path / ".git").touch()
    monkeypatch.setattr(
        git,
        "checkout_git_version",
        lambda root: "b" * 40,
    )

    assert git.git_version() == "b" * 40
    monkeypatch.setattr(
        git,
        "checkout_git_version",
        lambda root: None,
    )

    assert git.git_version() is None
