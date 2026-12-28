import shutil
import subprocess
from dataclasses import dataclass

from rich.console import Console

from aptivi.config import environ as config_environment
from aptivi.config import selection as config_selection
from aptivi.config.schemas import ConfigError
from aptivi.ml.llm.providers import _detect_provider
from aptivi.runtime import browser as runtime_browser

TIER_LABELS = {
    1: "Discovery",
    2: "AI Scoring",
    3: "Full Auto-Apply",
}

TIER_COMMANDS: dict[int, list[str]] = {
    1: ["init", "acquire", "status", "dashboard"],
    2: ["score", "pipe acquire score"],
    3: ["apply", "pipe acquire score apply"],
}


@dataclass(frozen=True)
class CapabilityCheck:
    name: str
    available: bool
    detail: str


@dataclass(frozen=True)
class CapabilityReport:
    preparation: CapabilityCheck
    application: tuple[CapabilityCheck, ...]

    @property
    def tier(self) -> int:
        if not self.preparation.available:
            return 1

        return (
            3
            if self.application and all(
                check.available
                for check in self.application
            )
            else 2
        )


def codex_login_status() -> tuple[bool, str]:
    codex_bin = shutil.which("codex")

    if not codex_bin:
        return False, "Codex CLI not found"

    try:
        proc = subprocess.run(
            [codex_bin, "login", "status"],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )

    except (OSError, subprocess.TimeoutExpired):
        return False, "Could not verify Codex login"

    output = (proc.stdout or proc.stderr or "").strip()

    return proc.returncode == 0 and bool(output), output or f"exit code {proc.returncode}"


def assess_capabilities(
    backend: str | None = None,
    *,
    application: bool = True,
    preparation: bool = True,
) -> CapabilityReport:
    """Check local prerequisites without sending an inference request."""
    config_environment.load_env()
    login = None

    preparation_check = CapabilityCheck("LLM provider", False, "Not checked")

    if preparation:
        try:
            provider, _, model, _ = _detect_provider()

        except (ConfigError, RuntimeError) as exc:
            preparation_check = CapabilityCheck("LLM provider", False, str(exc))

        else:
            if provider == "codex":
                login = codex_login_status()
                preparation_check = CapabilityCheck(
                    "LLM provider",
                    login[0],
                    f"Codex ({model}): {login[1]}",
                )

            else:
                preparation_check = CapabilityCheck(
                    "LLM provider",
                    True,
                    f"{provider} ({model}); configuration present, not remotely verified",
                )

    if not application:
        return CapabilityReport(preparation_check, ())

    checks = []

    try:
        selected = config_selection.get_agent_backend_name() if backend is None else backend

        if selected not in config_selection.AGENT_BACKENDS:
            raise ConfigError("Agent backend must be claude or codex")

    except ConfigError as exc:
        checks.append(
            CapabilityCheck("Agent backend", False, str(exc))
        )

    else:
        binary = shutil.which(selected)
        checks.append(
            CapabilityCheck(
                "Agent backend",
                binary is not None,
                binary or f"{selected} CLI not found",
            ),
        )

        if selected == "codex" and binary:
            if login is None:
                login = codex_login_status()

            checks.append(CapabilityCheck("Codex login", *login))

    try:
        chrome_path = runtime_browser.get_chrome_path()

    except FileNotFoundError as exc:
        chrome_path = None
        chrome_error = str(exc)

    npx = shutil.which("npx")
    checks.extend(
        (
            CapabilityCheck(
                "Chrome/Chromium",
                chrome_path is not None,
                chrome_path or chrome_error,
            ),
            CapabilityCheck(
                "Node.js (npx)",
                npx is not None,
                npx or "Install Node.js with npx",
            ),
        ),
    )

    return CapabilityReport(preparation_check, tuple(checks))


def get_tier() -> int:
    return assess_capabilities().tier


def check_tier(required: int, feature: str, *, backend: str | None = None) -> None:
    report = assess_capabilities(
        backend,
        application=required >= 3,
        preparation=required == 2,
    )

    # An existing scored queue does not require a preparation provider to apply.
    checks = (
        report.application
        if required >= 3
        else (report.preparation,) if required >= 2 else ()
    )
    missing = [check for check in checks if not check.available]

    if not missing:
        return

    console = Console(stderr=True)
    console.print(f"[red]{feature} requires:[/red]")

    for check in missing:
        console.print(f"  {check.name}: {check.detail}", markup=False)

    raise SystemExit(1)
