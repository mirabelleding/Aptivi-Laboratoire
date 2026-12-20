from __future__ import annotations

import errno
import logging
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TextIO

from aptivi.runtime.config import loaders as config_loaders
from aptivi.runtime.infrastructure.security import (
    known_secrets,
    private_append,
    redact_secrets,
)

logger = logging.getLogger(__name__)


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


def initialize_worker_logs(log_dir: Path, workers: int) -> None:
    for worker_id in range(workers):
        with private_append(
            log_dir / f"worker-{worker_id}.log",
            buffering=1,
        ) as stream:
            stream.write(f"Worker {worker_id} initialized.\n")


class _RunLogHandler(logging.Handler):
    """Persist application diagnostics without changing terminal handlers."""

    def __init__(
        self,
        stream: TextIO,
        log_dir: Path,
        secrets: tuple[str, ...],
    ) -> None:
        super().__init__(logging.INFO)
        self.stream = stream
        self.log_dir = log_dir
        self.secrets = secrets
        self.reported_error = False

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = redact_secrets(
                self.format(record),
                self.secrets,
            )
            worker_id = getattr(record, "worker_id", None)
            routed = type(worker_id) is int and worker_id >= 0
            message = f"[W{worker_id}] {message}" if routed else message
            self.stream.write(message + "\n")

            self.stream.flush()

            if routed:
                with private_append(
                    self.log_dir / f"worker-{worker_id}.log",
                    buffering=1,
                ) as stream:
                    stream.write(message + "\n")

        except Exception:
            # logging.handleError can expose the original unredacted record.
            if not self.reported_error:
                self.reported_error = True
                print(
                    "Could not write application diagnostics; "
                    "check the log directory and available disk space.",
                    file=sys.stderr,
                )


@contextmanager
def run_logging(log_dir: Path) -> Iterator[None]:
    """Attach a redacted diagnostic sink for this runner's lifetime."""
    with private_append(
        log_dir / "pipeline.log",
        buffering=1,
    ) as stream:
        # The CLI validates the profile before execution. Do not make an
        # additional profile validation failure a prerequisite for logging.
        try:
            secrets = known_secrets(
                config_loaders.load_profile(),
            )

        except Exception:
            secrets = known_secrets({})

        handler = _RunLogHandler(stream, log_dir, secrets)
        handler.setFormatter(
            logging.Formatter(
                "%(asctime)s %(levelname)s %(name)s: %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            ),
        )
        package_logger = logging.getLogger("aptivi")
        previous_level = package_logger.level
        package_logger.addHandler(handler)

        package_logger.setLevel(logging.INFO)

        try:
            logger.info(
                "Application run initialized (PID %d)",
                os.getpid(),
            )
            yield

        except SystemExit as exc:
            logger.info(
                "Application run exited with code %s",
                exc.code,
            )
            raise

        except KeyboardInterrupt:
            logger.info("Application run interrupted")
            raise

        except Exception:
            logger.exception("Application run failed")
            raise

        finally:
            logger.info("Application run ended")
            package_logger.removeHandler(handler)
            package_logger.setLevel(previous_level)
            handler.close()
