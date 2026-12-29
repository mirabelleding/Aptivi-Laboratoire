import logging
import os
import re
import shutil
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import TextIO

from aptivi.config import loaders as config_loaders
from aptivi.config import paths as config_paths
from aptivi.runtime.security import (
    known_secrets,
    private_append,
    ensure_private_directory,
    redact_secrets,
)

logger = logging.getLogger(__name__)


def archive_review(
    worker_dir: Path,
    worker_id: int,
    job: dict,
) -> None:
    source = next(
        worker_dir.rglob("review.png"),
        None,
    )

    if source is None or source.is_symlink() or not source.is_file():
        return

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    title = re.sub(r"[^\w-]+", "_", job["title"])[:60]
    company = re.sub(
        r"[^\w-]+",
        "_",
        job.get("site") or "unknown",
    )[:40]
    filename = f"{timestamp}_w{worker_id}_{company}_{title}.png"

    ensure_private_directory(config_paths.REVIEW_DIR)

    if os.name == "posix":
        source.chmod(0o600)

    destination = config_paths.REVIEW_DIR / filename
    shutil.move(source, destination)
    logger.info("Review saved: %s", destination)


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
