from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass, replace
from typing import Literal
from urllib.parse import urlsplit

from playwright.sync_api import Error, Locator, Page, TimeoutError, sync_playwright

Status = Literal[
    "ready",
    "unconfirmed",
    "not_detected",
    "ambiguous",
    "failed",
]

_STATUSES = frozenset({
    "ready",
    "unconfirmed",
    "not_detected",
    "ambiguous",
    "failed",
})

_REASONS = frozenset({
    "multiple_controls",
    "continue_enabled",
    "readiness_not_confirmed",
    "no_owned_controls",
    "browser_interaction_error",
    "invalid_target",
    "target_not_unique",
    "cdp_connection_error",
    "page_changed",
    "ownership_changed",
    "target_not_found",
    "multiple_matching_targets",
    "target_resolution_error",
    "playwright_start_error",
    "activation_error",
    "readiness_check_error",
    "control_detection_error",
    "ownership_check_error",
    "page_access_error",
})

_STAGES = frozenset({
    "validate_target",
    "start_client",
    "connect",
    "resolve_target",
    "page_guard",
    "detect_controls",
    "check_readiness",
    "check_activation",
    "verify_ownership",
    "click",
    "poll_controls",
    "poll_readiness",
    "disconnect",
})

_ERROR_TYPES = frozenset({
    "timeout",
    "target_closed",
    "context_destroyed",
    "element_detached",
    "playwright_error",
})

_NUMERIC_DIAGNOSTICS = (
    "connect_ms",
    "elapsed_ms",
    "open_pages",
    "matching_pages",
    "same_path_pages",
)


@dataclass(frozen=True)
class AutofillResult:
    status: Status
    ready: bool = False
    # Backward-compatible field: True means an activation was attempted,
    # not that the click completed or the extension finished filling fields.
    activated: bool = False
    reason: str = ""
    click_completed: bool = False
    stage: str = ""
    error_type: str | None = None

    cleanup_error: str | None = None
    connect_ms: int | None = None
    elapsed_ms: int | None = None
    open_pages: int | None = None
    matching_pages: int | None = None
    same_path_pages: int | None = None

    @property
    def activation_attempted(self) -> bool:
        return self.activated

    def to_dict(self) -> dict:
        return asdict(self) | {
            "activation_attempted": self.activation_attempted,
        }


@dataclass(frozen=True)
class Controls:
    autofill: Locator | None = None
    advance: Locator | None = None
    ambiguous: bool = False

    @property
    def ready(self) -> bool:
        return (
            self.advance is not None
            and self.advance.is_enabled(timeout=500)
        )


# Require local, visible branding in the same UI container. Playwright's role
# locators pierce open shadow DOM; traverse shadow hosts for ownership too.
# Never inspect extension storage, internals, or private APIs.
_OWNERSHIP = r"""button => {
    const brand = /^simplify(?: copilot)?(?: logo)?$/i;
    const visible = element => {
        const rect = element.getBoundingClientRect();
        const style = getComputedStyle(element);
        return rect.width > 0 && rect.height > 0 &&
            style.display !== 'none' && style.visibility !== 'hidden';
    };
    const branded = root => Array.from(root.querySelectorAll(
        'img[alt], [aria-label], [title], h1, h2, h3, span, strong'
    )).some(element => visible(element) && [
        element.getAttribute('alt'), element.getAttribute('aria-label'),
        element.getAttribute('title'),
        element.children.length === 0 ? element.textContent : null
    ].some(value => value && brand.test(value.trim())));
    for (let node = button, depth = 0; node && depth < 10; depth++) {
        // A whole employer page is not evidence of control ownership.
        if (node.nodeName === 'BODY' || node.nodeName === 'HTML') {
            return location.protocol === 'chrome-extension:' && branded(node);
        }
        if (node.matches('main, form, [role="main"]')) return false;
        if (node.matches('aside, [role="complementary"], [role="dialog"], ' +
            '[id*="simplify" i], [class*="simplify" i]') && branded(node)) return true;
        const root = node.getRootNode();
        if (node.parentElement) node = node.parentElement;
        else if (root instanceof ShadowRoot) {
            if (branded(root)) return true;
            node = root.host;
        } else return false;
    }
    return false;
}"""


def _owned_buttons(page: Page, name: str) -> list[Locator]:
    buttons = []
    # Accessible names can come from aria-label rather than rendered text.
    pattern = re.compile(rf"^{re.escape(name)}$", re.I)

    for frame in page.frames:
        matches = frame.get_by_role("button", name=pattern)

        for button in matches.all():
            if button.is_visible() and button.evaluate(
                _OWNERSHIP,
                timeout=500,
            ):
                buttons.append(button)

    return buttons


