import shutil

from aptivi.runtime.config import environ as config_environment
from aptivi.runtime.config import selection as config_selection
from aptivi.runtime.infrastructure import browser as runtime_browser

TIER_LABELS = {
    1: "Discovery",
    2: "AI Scoring",
    3: "Full Auto-Apply",
}

TIER_COMMANDS: dict[int, list[str]] = {
    1: ["init", "run discover", "run enrich", "status", "dashboard"],
    2: ["run score", "run"],
    3: ["apply"],
}


def codex_login_status() -> tuple[bool, str]:
    """Check whether Codex is logged in."""
    import subprocess

    codex_bin = shutil.which("codex")

    if not codex_bin:
        return False, "Codex CLI not found"

    try:
        proc = subprocess.run(
            [codex_bin, "login", "status"],
            check=False,
            capture_output=True,
            text=True,
        )

    except OSError as exc:
        return False, str(exc)

    output = (proc.stdout or proc.stderr or "").strip()
    ok = proc.returncode == 0 and bool(output)

    return ok, output or f"exit code {proc.returncode}"


def get_tier() -> int:
    """
    Detect the current tier based on available dependencies.

    Tier 1 (Discovery):            Python + pip
    Tier 2 (AI Scoring): + LLM provider
    Tier 3 (Full Auto-Apply):       + Claude Code CLI or Codex + Chrome
    """
    config_environment.load_env()

    provider = config_selection.get_llm_provider()

    if provider == "codex":
        has_llm, _ = codex_login_status()

    elif provider in ("gemini", "openai", "local"):
        has_llm = True

    else:
        has_llm = False

    if not has_llm:
        return 1

    backend = config_selection.get_agent_backend_name()

    has_claude = shutil.which("claude") is not None
    has_codex = shutil.which("codex") is not None

    try:
        runtime_browser.get_chrome_path()
        has_chrome = True

    except FileNotFoundError:
        has_chrome = False

    if backend == "claude":
        has_agent = has_claude

    elif backend == "codex":
        has_agent, _ = codex_login_status()
        has_agent = has_agent and has_codex

    else:
        has_agent = has_claude or has_codex

    if has_agent and has_chrome:
        return 3

    return 2


def check_tier(required: int, feature: str) -> None:
    """
    Raise SystemExit with a clear message if the current tier is too low.

    Args:
        required: Minimum tier needed (1, 2, or 3).
        feature: Human-readable description of the feature being gated.
    """
    current = get_tier()

    if current >= required:
        return

    from rich.console import Console
    _console = Console(stderr=True)

    missing: list[str] = []

    if required >= 2:
        provider = config_selection.get_llm_provider()

        if provider == "codex":
            logged_in, detail = codex_login_status()

            if not logged_in:
                missing.append(
                    f"Codex login — run [bold]codex login[/bold] ({detail})",
                )

        elif provider not in ("gemini", "openai", "local"):
            missing.append(
                'LLM provider — run [bold]aptivi init[/bold] to configure Gemini, '
                'OpenAI, local, or Codex',
            )

    if required >= 3:
        backend = config_selection.get_agent_backend_name()

        if backend == "codex":
            logged_in, detail = codex_login_status()

            if not logged_in:
                missing.append(
                    "Codex login — run [bold]codex login[/bold]",
                )

        else:
            if not shutil.which("claude"):
                missing.append(
                    "Claude Code CLI — install from [bold]https://claude.ai/code[/bold]",
                )

        try:
            runtime_browser.get_chrome_path()

        except FileNotFoundError:
            missing.append(
                "Chrome/Chromium — install or set CHROME_PATH",
            )

    _console.print(
        f"\n[red]'{feature}' requires {TIER_LABELS.get(required, f'Tier {required}')} (Tier {required}).[/red]\n"
        f"Current tier: {TIER_LABELS.get(current, f'Tier {current}')} (Tier {current})."
    )

    if missing:
        _console.print("\n[yellow]Missing:[/yellow]")

        for m in missing:
            _console.print(f"  - {m}")
    _console.print()
    raise SystemExit(1)
