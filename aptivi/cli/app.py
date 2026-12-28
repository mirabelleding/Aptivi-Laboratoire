from __future__ import annotations

import logging
from typing import Annotated

import typer
from rich import get_console
from rich.logging import RichHandler

from aptivi import __version__
from aptivi.cli.options import (
    AgentBackend,
    AgentModel,
    ApplicationDryRun,
    ApplicationLimit,
    CheckBoards,
    Continuous,
    DiscoverySources,
    Headless,
    MinimumFitScore,
    OpenHTML,
    SavePage,
    ShowLog,
    ShowSources,
    TargetURL,
    Workers,
)
from aptivi.domain.apply.services import run_apply
from aptivi.domain.check.services import run_check
from aptivi.domain.dashboard.services import run_dashboard
from aptivi.domain.init.setup import run_wizard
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
def init() -> None:
    """Configure the applicant profile, résumé and searches."""
    run_wizard()


@app.command()
def check(
    check_boards: CheckBoards = False,
) -> None:
    """Check setup and optionally probe public ATS boards."""
    run_check(check_boards=check_boards)


@app.command()
def dashboard(
    show_sources: ShowSources = False,
    min_score: MinimumFitScore = 7,
    html: OpenHTML = False,
) -> None:
    """Show readiness in the terminal or open the HTML dashboard."""
    run_dashboard(
        show_sources=show_sources,
        min_score=min_score,
        html=html,
    )


@app.command()
def knowledge() -> None:
    """Manage applicant knowledge and resolve outstanding issues."""
    run_knowledge()


@app.command()
def acquire(
    workers: Workers = 1,
    source: DiscoverySources = None,
) -> None:
    """Discover, reconcile and enrich vacancies."""
    run_acquire(
        workers=workers,
        source=source,
    )


@app.command()
def score() -> None:
    """Evaluate suitability and position desirability."""
    run_score()


@app.command()
def apply(
    limit: ApplicationLimit = None,
    workers: Workers = 1,
    min_score: MinimumFitScore = 7,
    model: AgentModel = None,
    agent: AgentBackend = "auto",
    continuous: Continuous = False,
    dry_run: ApplicationDryRun = False,
    headless: Headless = False,
    show_log: ShowLog = False,
    url: TargetURL = None,
    save_page: SavePage = False,
    # TODO: review options below
    export_prompt: Annotated[bool, typer.Option(
        "--export-prompt",
        help="Export the assembled prompt with known credentials redacted.",
    )] = False,
    mark_applied: Annotated[str | None, typer.Option(
        "--mark-applied",
        help="Manually mark a job URL as applied.",
    )] = None,
    mark_failed: Annotated[str | None, typer.Option(
        "--mark-failed",
        help="Manually mark a job URL as failed.",
    )] = None,
    fail_reason: Annotated[str | None, typer.Option(
        "--fail-reason",
        help="Reason for --mark-failed.",
    )] = None,
    reset_failed: Annotated[bool, typer.Option(
        "--reset-failed",
        help="Reset all failed jobs for retry.",
    )] = False,
) -> None:
    run_apply(
        limit=limit,
        workers=workers,
        min_score=min_score,
        model=model,
        agent=agent,
        continuous=continuous,
        dry_run=dry_run,
        headless=headless,
        show_log=show_log,
        url=url,
        export_prompt=export_prompt,
        mark_applied=mark_applied,
        mark_failed=mark_failed,
        fail_reason=fail_reason,
        reset_failed=reset_failed,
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
