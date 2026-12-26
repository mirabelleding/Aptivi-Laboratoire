from __future__ import annotations

from typing import NamedTuple

import click
import typer
from rich import get_console

from aptivi.cli.apply import apply
from aptivi.cli.options import (
    AcquisitionWorkers,
    DiscoverySources,
)
from aptivi.config.environ import load_env
from aptivi.config.loaders import load_search_config
from aptivi.config.schemas import ConfigError, validate_sources

console = get_console()

STAGE_ORDER = ("acquire", "score", "apply")


class StageSelection(NamedTuple):
    name: str
    options: dict[str, object]


def _execute_preparation(
    stages: list[str],
    *,
    workers: int = 1,
    sources: list[str] | None = None,
    concurrent: bool = False,
) -> None:
    from aptivi.pipeline.runner import run_pipeline

    load_env()

    try:
        validate_sources(sources)
        load_search_config()

    except ConfigError as exc:
        console.print(str(exc), style="red", markup=False)
        raise typer.Exit(code=1) from None

    if "score" in stages:
        from aptivi.runtime.capabilities import check_tier

        check_tier(2, "AI scoring")

    result = run_pipeline(
        stages=stages,
        workers=workers,
        sources=sources,
        concurrent=concurrent,
    )

    if result["errors"]:
        raise typer.Exit(code=1)


def acquire(
    workers: AcquisitionWorkers = 1,
    source: DiscoverySources = None,
) -> None:
    """Discover, reconcile and enrich vacancies."""
    _execute_preparation(
        ["acquire"],
        workers=workers,
        sources=source,
    )


def score() -> None:
    """Evaluate candidate suitability and position desirability."""
    _execute_preparation(["score"])


@click.group(chain=True)
@click.option(
    "--concurrent", "-c",
    is_flag=True,
    help="Execute preparation stages concurrently.",
)
def pipe_commands(concurrent: bool) -> None:
    """Compose selected pipeline stages."""


@pipe_commands.command("acquire")
@click.option(
    "--workers", "-w",
    type=click.IntRange(min=1),
    default=1,
    show_default=True,
    help="Number of acquisition workers.",
)
@click.option(
    "--source",
    multiple=True,
    help="Discovery provider; repeat to select multiple.",
)
def acquire_stage(
    workers: int,
    source: tuple[str, ...],
) -> StageSelection:
    """Discover, reconcile and enrich vacancies."""
    return StageSelection("acquire", {
        "workers": workers,
        "sources": list(source) or None,
    })


@pipe_commands.command("score")
def score_stage() -> StageSelection:
    """Evaluate candidate suitability and position desirability."""
    return StageSelection("score", {})


@pipe_commands.command("apply")
@click.option(
    "--workers", "-w",
    type=click.IntRange(min=1),
    default=1,
    show_default=True,
    help="Number of browser workers.",
)
@click.option(
    "--limit", "-l",
    type=click.IntRange(min=1),
    default=None,
    help="Maximum application attempts.",
)
@click.option("--min-score", default=7, show_default=True)
@click.option("--model", "-m", default=None)
@click.option("--agent", default="auto", show_default=True)
@click.option("--continuous", "-c", is_flag=True)
@click.option("--dry-run", is_flag=True)
@click.option("--headless", is_flag=True)
@click.option("--show-log", is_flag=True)
@click.option("--url", default=None)
@click.option("--save-page", is_flag=True)
def apply_stage(**options: object) -> StageSelection:
    """Execute eligible applications."""
    return StageSelection("apply", options)


@pipe_commands.result_callback()
def execute_pipeline(
    selections: list[StageSelection],
    concurrent: bool,
) -> None:
    stages = [selection.name for selection in selections]

    if not stages or stages != [
        name for name in STAGE_ORDER
        if name in stages
    ]:
        raise click.BadParameter(
            "Select each stage at most once, "
            "in acquire score apply order."
        )

    if concurrent and not {"acquire", "score"}.issubset(stages):
        raise click.BadParameter(
            "--concurrent requires acquire and score."
        )

    options = {
        selection.name: selection.options
        for selection in selections
    }

    preparation = [
        stage for stage in stages
        if stage != "apply"
    ]

    if preparation:
        _execute_preparation(
            preparation,
            concurrent=concurrent,
            **options.get("acquire", {}),
        )

    if "apply" in options:
        apply(**options["apply"])


def pipe(ctx: typer.Context) -> None:
    """Execute selected pipeline stages."""
    try:
        pipe_commands.main(
            args=ctx.args,
            prog_name="aptivi pipe",
            standalone_mode=False,
        )

    except click.ClickException as exc:
        exc.show()
        raise typer.Exit(exc.exit_code) from None

    except click.Abort:
        raise typer.Abort() from None