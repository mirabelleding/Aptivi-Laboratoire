from __future__ import annotations

import signal
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from subprocess import Popen

from aptivi.config import settings as config_settings
from aptivi.runtime.processes import _kill_process_tree


@dataclass
class RunControl:
    """Share execution state between workers belonging to a single run."""

    poll_interval: int = field(
        default_factory=lambda: config_settings.DEFAULTS["poll_interval"],
    )
    stop_event: threading.Event = field(
        default_factory=threading.Event,
        init=False,
    )

    quota_exhausted: threading.Event = field(
        default_factory=threading.Event,
        init=False,
    )

    _processes: dict[int, Popen] = field(
        default_factory=dict,
        init=False,
        repr=False,
    )
    _interrupted: set[int] = field(default_factory=set, init=False, repr=False)

    # The main thread may receive a signal while it is inside a control method.
    _lock: threading.RLock = field(
        default_factory=threading.RLock,
        init=False,
        repr=False,
    )

    def register(self, worker_id: int, process: Popen) -> bool:
        """Register a spawned process unless the run is already stopping.

        The caller owns cleanup of a process whose registration is rejected.
        """
        with self._lock:
            if self.stop_event.is_set():
                return False

            self._interrupted.discard(worker_id)
            self._processes[worker_id] = process

            return True

    def unregister(self, worker_id: int) -> None:
        with self._lock:
            self._processes.pop(worker_id, None)
            self._interrupted.discard(worker_id)

    def was_interrupted(self, worker_id: int) -> bool:
        with self._lock:
            return worker_id in self._interrupted

    @staticmethod
    def _terminate(processes: tuple[Popen, ...]) -> None:
        for process in processes:
            if process.poll() is None:
                _kill_process_tree(process.pid)

    def interrupt_active(self) -> None:
        """Interrupt current agent processes without stopping the queue."""
        with self._lock:
            self._interrupted.update(self._processes)
            processes = tuple(self._processes.values())

        self._terminate(processes)

    def request_stop(self) -> None:
        """Stop further acquisition and interrupt registered agent processes."""
        with self._lock:
            self.stop_event.set()
            self._interrupted.update(self._processes)
            processes = tuple(self._processes.values())

        self._terminate(processes)

    def stop_for_quota(self, worker_id: int) -> bool:
        """Stop the run once; the reporting worker handles its own cleanup."""
        with self._lock:
            if self.quota_exhausted.is_set():
                return False

            self.quota_exhausted.set()
            self.stop_event.set()
            peers = tuple(
                process
                for wid, process in self._processes.items()
                if wid != worker_id
            )

        self._terminate(peers)

        return True

    @contextmanager
    def signal_handlers(self, interrupt: Callable) -> Iterator[None]:
        """Install handlers only during main-thread execution and restore them."""

        if threading.current_thread() is not threading.main_thread():
            yield

            return

        def terminate(signum, frame):
            self.request_stop()
            raise SystemExit(128 + signum)

        previous = {}

        try:
            for signum, handler in (
                (signal.SIGINT, interrupt),
                (signal.SIGTERM, terminate),
            ):
                previous[signum] = signal.getsignal(signum)
                signal.signal(signum, handler)
            yield

        finally:
            for signum, handler in previous.items():
                signal.signal(signum, handler)
