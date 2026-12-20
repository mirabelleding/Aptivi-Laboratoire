from __future__ import annotations

import os
import shutil
import subprocess

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm, Prompt

from aptivi.runtime.config.paths import ENV_PATH
from aptivi.runtime.infrastructure.security import private_write_text

console = Console()


def _set_env_var(key: str, value: str) -> None:
    """Create or update a key in ~/.aptivi/settings/.env."""
    lines: list[str] = []

    if ENV_PATH.exists():
        for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()

            if not stripped or stripped.startswith("#"):
                lines.append(line)
                continue

            if line.split("=", 1)[0].strip() == key:
                continue
            lines.append(line)
    lines.append(f"{key}={value}")
    private_write_text(
        ENV_PATH,
        "\n".join(lines).strip() + "\n",
    )


def _setup_ai_features() -> None:
    """Ask about AI scoring — optional LLM configuration."""
    console.print(
        Panel(
            "[bold]Step 4: AI Features (optional)[/bold]\n"
            "An LLM powers job scoring and assisted job-description extraction.\n"
            "Without this, you can still discover and enrich jobs.\n"
            "Codex is available here as a scoring provider."
        ),
    )

    if not Confirm.ask("Enable AI-powered job scoring?", default=True):
        console.print(
            '[dim]Discovery-only mode. You can configure AI later with [bold]aptivi '
            'init[/bold].[/dim]',
        )

        return

    console.print(
        "Supported providers: [bold]Gemini[/bold] (recommended, free tier), "
        "OpenAI, local (Ollama/llama.cpp), [bold]Codex[/bold]"
    )

    provider = Prompt.ask(
        "Provider",
        choices=["gemini", "openai", "local", "codex"],
        default="gemini",
    )

    env_lines = ["# Aptivi configuration", ""]

    if provider == "gemini":
        api_key = Prompt.ask(
            "Gemini API key (from aistudio.google.com)",
        )
        model = Prompt.ask("Model", default="gemini-2.0-flash")
        env_lines.append("LLM_PROVIDER=gemini")
        env_lines.append(f"GEMINI_API_KEY={api_key}")
        env_lines.append(f"LLM_MODEL={model}")

    elif provider == "openai":
        api_key = Prompt.ask("OpenAI API key")
        model = Prompt.ask("Model", default="gpt-4o-mini")
        env_lines.append("LLM_PROVIDER=openai")
        env_lines.append(f"OPENAI_API_KEY={api_key}")
        env_lines.append(f"LLM_MODEL={model}")

    elif provider == "local":
        url = Prompt.ask(
            "Local LLM endpoint URL",
            default="http://localhost:8080/v1",
        )
        model = Prompt.ask("Model name", default="local-model")
        env_lines.append("LLM_PROVIDER=local")
        env_lines.append(f"LLM_URL={url}")
        env_lines.append(f"LLM_MODEL={model}")

    elif provider == "codex":
        model = Prompt.ask("Codex model", default="gpt-5.4-mini")
        env_lines.append("LLM_PROVIDER=codex")
        env_lines.append(f"LLM_MODEL={model}")
        console.print(
            "[yellow]Codex selected.[/yellow] This configures scoring."
        )
        ok, detail = _check_codex_login()

        if ok:
            console.print(
                f"[green]Codex login detected.[/green] {detail}",
            )

        else:
            console.print(
                f"[yellow]Codex is not logged in yet.[/yellow] {detail}",
            )

            if Confirm.ask("Run `codex login` now?", default=True):
                subprocess.run(["codex", "login"], check=False)
                ok, detail = _check_codex_login()

                if ok:
                    console.print(
                        f"[green]Codex login detected.[/green] {detail}",
                    )

                else:
                    console.print(
                        f"[yellow]Codex login still missing.[/yellow] {detail}",
                    )

    for line in env_lines:
        if "=" in line and not line.startswith("#"):
            key, value = line.split("=", 1)
            _set_env_var(key, value)

    console.print(
        f"[green]AI configuration saved to {ENV_PATH}[/green]",
    )


from aptivi.runtime.infrastructure.capabilities import (
    codex_login_status as _check_codex_login,
)


def _setup_auto_apply() -> None:
    """Configure autonomous job application (requires an agent CLI)."""
    console.print(
        Panel(
            "[bold]Step 5: Auto-Apply (optional)[/bold]\n"
            "Aptivi can autonomously fill and submit job applications\n"
            "using Claude Code or Codex as the browser agent."
        ),
    )

    if not Confirm.ask(
        "Enable autonomous job applications?",
        default=True,
    ):
        console.print(
            "[dim]You can apply manually using your own résumé.[/dim]",
        )

        return

    agent_choices = []

    if shutil.which("claude"):
        agent_choices.append("claude")

    if shutil.which("codex"):
        agent_choices.append("codex")

    if not agent_choices:
        agent_choices = ["claude", "codex"]

    default_agent = (
        os.environ.get("APTIVI_AGENT")
        or ((
            "claude"
            if "claude" in agent_choices
            else agent_choices[0]
        ))
    )

    if default_agent not in agent_choices:
        default_agent = (
            "claude"
            if "claude" in agent_choices
            else agent_choices[0]
        )
    agent = Prompt.ask(
        "Agent CLI",
        choices=agent_choices,
        default=default_agent,
    )
    _set_env_var("APTIVI_AGENT", agent)

    model = Prompt.ask(
        "Application agent model (blank for backend default)",
        default=os.environ.get("APTIVI_MODEL", ""),
    )

    _set_env_var("APTIVI_MODEL", model)

    if agent == "codex":
        ok, detail = _check_codex_login()

        if ok:
            console.print(
                f"[green]Codex login detected.[/green] {detail}",
            )

        else:
            console.print(
                f"[yellow]Codex is not logged in yet.[/yellow] {detail}",
            )

            if Confirm.ask("Run `codex login` now?", default=True):
                subprocess.run(["codex", "login"], check=False)

    else:
        if shutil.which("claude"):
            console.print("[green]Claude Code CLI detected.[/green]")

        else:
            console.print(
                "[yellow]Claude Code CLI not found on PATH.[/yellow]\n"
                "Install it from: [bold]https://claude.ai/code[/bold]\n"
                "Auto-apply won't work until Claude Code is installed."
            )

    # Optional: CapSolver for CAPTCHAs
    console.print(
        "\n[dim]Some job sites use CAPTCHAs. CapSolver can handle them automatically.[/dim]",
    )

    if Confirm.ask(
        "Configure CapSolver API key? (optional)",
        default=False,
    ):
        capsolver_key = Prompt.ask("CapSolver API key", password=True)

        # Append to existing .env or create
        if ENV_PATH.exists():
            existing = ENV_PATH.read_text(encoding="utf-8")

            if "CAPSOLVER_API_KEY" not in existing:
                private_write_text(
                    ENV_PATH,
                    (
                        existing.rstrip()
                        + f"\nCAPSOLVER_API_KEY={capsolver_key}\n"
                    ),
                )

        else:
            private_write_text(
                ENV_PATH,
                f"# Aptivi configuration\nCAPSOLVER_API_KEY={capsolver_key}\n",
            )
        console.print("[green]CapSolver key saved.[/green]")

    else:
        console.print(
            "[dim]Skipped. Add CAPSOLVER_API_KEY to .env later if needed.[/dim]",
        )
