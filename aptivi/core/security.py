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


def ensure_private_directory(
    path: Path,
    *,
    exist_ok: bool = True,
) -> None:
    path.mkdir(parents=True, exist_ok=exist_ok, mode=0o700)

    if path.is_symlink() or not path.is_dir():
        raise OSError(f"Expected a private application directory: {path}")

    if os.name == "posix":
        path.chmod(0o700)


def write_private_text_file(path: Path, text: str) -> None:
    """Atomically create or replace a private text file."""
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
                os.fchmod(file.fileno(), 0o600)

            file.write(text)
            file.flush()
            os.fsync(file.fileno())

        os.replace(temporary, path)

    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def open_private_append_stream(path: Path, *, buffering: int = -1) -> TextIO:
    if buffering == 0:
        raise ValueError("Unbuffered text I/O is not supported.")

    if path.is_symlink():
        raise OSError(f"Refusing to append to a symlink: {path}")

    # Prevent symlink traversal at opening and avoid blocking on FIFOs
    # before the file type can be validated.
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_APPEND
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    fd = os.open(path, flags, 0o600)

    try:
        # Validate the opened inode before modifying its permissions.
        # Reject hard links to avoid altering another file's permissions.
        info = os.fstat(fd)

        if (
            not stat.S_ISREG(info.st_mode)
            or (os.name == "posix" and info.st_nlink != 1)
        ):
            raise OSError(
                f"Expected a regular file with a single link: {path}",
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


class SecretRedactor:
    def __init__(self, secrets: Iterable[str]) -> None:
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

        self._pattern = (
            re.compile("|".join(
                re.escape(value)
                for value in sorted(variants, key=len, reverse=True)
            ))
            if variants
            else None
        )

    def redact(self, text: str) -> str:
        if self._pattern is None:
            return text

        return self._pattern.sub("[REDACTED]", text)

    @classmethod
    def from_runtime(cls, profile: dict) -> SecretRedactor:
        # known credentials from the profile and .env
        values = [
            profile.get("portal_credentials", {}).get("password"),
            *(
                value for key, value
                in os.environ.items()
                if key.endswith("_KEY")
            ),
        ]

        return cls(
            value
            for value in values
            if isinstance(value, str) and value
        )


class _RedactingWriter:
    def __init__(self, file: TextIO, redactor: SecretRedactor) -> None:
        self._file = file
        self._redactor = redactor

    def write(self, text: str) -> int:
        return self._file.write(
            self._redactor.redact(text)
        )

    def flush(self) -> None:
        self._file.flush()


@contextmanager
def open_redacted_log(
    path: Path,
    secrets: Iterable[str],
    *,
    buffering: int = -1,
) -> Iterator[_RedactingWriter]:
    redactor = SecretRedactor(secrets)

    with open_private_append_stream(
        path,
        buffering=buffering,
    ) as file:
        yield _RedactingWriter(file, redactor)