def inspect_controls(page: Page) -> Controls:
    """Recognize application-page controls only, not posting-level autofill."""
    autofill = _owned_buttons(page, "Autofill This Page")
    advance = _owned_buttons(page, "Continue Application")

    if len(autofill) > 1 or len(advance) > 1:
        return Controls(ambiguous=True)

    return Controls(
        autofill=autofill[0] if autofill else None,
        advance=advance[0] if advance else None,
    )


def _error_type(error: Error) -> str:
    """Classify browser errors without exposing raw messages or page data."""

    if isinstance(error, TimeoutError):
        return "timeout"

    message = str(error).casefold()

    if "has been closed" in message or "target closed" in message:
        return "target_closed"

    if (
        "execution context was destroyed" in message
        or "cannot find context" in message
    ):
        return "context_destroyed"

    if "not attached" in message or "detached" in message:
        return "element_detached"

    return "playwright_error"


def autofill_page(
    page: Page,
    *,
    initialization_timeout: float = 3.0,
    completion_timeout: float = 8.0,
) -> AutofillResult:
    """Use visible controls only; never advance or submit the employer's form."""
    activated = click_completed = False
    stage = "page_guard"
    deadline = time.monotonic() + initialization_timeout

    def outcome(
        status: Status,
        reason: str,
        *,
        ready: bool = False,
        error_type: str | None = None,
    ) -> AutofillResult:
        return AutofillResult(
            status,
            ready=ready,
            activated=activated,
            reason=reason,
            click_completed=click_completed,
            stage=stage,
            error_type=error_type,
        )

    try:
        initial_url = page.url

        while True:
            stage = "page_guard"

            if page.is_closed() or page.url != initial_url:
                return outcome("ambiguous", "page_changed")

            stage = (
                "poll_controls"
                if activated
                else "detect_controls"
            )
            controls = inspect_controls(page)

            if controls.ambiguous:
                return outcome("ambiguous", "multiple_controls")

            stage = (
                "poll_readiness"
                if activated
                else "check_readiness"
            )

            if controls.ready:
                return outcome(
                    "ready",
                    "continue_enabled",
                    ready=True,
                )

            stage = (
                "check_activation"
                if not activated
                else "poll_readiness"
            )

            if (
                not activated
                and time.monotonic() >= deadline
                and controls.autofill is not None
                and controls.autofill.is_enabled(timeout=500)
            ):
                stage = "verify_ownership"

                if not controls.autofill.evaluate(
                    _OWNERSHIP,
                    timeout=500,
                ):
                    return outcome("ambiguous", "ownership_changed")

                # The click may take effect even if Playwright raises an error.
                # Mark the attempt first and never automatically retry it.
                stage = "click"
                activated = True
                controls.autofill.click(timeout=1500)
                click_completed = True
                deadline = time.monotonic() + completion_timeout

            if time.monotonic() >= deadline:
                if (
                    activated
                    or controls.autofill is not None
                    or controls.advance is not None
                ):
                    stage = (
                        "poll_readiness"
                        if activated
                        else "check_readiness"
                    )

                    return outcome(
                        "unconfirmed",
                        "readiness_not_confirmed",
                    )

                stage = "detect_controls"

                return outcome("not_detected", "no_owned_controls")

            time.sleep(0.25)

    except Error as error:
        reasons = {
            "page_guard": "page_access_error",
            "detect_controls": "control_detection_error",
            "poll_controls": "control_detection_error",
            "check_readiness": "readiness_check_error",
            "poll_readiness": "readiness_check_error",
            "check_activation": "control_detection_error",
            "verify_ownership": "ownership_check_error",
            "click": "activation_error",
        }

        # A failed observation after an attempted click is not proof that
        # autofill failed. Preserve the uncertain outcome without re-clicking.
        return outcome(
            "unconfirmed" if activated else "failed",
            reasons[stage],
            error_type=_error_type(error),
        )


def _same_origin_path(left: str, right: str) -> bool:
    """Diagnostic only: compare origins and paths without logging URLs."""

    try:
        a, b = urlsplit(left), urlsplit(right)

        return (
            (a.scheme, a.hostname, a.port, a.path)
            == (b.scheme, b.hostname, b.port, b.path)
        )

    except ValueError:
        return False


