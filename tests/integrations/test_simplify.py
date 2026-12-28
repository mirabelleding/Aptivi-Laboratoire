import shutil
from unittest.mock import MagicMock, Mock

import pytest
from playwright.sync_api import Error, TimeoutError, sync_playwright

from aptivi.domain.apply.integrations import simplify


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        executable = (
            shutil.which("chromium")
            or shutil.which("chromium-browser")
        )

        try:
            browser = playwright.chromium.launch(executable_path=executable)

        except Error:
            pytest.skip("No local Chromium installation")

        yield browser
        browser.close()


@pytest.fixture
def page(browser):
    page = browser.new_page()
    yield page
    page.close()


SIDEBAR = """
<aside aria-label="Simplify Copilot">
  <h2>Simplify</h2>
  <button id="autofill" onclick="window.activations++; this.disabled=true;
      document.getElementById('advance').disabled=false">Autofill This Page</button>
  <button id="advance" disabled onclick="window.advances++">Continue Application</button>
</aside>
"""


def test_activates_owned_control_never_advances(page):
    page.set_content(
        (
            "<script>window.activations=0; window.advances=0;</script>"
            + SIDEBAR
        ),
    )

    result = simplify.autofill_page(
        page,
        initialization_timeout=0,
        completion_timeout=1,
    )

    assert result.status == "ready"
    assert result.activated and result.ready
    assert result.activation_attempted and result.click_completed

    assert page.evaluate("window.activations") == 1
    assert page.evaluate("window.advances") == 0


def test_accessible_names_are_case_insensitive(page):
    sidebar = SIDEBAR.replace(
        'id="autofill"',
        'id="autofill" aria-label="Autofill this page"',
    )

    sidebar = sidebar.replace(
        'id="advance"',
        'id="advance" aria-label="continue application"',
    )

    sidebar = sidebar.replace(
        '<h2>Simplify</h2>',
        '<h2>Simplify</h2><button onclick="window.tabClicks++">Autofill</button>',
    )

    page.set_content('''<script>window.activations=0; window.advances=0;
        window.tabClicks=0; window.native=0;</script>
        <main><button onclick="window.native++">Autofill my application</button>
        <button aria-label="Autofill this page" onclick="window.native++">Native</button></main>''' + sidebar)

    result = simplify.autofill_page(
        page,
        initialization_timeout=0,
        completion_timeout=1,
    )

    assert result.ready and result.activated
    assert page.evaluate("window.activations") == 1
    assert page.evaluate("window.advances") == 0

    assert page.evaluate("window.tabClicks") == 0
    assert page.evaluate("window.native") == 0


def test_ready_page_does_not_reactivate(page):
    page.set_content(
        "<script>window.activations=0;</script>" + SIDEBAR.replace(
            'id="advance" disabled',
            'id="advance"',
        ),
    )
    result = simplify.autofill_page(page, initialization_timeout=0)

    assert result.ready and not result.activated
    assert (
        not result.activation_attempted
        and not result.click_completed
    )

    assert page.evaluate("window.activations") == 0


def test_native_autofill_is_ignored(page):
    page.set_content('''<script>window.activations=0;</script>
        <main><h2>Simplify</h2><button onclick="window.activations++">Autofill This Page</button>
        <button>Autofill my application</button></main>''')
    result = simplify.autofill_page(page, initialization_timeout=0)

    assert result.status == "not_detected"
    assert not result.activated
    assert page.evaluate("window.activations") == 0


def test_native_and_simplify_controls_are_distinguished(page):
    page.set_content('''<script>window.activations=0; window.native=0; window.advances=0;</script>
        <main><button onclick="window.native++">Autofill This Page</button></main>''' + SIDEBAR)
    result = simplify.autofill_page(
        page,
        initialization_timeout=0,
        completion_timeout=1,
    )

    assert result.ready and result.activated
    assert page.evaluate("window.activations") == 1
    assert page.evaluate("window.native") == 0


def test_open_shadow_dom(page):
    page.set_content('<div id="host"></div>')
    page.evaluate('''() => {
        const root = document.querySelector('#host').attachShadow({mode:'open'});
        root.innerHTML = '<h2>Simplify Copilot</h2><button>Autofill This Page</button>';
    }''')

    assert simplify.inspect_controls(page).autofill is not None


