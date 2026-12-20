from __future__ import annotations

import json
import os
import re
import stat
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TextIO


def private_directory(path: Path, *, exist_ok: bool = True) -> None:
    """Create or restrict a dedicated application directory, not its ancestors."""
    path.mkdir(parents=True, exist_ok=exist_ok, mode=0o700)

    if path.is_symlink() or not path.is_dir():
        raise OSError(
            f"Expected a private application directory: {path}",
        )

    if os.name == "posix":
        path.chmod(0o700)


def private_write_text(path: Path, text: str) -> None:
    """Atomically replace a sensitive file using a private temporary file."""
    # Do not chmod arbitrary ancestors of user-supplied paths.
    temporary = None

    try:
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            delete=False,
        ) as file:
            temporary = Path(file.name)

            if os.name == "posix":
                os.fchmod(
                    file.fileno(),
                    0o600,
                )
            file.write(text)
            file.flush()
            os.fsync(
                file.fileno(),
            )

        os.replace(temporary, path)

    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def private_append(path: Path, *, buffering: int = -1) -> TextIO:
    """Append to an owner-only regular file; refuse symlinks where supported."""

    if path.is_symlink():
        raise OSError(f"Refusing to append to a symlink: {path}")

    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(
        os,
        "O_NONBLOCK",
        0,
    )
    fd = os.open(path, flags, 0o600)

    try:
        info = os.fstat(fd)

        if (
            not stat.S_ISREG(info.st_mode)
            or (os.name == "posix" and info.st_nlink != 1)
        ):
            raise OSError(
                f"Expected a regular log file with a single link: {path}",
            )

        if os.name == "posix":
            os.fchmod(fd, 0o600)

        return os.fdopen(
            fd,
            "a",
            encoding="utf-8",
            buffering=buffering,
        )

    except BaseException:
        os.close(fd)
        raise


def known_secrets(profile: dict) -> tuple[str, ...]:
    """Collect known reusable credentials, not all personal information."""
    values = [profile.get("portal_credentials", {}).get("password")]
    values.extend(
        os.environ.get(key)
        for key in (
            "GEMINI_API_KEY",
            "OPENAI_API_KEY",
            "LLM_API_KEY",
            "CAPSOLVER_API_KEY",
            "ANTHROPIC_API_KEY",
        )
    )

    return tuple(
        dict.fromkeys(value for value in values if isinstance(
            value,
            str,
        ) and value),
    )


def redact_secrets(text: str, secrets: Iterable[str]) -> str:
    """Redact exact known secrets, including common JSON-escaped variants."""
    variants = {
        variant
        for secret in secrets
        if secret
        for variant in (
            secret,
            json.dumps(secret)[1:-1],
            json.dumps(secret, ensure_ascii=False)[1:-1],
        )
        if variant
    }

    if not variants:
        return text

    pattern = re.compile(
        "|".join(
            re.escape(value)
            for value in sorted(
                variants,
                key=len,
                reverse=True,
            )
        ),
    )

    return pattern.sub("[REDACTED]", text)


class _RedactedWriter:
    def __init__(self, file: TextIO, secrets: tuple[str, ...]):
        self._file = file
        self._secrets = secrets

    def write(self, text: str) -> int:
        return self._file.write(
            redact_secrets(text, self._secrets),
        )

    def flush(self) -> None:
        self._file.flush()


@contextmanager
def redacted_log(
    path: Path,
    secrets: Iterable[str],
    *,
    buffering: int = -1,
) -> Iterator[_RedactedWriter]:
    """Redact known credential values at the application log write boundary."""
    with private_append(path, buffering=buffering) as file:
        yield _RedactedWriter(
            file,
            tuple(secrets),
        )
