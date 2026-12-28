import signal
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from aptivi.domain.apply import control


def process(pid, running=True):
    return SimpleNamespace(
        pid=pid,
        poll=lambda: None if running else 0,
    )


def test_run_isolation_and_quota(monkeypatch):
    killed = []
    monkeypatch.setattr(control, "_kill_process_tree", killed.append)
    first, second = control.RunControl(), control.RunControl(poll_interval=5)

    assert first.register(
        0,
        process(10),
    )

    assert first.register(
        1,
        process(11),
    )

    assert first.register(
        2,
        process(12, False),
    )

    assert second.register(
        0,
        process(20),
    )
    assert first.stop_for_quota(0)
    assert killed == [11]
    assert (
        first.stop_event.is_set()
        and first.quota_exhausted.is_set()
    )

    assert (
        not second.stop_event.is_set()
        and not second.quota_exhausted.is_set()
    )
    assert second.poll_interval == 5
    assert not first.register(
        3,
        process(13),
    )
    assert not first.stop_for_quota(1)

    first.unregister(0)
    second.request_stop()
    assert killed == [11, 20]


def test_interrupt_does_not_stop_queue(monkeypatch):
    killed = []
    monkeypatch.setattr(control, "_kill_process_tree", killed.append)
    run = control.RunControl()
    assert run.register(
        0,
        process(10),
    )

    run.interrupt_active()

    assert killed == [10]
    assert not run.stop_event.is_set()
    run.unregister(0)

    assert run.register(
        0,
        process(11),
    )
    run.request_stop()

    assert killed == [10, 11]
    assert not run.register(
        1,
        process(12),
    )


def test_quota_transition_is_atomic(monkeypatch):
    monkeypatch.setattr(
        control,
        "_kill_process_tree",
        lambda pid: None,
    )
    run = control.RunControl()
    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(
            executor.map(
                run.stop_for_quota,
                range(16),
            ),
        )

    assert sum(results) == 1


def test_signal_handlers_restored():
    run = control.RunControl()
    original = {
        sig: signal.getsignal(sig)
        for sig in (
            signal.SIGINT,
            signal.SIGTERM,
        )
    }
    interrupt = lambda signum, frame: None
    with pytest.raises(RuntimeError):
        with run.signal_handlers(interrupt):
            assert signal.getsignal(signal.SIGINT) is interrupt
            raise RuntimeError("test exception")

    assert all(
        signal.getsignal(sig) == handler
        for sig, handler in original.items()
    )


def test_non_main_thread_does_not_install_handlers():
    run = control.RunControl()

    def worker():
        with run.signal_handlers(lambda *args: None):
            return True

    with ThreadPoolExecutor(max_workers=1) as executor:
        assert executor.submit(worker).result()


def test_interruption_state_is_scoped_to_registered_attempt(monkeypatch):
    monkeypatch.setattr(control, "_kill_process_tree", lambda pid: None)
    run = control.RunControl()
    run.register(0, process(10))
    run.interrupt_active()

    assert run.was_interrupted(0)
    assert not run.was_interrupted(1)
    assert not run.stop_event.is_set()

    run.unregister(0)
    run.register(0, process(11))

    assert not run.was_interrupted(0)