def test_iframe(page):
    page.set_content('<iframe></iframe>')
    page.frames[1].set_content(SIDEBAR)
    assert simplify.inspect_controls(page).autofill is not None


def test_ambiguous_controls_are_not_clicked(page):
    page.set_content(
        (
            '<script>window.activations=0;</script>'
            + SIDEBAR
            + SIDEBAR
        ),
    )
    result = simplify.autofill_page(page, initialization_timeout=0)

    assert result.status == "ambiguous"
    assert not result.activated
    assert page.evaluate("window.activations") == 0


def test_disabled_controls_are_unconfirmed(page):
    page.set_content(
        SIDEBAR.replace('id="autofill"', 'id="autofill" disabled'),
    )
    result = simplify.autofill_page(page, initialization_timeout=0)

    assert result.status == "unconfirmed"
    assert not result.activated and not result.ready


def test_partial_autofill_never_reclicks(page):
    page.set_content('''<script>window.activations=0;</script>
        <aside><h2>Simplify</h2><button onclick="window.activations++">Autofill This Page</button>
        <button disabled>Continue Application</button></aside>''')
    result = simplify.autofill_page(
        page,
        initialization_timeout=0,
        completion_timeout=0.3,
    )

    assert result.status == "unconfirmed" and result.activated
    assert not result.ready
    assert page.evaluate("window.activations") == 1


def test_invalid_cdp_target():
    assert (
        simplify.simplify_autofill(0, "https://example.com")["status"]
        == "ambiguous"
    )

    assert (
        simplify.simplify_autofill(9222, "file:///tmp/resume.pdf")["status"]
        == "ambiguous"
    )


def test_page_change_before_action(monkeypatch):
    page = Mock()
    page.url = "https://example.com/apply"
    page.is_closed.return_value = True
    inspect = Mock()
    monkeypatch.setattr(simplify, "inspect_controls", inspect)

    assert simplify.autofill_page(page).status == "ambiguous"
    inspect.assert_not_called()


@pytest.mark.parametrize(
    "wrap",
    [
        lambda value: value,
        lambda value: {"structuredContent": value},
        lambda value: {"structured_content": value},
        lambda value: [
            {
                "type": "text",
                "text": simplify.json.dumps(value),
            },
        ],
    ],
)
def test_format_outcome(wrap):
    result = {
        "status": "ready",
        "ready": True,
        "activated": True,
        "reason": "continue_enabled",
    }

    assert (
        simplify.format_outcome(
            wrap(result),
        )
        == (
            'SIMPLIFY:READY - continue_enabled; activation_attempted=True; '
            'click_completed=unknown; ready=True'
        )
    )


def test_format_outcome_does_not_log_untrusted_details():
    result = {
        "status": "failed",
        "ready": False,
        "activated": False,
        "reason": "private page text",
    }

    assert "private page text" not in simplify.format_outcome(result)
    assert (
        simplify.format_outcome({})
        == "SIMPLIFY:UNCONFIRMED - no structured tool outcome"
    )


def test_click_timeout_is_unconfirmed(monkeypatch):
    page = Mock(url="https://example.com/apply")
    page.is_closed.return_value = False
    button = Mock()
    button.click.side_effect = TimeoutError(
        "private URL and browser call log",
    )

    monkeypatch.setattr(
        simplify,
        "inspect_controls",
        Mock(
            return_value=simplify.Controls(autofill=button),
        ),
    )
    result = simplify.autofill_page(page, initialization_timeout=0)

    assert result.status == "unconfirmed"
    assert (
        result.activation_attempted
        and not result.click_completed
        and not result.ready
    )

    assert (
        result.reason == "activation_error"
        and result.stage == "click"
    )
    assert result.error_type == "timeout"
    button.click.assert_called_once()
    assert "private" not in simplify.format_outcome(
        result.to_dict(),
    )


def test_polling_error_preserves_completed_click(monkeypatch):
    page = Mock(url="https://example.com/apply")
    page.is_closed.return_value = False
    button = Mock()
    inspect = Mock(
        side_effect=[
            simplify.Controls(autofill=button),
            Error("Execution context was destroyed"),
        ],
    )
    monkeypatch.setattr(simplify, "inspect_controls", inspect)

    result = simplify.autofill_page(page, initialization_timeout=0)

    assert result.status == "unconfirmed"
    assert (
        result.activation_attempted
        and result.click_completed
        and not result.ready
    )

    assert (
        result.stage == "poll_controls"
        and result.error_type == "context_destroyed"
    )
    button.click.assert_called_once()


