import json
import os
import subprocess
import sys
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from aptivi.automation.ai.agents.events.claude import ClaudeParser
from aptivi.automation.ai.agents.events.codex import CodexParser
from aptivi.automation.ai.agents.events.models import (
    ProgressEvent,
    ToolEvent,
    ToolLifecycleEvent,
)
from aptivi.automation.apply.execution import session
from aptivi.automation.apply.execution import watchdog as module
from aptivi.automation.apply.execution.watchdog import (
    ExecutionDeadlineExceeded,
    ExecutionWatchdog,
)
from aptivi.automation.apply.outcomes import classify_result
from aptivi.runtime.config import settings as config_settings


@pytest.fixture
def fake_watchdog(monkeypatch):
    now = [0.]
    process = Mock(pid=1234, poll=lambda: None)
    terminate = Mock()
    monkeypatch.setattr(module, "_kill_process_tree", terminate)

    watchdog = ExecutionWatchdog(
        process,
        absolute_timeout=600,
        inactivity_timeout=120,
        tool_timeout=90,
        worker_id=0,
        clock=lambda: now[0],
    )

    return watchdog, now, terminate


@pytest.mark.parametrize(
    ("elapsed", "tool", "reason"),
    [
        (120., False, "inactivity_timeout"),
        (90., True, "tool_timeout"),
        (600., True, "execution_timeout"),
        (600., False, "execution_timeout"),
    ],
)
def test_deadlines(fake_watchdog, elapsed, tool, reason):
    watchdog, now, terminate = fake_watchdog

    if tool:
        watchdog.tool("1", "playwright/snapshot", started=True)

    # Simulate a suspend-aware clock advancing while the agent is idle.
    now[0] = elapsed
    with pytest.raises(ExecutionDeadlineExceeded, match=reason):
        watchdog.check()

    with pytest.raises(ExecutionDeadlineExceeded, match=reason):
        watchdog.progress()

    terminate.assert_called_once_with(1234)
    assert classify_result(f"needs_review:{reason}") == (
        "needs_review",
        reason,
    )


def test_progress_does_not_extend_absolute_deadline(fake_watchdog):
    watchdog, now, _ = fake_watchdog

    for second in range(100, 600, 100):
        now[0] = second
        watchdog.progress()

    now[0] = 600.
    with pytest.raises(
        ExecutionDeadlineExceeded,
        match="execution_timeout",
    ):
        watchdog.check()


def test_duplicate_start_does_not_extend_deadline(fake_watchdog):
    watchdog, now, _ = fake_watchdog
    watchdog.tool("1", "playwright/snapshot", started=True)
    now[0] = 40.
    assert watchdog.tool(
        "1",
        "playwright/snapshot",
        started=True,
    ) is None

    now[0] = 90.

    with pytest.raises(
        ExecutionDeadlineExceeded,
        match="tool_timeout",
    ):
        watchdog.check()


def test_overlapping_calls_and_completion(fake_watchdog):
    watchdog, now, _ = fake_watchdog
    assert watchdog.tool("a", "first", started=True) == "first: started"
    now[0] = 40.
    watchdog.tool("b", "second", started=True)
    now[0] = 80.

    assert watchdog.tool("a", "", started=False) == "first: finished (80.00s)"
    now[0] = 110.
    watchdog.progress()
    now[0] = 130.

    with pytest.raises(
        ExecutionDeadlineExceeded,
        match="tool_timeout",
    ):
        watchdog.check()


def test_completed_calls_do_not_time_out(fake_watchdog):
    watchdog, now, _ = fake_watchdog
    watchdog.tool("1", "first", started=True)
    now[0] = 60.
    watchdog.tool("1", "", started=False)
    now[0] = 150.

    watchdog.check()
    assert not watchdog.pending
    now[0] = 180.

    with pytest.raises(
        ExecutionDeadlineExceeded,
        match="inactivity_timeout",
    ):
        watchdog.check()


@pytest.mark.parametrize(
    "code",
    [
        "import time; time.sleep(30)",
        "import time; print('partial', end='', flush=True); time.sleep(30)",
    ],
)
def test_silent_or_partial_output_cannot_block_worker(code):
    process = subprocess.Popen(
        [sys.executable, "-u", "-c", code],
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=sys.platform != "win32",
    )

    watchdog = ExecutionWatchdog(
        process,
        absolute_timeout=5,
        inactivity_timeout=.4,
        tool_timeout=2,
        worker_id=0,
    )
    started = time.monotonic()
    watchdog.start()

    try:
        with pytest.raises(
            ExecutionDeadlineExceeded,
            match="inactivity_timeout",
        ):
            list(watchdog.lines(process.stdout))

        assert time.monotonic() - started < 5
        process.wait(timeout=5)

    finally:
        watchdog.stop()

        if process.poll() is None:
            module._kill_process_tree(process.pid)
            process.wait(timeout=5)

        watchdog.join_reader()

    assert process.stdout.closed


