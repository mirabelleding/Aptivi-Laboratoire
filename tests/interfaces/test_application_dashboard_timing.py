from datetime import datetime, timezone
from io import StringIO

import pytest
from aptivi.interfaces.ui import application
from rich.console import Console


@pytest.mark.parametrize(
    ("elapsed", "expected"),
    [
        (0, "00h 00m 00s"),
        (3661, "01h 01m 01s"),
        (45036, "12h 30m 36s"),
        (86400, "1d 00h 00m 00s"),
        (183845, "2d 03h 04m 05s"),
    ],
)
def test_run_timing(monkeypatch, elapsed, expected):
    clock = 100.0
    monkeypatch.setattr(application, "elapsed_clock", lambda: clock)
    dashboard = application.ApplicationDashboard()
    dashboard._started_at = datetime(
        2026,
        12,
        12,
        7,
        12,
        24,
        tzinfo=timezone.utc,
    )
    clock += elapsed

    dashboard.reset_dashboard()
    dashboard.init_worker(0)
    dashboard.update_state(0, status="idle")
    output = StringIO()

    Console(
        file=output,
        width=132,
        color_system=None,
    ).print(
        dashboard.render_full(),
    )
    text = output.getvalue()

    assert "Aptivi Dashboard" in text
    assert "Started: 2026-12-12 07:12:24" in text

    assert f"Elapsed: {expected}" in text
    assert "Token Usage" in text
    assert "Application Summary" in text


def test_run_timing_refreshes(monkeypatch):
    ticks = iter((100., 101., 102.))
    monkeypatch.setattr(
        application,
        "elapsed_clock",
        lambda: next(ticks),
    )
    dashboard = application.ApplicationDashboard()

    for expected in ("00h 00m 01s", "00h 00m 02s"):
        output = StringIO()
        Console(
            file=output,
            width=132,
            color_system=None,
        ).print(
            dashboard.render_full(),
        )

        assert f"Elapsed: {expected}" in output.getvalue()
