from __future__ import annotations

import logging
from contextlib import suppress

import typer
from rich import get_console
from rich.logging import RichHandler
from rich.prompt import Confirm
from rich.text import Text

from aptivi import __version__
from aptivi.cli.options import (
    ApplicationDryRun,
    ApplyURL,
    CheckBoards,
    DiscoverySources,
    Headless,
    MinimumFitScore,
    OpenHTML,
    SavePage,
    ShowLog,
    ShowSources,
    Workers,
)

from .cli.console import console, console_command_header, console_menu, console_success_msg
from .core.context import APP_DIR
from .domain.config.service import run_config

app = typer.Typer(
    name='aptivi',
    no_args_is_help=True,
    help=(
        'Agentic automation framework for vacancy acquisition, '
        'evaluation and application execution.'
    ),
    context_settings={'help_option_names': ['-h', '--help']},
)


with suppress(ImportError): # tmp refactoring
    from aptivi.domain.apply.service import run_apply
    from aptivi.domain.check.service import run_check
    from aptivi.domain.dashboard.service import run_dashboard
    from aptivi.domain.knowledge.service import run_knowledge
    from aptivi.domain.pipeline.services import pipe, run_acquire, run_score
    app.command('pipe')(pipe)
    app.command('acquire')(run_acquire)
    app.command('score')(run_score)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f'aptivi {__version__}')
        raise typer.Exit()


@app.callback()
def root_callback(
    version: bool = typer.Option(
        False,
        '--version',
        '-v',
        help='Display installed Aptivi version',
        callback=_version_callback,
        is_eager=True,
    ),
) -> None:
    logging.basicConfig(
        level=logging.INFO,
        format='%(message)s',
        datefmt='%H:%M:%S',
        handlers=[RichHandler(console=get_console())],
    )


@app.command(
    help=(
        'Create or update configuration files interactively, '
        'or generate templates for manual editing.'
    ),
)
def config() -> None:
    console_command_header(
        'Configuration',
        '⚙\ufe0e Configure applicant information, vacancy preferences,\n'
        'application settings and environment variables.',
    )

    selection = console_menu((
        'Start interactive configuration',
        'Generate configuration templates',
    ))

    if selection is None:
        return

    console.print(
        Text.assemble(
            'Configuration files will be saved under ',
            (str(APP_DIR), 'path'),
            '\n\n',
            ('To use a different directory, run:\n', 'menu.hint'),
            '\n    ',
            ('export ', 'syntax.keyword'),
            ('APTIVI_DIR', 'syntax.variable'),
            ('=', 'syntax.operator'),
            ('/path/to/dir', 'path'),
            '\n',
        )
    )

    if not Confirm.ask(
        'Continue?',
        default=True,
        console=console,
    ):
        return

    interactive = selection == 0

    run_config(interactive=interactive)

    console_success_msg(
        'Configuration completed.'
        if interactive
        else 'Configuration templates generated.'
    )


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