def test_pre_activation_error_is_failed(monkeypatch):
    page = Mock(url="https://example.com/apply")
    page.is_closed.return_value = False
    monkeypatch.setattr(
        simplify,
        "inspect_controls",
        Mock(
            side_effect=Error("Element is detached"),
        ),
    )
    result = simplify.autofill_page(page, initialization_timeout=0)

    assert (
        result.status == "failed"
        and not result.activation_attempted
    )

    assert (
        result.stage == "detect_controls"
        and result.error_type == "element_detached"
    )


def _mock_cdp(monkeypatch, urls):
    pages = [Mock(url=url) for url in urls]

    for page in pages:
        page.is_closed.return_value = False

    browser = Mock(
        contexts=[Mock(pages=pages)],
    )
    client = MagicMock()
    client.__enter__.return_value.chromium.connect_over_cdp.return_value = browser
    monkeypatch.setattr(
        simplify,
        "sync_playwright",
        Mock(return_value=client),
    )

    return client


@pytest.mark.parametrize(
    "urls, reason, exact, same_path",
    [
        (
            ["https://example.com/apply?utm_source=test"],
            "target_not_found",
            0,
            1,
        ),
        (
            ["https://example.com/apply"] * 2,
            "multiple_matching_targets",
            2,
            2,
        ),
        (
            ["https://example.com/another-job"],
            "target_not_found",
            0,
            0,
        ),
    ],
)
def test_target_diagnostics_do_not_change_selection(
    monkeypatch,
    urls,
    reason,
    exact,
    same_path,
):
    _mock_cdp(monkeypatch, urls)
    autofill = Mock()
    monkeypatch.setattr(simplify, "autofill_page", autofill)
    result = simplify.simplify_autofill(
        9222,
        "https://example.com/apply",
    )

    assert (
        result["status"] == "ambiguous"
        and result["reason"] == reason
    )
    assert result["stage"] == "resolve_target"
    assert result["open_pages"] == len(urls)
    assert (
        result["matching_pages"] == exact
        and result["same_path_pages"] == same_path
    )

    assert result["connect_ms"] >= 0 and result["elapsed_ms"] >= 0
    autofill.assert_not_called()
    assert "https://" not in simplify.format_outcome(result)


def test_connect_error_has_specific_stage(monkeypatch):
    client = _mock_cdp(monkeypatch, [])
    client.__enter__.return_value.chromium.connect_over_cdp.side_effect = TimeoutError("private URL")
    result = simplify.simplify_autofill(
        9222,
        "https://example.com/apply",
    )

    assert (
        result["status"] == "failed"
        and result["reason"] == "cdp_connection_error"
    )

    assert (
        result["stage"] == "connect"
        and result["error_type"] == "timeout"
    )
    assert result["connect_ms"] >= 0


def test_disconnect_error_preserves_confirmed_readiness(monkeypatch):
    client = _mock_cdp(monkeypatch, ["https://example.com/apply"])
    client.__exit__.side_effect = Error("Target has been closed")
    monkeypatch.setattr(
        simplify,
        "autofill_page",
        Mock(
            return_value=simplify.AutofillResult(
                "ready",
                ready=True,
                activated=True,
                click_completed=True,
                reason="continue_enabled",
                stage="poll_readiness",
            ),
        ),
    )

    result = simplify.simplify_autofill(
        9222,
        "https://example.com/apply",
    )

    assert result["status"] == "ready" and result["ready"]
    assert (
        result["activation_attempted"]
        and result["click_completed"]
    )
    assert result["cleanup_error"] == "target_closed"

    assert (
        "cleanup_error=target_closed"
        in simplify.format_outcome(result)
    )


def test_format_outcome_rejects_untrusted_diagnostics():
    result = {
        "status": "unconfirmed",
        "ready": False,
        "activated": True,
        "click_completed": "secret",
        "reason": "activation_error",
        "stage": "secret",
        "error_type": "secret",
        "cleanup_error": "secret",
        "open_pages": "secret",
    }
    text = simplify.format_outcome(result)

    assert "secret" not in text
    assert "click_completed=unknown" in text
