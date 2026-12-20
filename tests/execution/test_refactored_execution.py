import ast
from pathlib import Path
from unittest.mock import Mock

from aptivi.automation.ai.agents.events.claude import ClaudeParser
from aptivi.automation.ai.agents.events.codex import CodexParser
from aptivi.automation.ai.agents.events.models import (
    MessageEvent,
    QuotaEvent,
    SubmissionRiskEvent,
    ToolEvent,
    UsageEvent,
)
from aptivi.automation.ai.agents.usage import TokenUsage
from aptivi.automation.ai.llm.parsing import (
    extract_scraping_json,
)
from aptivi.automation.apply.execution import chrome
from aptivi.interfaces.ui.application import ApplicationDashboard


def test_codex_started_tool_marks_submission_risk():
    events = list(
        CodexParser().parse({
            "type": "item.started",
            "item": {
                "type": "mcp_tool_call",
                "server": "playwright",
                "tool": "browser_click",
            },
        }),
    )

    assert events == [SubmissionRiskEvent()]


def test_codex_quota_is_not_a_message():
    events = list(
        CodexParser().parse({
            "type": "error",
            "message": "usage_limit_exceeded",
        }),
    )

    assert isinstance(events[0], UsageEvent)
    assert isinstance(events[1], QuotaEvent)


def test_claude_simplify_does_not_mark_submission_risk():
    events = list(
        ClaudeParser().parse({
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "name": "mcp__simplify__autofill",
                        "id": "tool-1",
                        "input": {},
                    },
                ],
            },
        }),
    )

    assert isinstance(events[0], ToolEvent)
    assert events[0].mcp_calls == 1
    assert not events[0].submission_possible


def test_claude_final_message_and_usage():
    events = list(
        ClaudeParser().parse({
            "type": "result",
            "result": "RESULT:APPLIED",
            "usage": {"input_tokens": 9},
        }),
    )

    assert isinstance(events[0], UsageEvent) and events[0].terminal
    assert events[1] == MessageEvent(
        "RESULT:APPLIED",
        final=True,
        write_log=False,
    )


def test_dashboard_instances_are_independent():
    first, second = ApplicationDashboard(), ApplicationDashboard()
    first.init_worker(0)
    second.init_worker(0)
    first.record_usage(
        0,
        TokenUsage(12, 4, 2),
    )

    assert first.get_totals()["input_tokens"] == 12
    assert second.get_totals()["input_tokens"] == 0


def test_browser_cleanup_only_terminates_owned_processes(monkeypatch):
    killed = []
    monkeypatch.setattr(chrome, "_kill_process_tree", killed.append)
    first, second = chrome.BrowserManager(), chrome.BrowserManager()
    first._chrome_procs[0] = Mock(pid=100, poll=lambda: None)
    second._chrome_procs[0] = Mock(pid=200, poll=lambda: None)

    first.kill_all_chrome()
    assert killed == [100]
    second.kill_all_chrome()
    assert killed == [100, 200]


def test_parsing_modes_retain_distinct_recovery_strategies():
    assert extract_scraping_json(
        '<think>analysis</think>{"value": 1}',
    ) == {
        "value": 1,
    }


def test_application_session_is_not_a_monolithic_function():
    from aptivi.automation.apply.execution import session
    tree = ast.parse(
        Path(session.__file__).read_text(encoding="utf-8"),
    )
    run_job = next(
        node
        for node in tree.body
        if (
            isinstance(node, ast.FunctionDef)
            and node.name == "run_job"
        )
    )

    # Logical statements, unlike physical lines, are formatting-independent.
    statement_count = sum(
        isinstance(node, ast.stmt)
        for node in ast.walk(run_job)
        if node is not run_job
    )

    assert statement_count <= 90
