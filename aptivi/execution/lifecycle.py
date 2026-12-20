from __future__ import annotations

import errno
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from aptivi.runtime.security import private_append


class RunAlreadyActiveError(RuntimeError):
    """Another application runner owns this runtime directory."""


@contextmanager
def application_run_lock(app_dir: Path) -> Iterator[None]:
    """Hold an OS advisory lock until exit, including on process death."""
    # Keep the inode: unlinking an advisory lock can split ownership.
    with private_append(app_dir / ".apply.lock") as lock:
        lock.seek(0)

        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(
                    lock.fileno(),
                    msvcrt.LK_NBLCK,
                    1,
                )

            else:
                import fcntl

                fcntl.flock(
                    lock.fileno(),
                    fcntl.LOCK_EX | fcntl.LOCK_NB,
                )

        except OSError as exc:
            if exc.errno not in {
                errno.EACCES,
                errno.EAGAIN,
                errno.EDEADLK,
            }:
                raise

            raise RunAlreadyActiveError(
                "Another application run is active for this runtime "
                "directory. Stop it before starting another."
            ) from None

        yield
