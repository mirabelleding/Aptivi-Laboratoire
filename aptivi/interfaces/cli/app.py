from __future__ import annotations

import logging

import typer
from rich import get_console
from rich.logging import RichHandler

from aptivi import __version__
from aptivi.automation.learning.memory import read_open_issues
from aptivi.runtime.config import environ as config_environment

console = get_console()


logging.basicConfig(
    level=logging.INFO,
    format="%(message)s",
    datefmt="%H:%M:%S",
    handlers=[RichHandler(console=console)],
)


app = typer.Typer(
    name="aptivi",
    help="AI-powered end-to-end job application pipeline.",
    no_args_is_help=True,
)


def _version_callback(value: bool) -> None:
    if value:
        console.print(f"[bold]aptivi[/bold] {__version__}")
        raise typer.Exit()


def _open_issues_callback(value: bool) -> None:
    if value:
        typer.echo(
            read_open_issues(),
            nl=False,
        )
        raise typer.Exit()


def _resolve_callback(value: bool) -> None:
    if value:
        from aptivi.automation.learning.knowledge_resolution import (
            resolve_interactively,
        )

        config_environment.load_env()
        resolve_interactively()
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(
        False,
        "--version",
        "-V",
        help="Show version and exit.",
        callback=_version_callback,
        is_eager=True,
    ),
    agent_open_issues: bool = typer.Option(
        False,
        "--agent-open-issues",
        help="Print the agents' open issues and exit.",
        callback=_open_issues_callback,
        is_eager=True,
    ),
    agent_resolve: bool = typer.Option(
        False,
        "--agent-resolve",
        help="Interactively resolve outstanding applicant knowledge issues.",
        callback=_resolve_callback,
        is_eager=True,
    ),
) -> None:
    """Aptivi — AI-powered end-to-end job application pipeline."""


def init() -> None:
    """Run the first-time setup wizard (profile, resume, search config)."""
    from aptivi.interfaces.cli.wizard.setup import run_wizard

    run_wizard()


from aptivi.interfaces.cli.apply import apply
from aptivi.interfaces.cli.doctor import doctor
from aptivi.interfaces.cli.pipeline import run
from aptivi.interfaces.cli.status import dashboard, status

app.command()(init)
app.command()(run)
app.command()(apply)
app.command()(status)
app.command()(dashboard)
app.command()(doctor)
