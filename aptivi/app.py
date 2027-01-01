from __future__ import annotations

import logging

import typer
from rich import get_console
from rich.logging import RichHandler

from aptivi import __version__
from aptivi.cli.options import (
    ApplicationDryRun,
    ApplyURL,
    CheckBoards,
    DiscoverySources,
    Headless,
    MinimumFitScore,
    NonInteractive,
    OpenHTML,
    SavePage,
    ShowLog,
    ShowSources,
    Workers,
)
from aptivi.domain.apply.services import run_apply
from aptivi.domain.check.services import run_check
from aptivi.domain.dashboard.services import run_dashboard
from aptivi.domain.init.services import run_init
from aptivi.domain.knowledge.services import run_knowledge
from aptivi.domain.pipeline.services import pipe, run_acquire, run_score

app = typer.Typer(
    name="aptivi",
    no_args_is_help=True,
    help=(
        "Agentic automation framework for vacancy acquisition, "
        "evaluation and application execution."
    ),
    context_settings={"help_option_names": ["-h", "--help"]},
)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"aptivi {__version__}")
        raise typer.Exit()


@app.callback()
def root_callback(
    version: bool = typer.Option(
        False,
        "--version",
        "-V",
        help="Show Aptivi version",
        callback=_version_callback,
        is_eager=True,
    ),
) -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(message)s",
        datefmt="%H:%M:%S",
        handlers=[RichHandler(console=get_console())],
    )


@app.command()
def init(
    non_interactive: NonInteractive = False,
) -> None:
    run_init(interactive=not non_interactive)


@app.command()
def check(
    check_boards: CheckBoards = False,
) -> None:
    run_check(check_boards=check_boards)


@app.command()
def dashboard(
    show_sources: ShowSources = False,
    min_score: MinimumFitScore = 7,
    html: OpenHTML = False,
) -> None:
    run_dashboard(
        show_sources=show_sources,
        min_score=min_score,
        html=html,
    )


@app.command()
def knowledge() -> None:
    run_knowledge()


@app.command()
def acquire(
    workers: Workers = 1,
    source: DiscoverySources = None,
) -> None:
    run_acquire(
        workers=workers,
        source=source,
    )


@app.command()
def score() -> None:
    run_score()


@app.command()
def apply(
    workers: Workers = 1,
    min_score: MinimumFitScore = 7,
    dry_run: ApplicationDryRun = False,
    headless: Headless = False,
    show_log: ShowLog = False,
    url: ApplyURL = None,
    save_page: SavePage = False,
) -> None:
    run_apply(
        workers=workers,
        min_score=min_score,
        dry_run=dry_run,
        headless=headless,
        show_log=show_log,
        url=url,
        save_page=save_page,
    )


app.command(
    "pipe",
    context_settings={
        "allow_extra_args": True,
        "ignore_unknown_options": True,
        "allow_interspersed_args": False,
    },
    add_help_option=False,
)(pipe)
