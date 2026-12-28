import pytest

from aptivi.ml.agents.usage import (
    TokenUsage,
    is_quota_exhaustion_event,
    is_usage_exhausted,
    may_have_submitted,
    normalize_token_usage,
)


def test_codex_usage():
    usage = normalize_token_usage(
        "codex",
        {
            "input_tokens": 124580,
            "cached_input_tokens": 108320,
            "output_tokens": 4820,
            "reasoning_output_tokens": 1200,
        },
    )

    assert usage == TokenUsage(124580, 108320, 4820)
    assert usage.uncached_input_tokens == 16260
    assert usage.cache_hit_rate == pytest.approx(108320 / 124580)


def test_claude_usage():
    assert normalize_token_usage(
        "claude",
        {
            "input_tokens": 10,
            "cache_read_input_tokens": 70,
            "cache_creation_input_tokens": 20,
            "output_tokens": 5,
        },
    ) == TokenUsage(100, 70, 5)


def test_missing_or_invalid_usage():
    assert (
        normalize_token_usage(
            "codex",
            {
                "input_tokens": -1,
                "output_tokens": None,
            },
        )
        == TokenUsage()
    )

    assert (
        normalize_token_usage(
            "codex",
            {
                "input_tokens": 10,
                "cached_input_tokens": 20,
            },
        )
        == TokenUsage(10, 10, 0)
    )
    assert TokenUsage().cache_hit_rate == 0


@pytest.mark.parametrize(
    "event",
    [
        {
            "type": "error",
            "message": "You've hit your usage limit. Try again at 9:00 AM.",
        },
        {
            "type": "turn.failed",
            "error": {"message": "You have reached your usage limit"},
        },
        {
            "type": "turn.failed",
            "error": {"code": "usage_limit_exceeded"},
        },
        {
            "type": "error",
            "message": '{"error":{"code":"insufficient_quota"}}',
        },
    ],
)
def test_codex_quota(event):
    assert is_usage_exhausted("codex", event)


@pytest.mark.parametrize(
    "event",
    [
        {
            "type": "turn.failed",
            "error": {"message": "HTTP 429: Too Many Requests"},
        },
        {
            "type": "turn.failed",
            "error": {"message": "context_window_exceeded"},
        },
        {
            "type": "item.completed",
            "item": {
                "type": "agent_message",
                "text": "You've hit your usage limit",
            },
        },
        {
            "type": "item.completed",
            "item": {
                "type": "mcp_tool_call",
                "error": {"message": "usage limit exceeded"},
            },
        },
    ],
)
def test_not_account_quota(event):
    assert not is_usage_exhausted("codex", event)


def test_claude_quota():
    assert is_usage_exhausted(
        "claude",
        {
            "type": "result",
            "is_error": True,
            "result": "You've hit your limit · resets 8pm",
        },
    )

    assert not is_usage_exhausted(
        "claude",
        {
            "type": "result",
            "is_error": False,
            "result": "You've hit your limit · resets 8pm",
        },
    )


def test_plain_diagnostics():
    assert is_quota_exhaustion_event(
        "ERROR: You've hit your usage limit.",
    )
    assert is_quota_exhaustion_event("You've hit your usage limit.")
    assert not is_quota_exhaustion_event(
        "The employer page says usage limit exceeded.",
    )
    assert not is_quota_exhaustion_event(
        "ERROR: HTTP 429 Too Many Requests",
    )


def test_submission_risk():
    assert not may_have_submitted("playwright", "browser_snapshot")
    assert not may_have_submitted("playwright", "browser_navigate")
    assert not may_have_submitted("gmail", "check_recruitment_email")
    assert may_have_submitted("playwright", "browser_click")

    assert may_have_submitted("playwright", "browser_mouse_click_xy")
    assert may_have_submitted("playwright", "browser_run_code")


def test_dashboard_usage_aggregation():
    from aptivi.ui.application import ApplicationDashboard

    dashboard = ApplicationDashboard()

    dashboard.reset_dashboard("gpt-6-luna")

    try:
        dashboard.init_worker(0)
        dashboard.init_worker(1)
        dashboard.record_usage(
            0,
            TokenUsage(100000, 90000, 3000),
        )

        dashboard.record_usage(
            1,
            TokenUsage(24580, 18320, 1820),
            cost=0.25,
        )
        totals = dashboard.get_totals()

        assert totals["input_tokens"] == 124580
        assert totals["cached_input_tokens"] == 108320
        assert totals["uncached_input_tokens"] == 16260
        assert totals["output_tokens"] == 4820
        assert (
            totals["cache_hit_rate"]
            == pytest.approx(108320 / 124580)
        )
        assert totals["usage_reports"] == 2
        assert totals["cost"] == pytest.approx(0.25)

    finally:
        dashboard.reset_dashboard()


def test_dashboard_layout():
    from io import StringIO

    from rich.console import Console

    from aptivi.ui.application import ApplicationDashboard

    dashboard = ApplicationDashboard()

    dashboard.reset_dashboard("gpt-6-luna")

    try:
        dashboard.init_worker(0)
        dashboard.record_usage(
            0,
            TokenUsage(124580, 108320, 4820),
        )
        output = StringIO()
        Console(
            file=output,
            width=132,
            color_system=None,
        ).print(
            dashboard.render_full(),
        )
        text = output.getvalue()

        assert "Cost" not in text
        assert "124,580" in text
        assert "86.9%" in text
        row = next(
            line
            for line in text.splitlines()
            if "Token Usage" in line
        )

        assert "Application Summary" in row
        assert (
            row.index("Token Usage")
            < row.index("Application Summary")
        )

    finally:
        dashboard.reset_dashboard()
