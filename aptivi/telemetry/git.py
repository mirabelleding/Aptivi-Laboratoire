from __future__ import annotations

import json
import re
import subprocess
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

_DISTRIBUTION = "aptivi-laboratoire"
_COMMIT = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", re.IGNORECASE)


def _valid_commit(value: object) -> str | None:
    if isinstance(value, str) and _COMMIT.fullmatch(value):
        return value.lower()

    return None


def installed_git_commit() -> str | None:
    """Read PEP 610 VCS metadata for a direct Git installation."""

    try:
        raw = distribution(_DISTRIBUTION).read_text("direct_url.json")
        data = json.loads(raw) if raw else None
        vcs = data.get("vcs_info") if isinstance(data, dict) else None

        if isinstance(vcs, dict) and vcs.get("vcs") == "git":
            return _valid_commit(
                vcs.get("commit_id"),
            )

    except (PackageNotFoundError, OSError, ValueError):
        pass

    return None


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
        timeout=3,
    ).stdout.strip()


def checkout_git_version(root: Path) -> str | None:
    """Return a full checkout commit and a dirty marker, if applicable."""

    if not (root / ".git").exists():
        return None

    try:
        commit = _valid_commit(
            _git(root, "rev-parse", "HEAD"),
        )

        if commit is None:
            return None

        dirty = _git(
            root,
            "status",
            "--porcelain",
            "--untracked-files=normal",
        )

        return f"{commit}-dirty" if dirty else commit

    except (OSError, subprocess.SubprocessError):
        return None


def git_version() -> str | None:
    """Prefer a source checkout; otherwise resolve installed VCS provenance.

    A failed checkout lookup must not be replaced by potentially stale metadata
    from a different installation. Plain wheels may not record a Git revision.
    """
    from aptivi.core.context import PACKAGE_DIR

    root = PACKAGE_DIR.parent

    if (root / ".git").exists():
        return checkout_git_version(root)

    return installed_git_commit()
