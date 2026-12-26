from __future__ import annotations

import logging

import typer
from rich import get_console
from rich.logging import RichHandler

from aptivi import __version__
from aptivi.cli.apply import apply
from aptivi.cli.doctor import doctor
from aptivi.cli.pipeline import acquire, pipe, score
from aptivi.cli.status import dashboard, status
from aptivi.config import environ as config_environment
from aptivi.memory.store import read_open_issues

console = get_console()


logging.basicConfig(
    level=logging.INFO,
    format="%(message)s",
    datefmt="%H:%M:%S",
    handlers=[RichHandler(console=console)],
)


app = typer.Typer(
    name="aptivi",
    help=(
        "Agentic automation framework for vacancy acquisition, "
        "evaluation and application execution."
    ),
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
        from aptivi.cli.resolve import (
            resolve_interactively,
        )

        config_environment.load_env()
        resolve_interactively()
        raise typer.Exit()


@app.callback()
def root_options(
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
    """Agentic automation framework for job applications."""


def init() -> None:
    """Run the first-time setup wizard (profile, resume, search config)."""
    from aptivi.cli.wizard.setup import run_wizard

    run_wizard()


for command in (
    init, acquire, score, apply,
    status, dashboard, doctor,
):
    app.command()(command)


app.command(
    context_settings={
        "allow_extra_args": True,
        "ignore_unknown_options": True,
        "allow_interspersed_args": False,
    },
    add_help_option=False,
)(pipe)