def simplify_autofill(cdp_port: int, page_url: str) -> dict:
    """Connect to a unique already-open application tab; do not navigate."""
    started = time.monotonic()
    stage = "validate_target"
    connect_ms = None
    counts = {}
    result = None

    try:
        valid_target = (
            1 <= cdp_port <= 65535
            and urlsplit(page_url).scheme in {"http", "https"}
        )

    except ValueError:
        valid_target = False

    if not valid_target:
        return AutofillResult(
            "ambiguous",
            reason="invalid_target",
            stage=stage,
        ).to_dict()

    stage = "start_client"

    try:
        with sync_playwright() as playwright:
            stage = "connect"
            connect_started = time.monotonic()
            browser = playwright.chromium.connect_over_cdp(
                f"http://127.0.0.1:{cdp_port}",
                timeout=3000,
            )

            connect_ms = round(
                (time.monotonic() - connect_started) * 1000,
            )
            stage = "resolve_target"
            open_pages = [
                page
                for context in browser.contexts
                for page in context.pages
                if not page.is_closed()
            ]
            urls = [(page, page.url) for page in open_pages]
            pages = [page for page, url in urls if url == page_url]

            counts = {
                "open_pages": len(open_pages),
                "matching_pages": len(pages),
                "same_path_pages": sum(
                    _same_origin_path(url, page_url)
                    for _, url in urls
                ),
            }

            if len(pages) != 1:
                reason = (
                    "target_not_found"
                    if not pages
                    else "multiple_matching_targets"
                )

                result = AutofillResult(
                    "ambiguous",
                    reason=reason,
                    stage=stage,
                )

            else:
                result = autofill_page(pages[0])

            # Stopping this client disconnects it from the existing worker
            # browser. Do not close the browser, context, or page.
            stage = "disconnect"

    except Error as error:
        kind = _error_type(error)

        if stage == "disconnect" and result is not None:
            # Cleanup cannot invalidate an already observed outcome.
            result = replace(result, cleanup_error=kind)

        else:
            if stage == "connect":
                connect_ms = round(
                    (time.monotonic() - connect_started) * 1000,
                )

            reasons = {
                "start_client": "playwright_start_error",
                "connect": "cdp_connection_error",
                "resolve_target": "target_resolution_error",
            }

            result = AutofillResult(
                "failed",
                reason=reasons[stage],
                stage=stage,
                error_type=kind,
            )

    return replace(
        result,
        connect_ms=connect_ms,
        elapsed_ms=round(
            (time.monotonic() - started) * 1000,
        ),
        **counts,
    ).to_dict()


def _decode_outcome(value: object) -> dict | None:
    """Accept the compact structured MCP result or its JSON text representation."""

    if isinstance(value, str):
        try:
            return _decode_outcome(
                json.loads(value),
            )

        except ValueError:
            return None

    if isinstance(value, list):
        for item in value:
            if (outcome := _decode_outcome(item)) is not None:
                return outcome

    if isinstance(value, dict):
        status = value.get("status")

        if (isinstance(status, str) and status in _STATUSES
            and type(
                value.get("ready"),
            ) is bool
            and type(
                value.get("activated"),
            ) is bool):
            return value

        for key in (
            "structuredContent",
            "structured_content",
            "content",
            "text",
        ):
            if (
                (outcome := _decode_outcome(
                    value.get(key),
                ))
                is not None
            ):
                return outcome

    return None


def format_outcome(value: object) -> str:
    """Produce a bounded diagnostic without logging page data or applicant information."""
    result = _decode_outcome(value)

    if result is None:
        return "SIMPLIFY:UNCONFIRMED - no structured tool outcome"

    reason = result.get("reason")

    if not isinstance(reason, str) or reason not in _REASONS:
        reason = "status_reported"

    attempted = result["activated"]
    completed = result.get("click_completed")
    completed = completed if type(completed) is bool else "unknown"
    fields = [
        f"activation_attempted={attempted}",
        f"click_completed={completed}",
        f"ready={result['ready']}",
    ]

    for key, allowed in (
        ("stage", _STAGES),
        ("error_type", _ERROR_TYPES),
        ("cleanup_error", _ERROR_TYPES),
    ):
        value = result.get(key)

        if isinstance(value, str) and value in allowed:
            fields.append(f"{key}={value}")

    for key in _NUMERIC_DIAGNOSTICS:
        value = result.get(key)

        if type(value) is int and 0 <= value <= 10**9:
            fields.append(f"{key}={value}")

    return (
        f"SIMPLIFY:{result['status'].upper()} - {reason}; "
        + "; ".join(fields)
    )