def test_normal_eof_preserves_output():
    process = subprocess.Popen(
        [sys.executable, "-u", "-c", "print('finished')"],
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=sys.platform != "win32",
    )

    watchdog = ExecutionWatchdog(
        process,
        absolute_timeout=10,
        inactivity_timeout=5,
        tool_timeout=2,
        worker_id=0,
    )
    watchdog.start()

    try:
        assert list(watchdog.lines(process.stdout)) == ["finished\n"]
        watchdog.wait()

        assert watchdog.reason is None
        assert process.returncode == 0

    finally:
        watchdog.stop()

        if process.poll() is None:
            module._kill_process_tree(process.pid)
            process.wait(timeout=5)

        watchdog.join_reader()


def test_codex_lifecycle_and_tool_accounting():
    parser = CodexParser()
    item = {
        "id": "item_1",
        "type": "mcp_tool_call",
        "server": "playwright",
        "tool": "browser_snapshot",
    }

    started = list(
        parser.parse({
            "type": "item.started",
            "item": item,
        }),
    )

    completed = list(
        parser.parse({
            "type": "item.completed",
            "item": item | {"status": "completed"},
        }),
    )

    assert started == [
        ToolLifecycleEvent(
            "item_1",
            "playwright/browser_snapshot",
            started=True,
        ),
    ]

    assert completed[0] == ToolLifecycleEvent(
        "item_1",
        "playwright/browser_snapshot",
        started=False,
    )
    assert isinstance(completed[1], ToolEvent)
    assert completed[1].mcp_calls == 1
    assert list(
        parser.parse({
            "type": "item.completed",
            "item": {"type": "reasoning"},
        }),
    ) == [ProgressEvent()]


def test_claude_lifecycle_and_tool_accounting():
    parser = ClaudeParser()
    started = list(
        parser.parse({
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "tool-1",
                        "name": "mcp__playwright__browser_snapshot",
                        "input": {},
                    },
                ],
            },
        }),
    )

    completed = list(
        parser.parse({
            "type": "user",
            "message": {
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "tool-1",
                    },
                ],
            },
        }),
    )

    assert isinstance(started[0], ToolEvent)
    assert started[0].mcp_calls == 1
    assert started[1] == ToolLifecycleEvent(
        "tool-1",
        "mcp__playwright__browser_snapshot",
        started=True,
    )

    assert completed == [
        ToolLifecycleEvent("tool-1", "", started=False),
        ProgressEvent(),
    ]


@pytest.mark.parametrize(
    ("reason", "limits"),
    [
        ("inactivity_timeout", (5., .4, 2.)),
        ("tool_timeout", (5., 2., .4)),
        ("execution_timeout", (.4, 2., 2.)),
    ],
)
def test_session_returns_review_on_timeout(
    tmp_path,
    monkeypatch,
    caplog,
    reason,
    limits,
):
    item = {
        "id": "item_1",
        "type": "mcp_tool_call",
        "server": "playwright",
        "tool": "browser_click",
    }

    message = json.dumps({
        "type": "item.started",
        "item": item,
    })
    code = f"import time; print({message!r}, flush=True); time.sleep(30)"
    prepared = session.PreparedSession(
        worker_dir=tmp_path,
        profile={},
        secrets=(),
        agent_prompt="test",
        backend=SimpleNamespace(name="codex"),
        env=os.environ.copy(),
        cmd=[sys.executable, "-u", "-c", code],
        last_message_path=None,
        worker_log=tmp_path / "worker-0.log",
        log_header="Test session\n",
    )

    monkeypatch.setattr(
        session,
        "_prepare_session",
        lambda *a: prepared,
    )
    finish = Mock()
    reflection = Mock()
    monkeypatch.setattr(session.telemetry, "finish_execution", finish)

    monkeypatch.setattr(
        session,
        "record_agent_reflection",
        reflection,
    )

    for key, value in zip(
        (
            "apply_timeout",
            "inactivity_timeout",
            "tool_timeout",
        ),
        limits,
    ):
        monkeypatch.setitem(config_settings.DEFAULTS, key, value)

    result, _ = session.run_job(
        {},
        0,
        dashboard=Mock(),
        dry_run=True,
    )

    assert result == f"needs_review:{reason}"
    assert "submission_uncertain=True" in caplog.text
    assert reason in caplog.text
    finish.assert_called_once_with(None, 0, normal_exit=False)

    reflection.assert_called_once_with(
        "",
        result,
        dry_run=True,
        attempt_id=None,
    )
