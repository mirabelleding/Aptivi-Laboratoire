import shutil
import subprocess
from dataclasses import dataclass

from rich.console import Console

from aptivi.config import environ as config_environment
from aptivi.config import selection as config_selection
from aptivi.config.schemas import ConfigError
from aptivi.ml.llm.providers import _detect_provider
from aptivi.runtime import browser as runtime_browser


@dataclass(frozen=True)
class PrerequisiteResult:
    name: str
    available: bool
    detail: str


@dataclass(frozen=True)
class PrerequisiteReport:
    prerequisite: PrerequisiteResult
    application: tuple[PrerequisiteResult, ...]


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
) -> PrerequisiteReport:
    """Check local prerequisites without sending an inference request."""
    config_environment.load_env()
    login = None

    preparation_check = PrerequisiteResult("LLM provider", False, "Not checked")

    if preparation:
        try:
            provider, _, model, _ = _detect_provider()

        except (ConfigError, RuntimeError) as exc:
            preparation_check = PrerequisiteResult("LLM provider", False, str(exc))

        else:
            if provider == "codex":
                login = codex_login_status()
                preparation_check = PrerequisiteResult(
                    "LLM provider",
                    login[0],
                    f"Codex ({model}): {login[1]}",
                )

            else:
                preparation_check = PrerequisiteResult(
                    "LLM provider",
                    True,
                    f"{provider} ({model}); configuration present, not remotely verified",
                )

    if not application:
        return PrerequisiteReport(preparation_check, ())

    checks = []

    try:
        selected = config_selection.get_agent_backend_name() if backend is None else backend

        if selected not in config_selection.AGENT_BACKENDS:
            raise ConfigError("Agent backend must be claude or codex")

    except ConfigError as exc:
        checks.append(
            PrerequisiteResult("Agent backend", False, str(exc))
        )

    else:
        binary = shutil.which(selected)
        checks.append(
            PrerequisiteResult(
                "Agent backend",
                binary is not None,
                binary or f"{selected} CLI not found",
            ),
        )

        if selected == "codex" and binary:
            if login is None:
                login = codex_login_status()

            checks.append(PrerequisiteResult("Codex login", *login))

    try:
        chrome_path = runtime_browser.get_chrome_path()

    except FileNotFoundError as exc:
        chrome_path = None
        chrome_error = str(exc)

    npx = shutil.which("npx")
    checks.extend(
        (
            PrerequisiteResult(
                "Chrome/Chromium",
                chrome_path is not None,
                chrome_path or chrome_error,
            ),
            PrerequisiteResult(
                "Node.js (npx)",
                npx is not None,
                npx or "Install Node.js with npx",
            ),
        ),
    )

    return PrerequisiteReport(preparation_check, tuple(checks))