from __future__ import annotations

import logging
import sys
import time
from collections.abc import Callable, Iterator
from queue import Empty, Full, Queue
from subprocess import Popen, TimeoutExpired
from threading import Event, Lock, Thread
from typing import TextIO

from aptivi.runtime.infrastructure.processes import _kill_process_tree

logger = logging.getLogger(__name__)
_POLL = .25


def elapsed_clock() -> float:
    """Return elapsed seconds, including system suspension."""

    if sys.platform == "darwin":
        return time.clock_gettime(time.CLOCK_MONOTONIC_RAW)

    if hasattr(time, "CLOCK_BOOTTIME"):
        return time.clock_gettime(time.CLOCK_BOOTTIME)

    if sys.platform == "win32":
        # CPython uses QueryPerformanceCounter on Windows.
        return time.monotonic()

    # Other platforms have no guaranteed suspend-aware monotonic clock.
    return time.time()


class ExecutionDeadlineExceeded(TimeoutError):
    """An execution constraint was exceeded."""


class ExecutionWatchdog:
    """Monitor agent execution independently of blocking pipe I/O."""

    def __init__(
        self,
        process: Popen,
        *,
        absolute_timeout: float,
        inactivity_timeout: float,
        tool_timeout: float,
        worker_id: int,
        clock: Callable[[], float] = elapsed_clock,
    ) -> None:
        self.process = process
        self.absolute_timeout = absolute_timeout
        self.inactivity_timeout = inactivity_timeout
        self.tool_timeout = tool_timeout
        self.worker_id = worker_id

        self.clock = clock
        self.started_at = self.last_progress = clock()
        self.pending: dict[str, tuple[str, float]] = {}
        self.reason: str | None = None
        self._lock = Lock()
        self._stop = Event()
        self._reader_stop = Event()
        self._reader: Thread | None = None
        self._monitor = Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._monitor.start()

    def _check(self) -> str | None:
        with self._lock:
            if self.reason is not None or self._stop.is_set():
                return self.reason

            now = self.clock()
            elapsed = now - self.started_at
            idle = now - self.last_progress
            overdue = next((
                name
                for name, started in self.pending.values()
                if now - started >= self.tool_timeout
            ), None)

            if elapsed >= self.absolute_timeout:
                self.reason = "execution_timeout"

            elif overdue is not None:
                self.reason = "tool_timeout"

            elif idle >= self.inactivity_timeout:
                self.reason = "inactivity_timeout"

            reason = self.reason

        if reason is not None:
            # Do not wait for stdout EOF before terminating the agent.
            if self.process.poll() is None:
                _kill_process_tree(self.process.pid)

            logger.warning(
                "Agent deadline exceeded: %s; elapsed=%.1fs; "
                "inactivity=%.1fs; overdue_tool=%s",
                reason,
                elapsed,
                idle,
                overdue or "none",
                extra={"worker_id": self.worker_id},
            )

        return reason

    def _run(self) -> None:
        while not self._stop.wait(_POLL):
            if self._check() is not None:
                return

    def check(self) -> None:
        if reason := self._check():
            raise ExecutionDeadlineExceeded(reason)

    def progress(self) -> None:
        self.check()
        with self._lock:
            self.last_progress = self.clock()

    def tool(
        self,
        call_id: str,
        name: str,
        *,
        started: bool,
    ) -> str | None:
        self.check()
        with self._lock:
            now = self.clock()

            if started:
                # Duplicate start events must not extend a tool deadline.
                if call_id in self.pending:
                    return None

                self.pending[call_id] = (name, now)
                self.last_progress = now

                return f"{name}: started"

            previous = self.pending.pop(call_id, None)

            if previous is None:
                return None

            self.last_progress = now
            name, begin = previous

            return f"{name}: finished ({now - begin:.2f}s)"

    def lines(self, source: TextIO) -> Iterator[str]:
        """Consume output without depending on the producer closing its pipe."""
        queue: Queue[str | Exception | None] = Queue(maxsize=128)

        def put(value: str | Exception | None) -> None:
            while not self._reader_stop.is_set():
                try:
                    queue.put(value, timeout=_POLL)

                    return

                except Full:
                    continue

        def read() -> None:
            try:
                with source:
                    for line in source:
                        if self._reader_stop.is_set():
                            return

                        put(line)

            except Exception as exc:
                put(exc)

            finally:
                put(None)

        self._reader = Thread(target=read, daemon=True)
        self._reader.start()

        try:
            while True:
                self.check()

                try:
                    value = queue.get(timeout=_POLL)

                except Empty:
                    continue

                self.check()

                if value is None:
                    return

                if isinstance(value, Exception):
                    raise value

                yield value

        finally:
            self._reader_stop.set()

    def wait(self) -> None:
        while True:
            self.check()

            try:
                self.process.wait(timeout=_POLL)

            except TimeoutExpired:
                continue

            self.check()

            return

    def stop(self) -> None:
        self._stop.set()
        self._reader_stop.set()

        if self._monitor.ident is not None:
            self._monitor.join()

    def join_reader(self) -> None:
        if self._reader is not None:
            self._reader.join(timeout=1)

            if self._reader.is_alive():
                # An escaped descendant may retain stdout. Never block the
                # application queue waiting for an unowned process.
                logger.warning(
                    "Agent output pipe did not close after cleanup",
                    extra={"worker_id": self.worker_id},
                )
