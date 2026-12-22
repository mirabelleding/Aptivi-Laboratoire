from __future__ import annotations

from typing import Optional

import typer
from rich import get_console

from aptivi.config.environ import load_env

console = get_console()


VALID_STAGES = (
    "discover",
    "enrich",
    "score",
)


def run(
    stages: Optional[list[str]] = typer.Argument(
        None,
        help=(
            "Pipeline stages to run. "
            f"Valid: {', '.join(VALID_STAGES)}, all. "
            "Defaults to 'all' if omitted."
        ),
    ),
    workers: int = typer.Option(
        1,
        "--workers",
        "-w",
        min=1,
        help="Default enrichment threads; discovery is capped by search configuration.",
    ),
    discovery_workers: Optional[int] = typer.Option(
        None,
        "--discovery-workers",
        min=1,
        help="Override discovery worker count. Request budgets still apply.",
    ),
    enrichment_workers: Optional[int] = typer.Option(
        None,
        "--enrichment-workers",
        min=1,
        help="Override enrichment worker count.",
    ),
    stream: bool = typer.Option(
        False,
        "--stream",
        help="Run stages concurrently (streaming mode).",
    ),
    source: Optional[list[str]] = typer.Option(
        None,
        "--source",
        help="Discovery provider; repeat to select multiple.",
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Preview stages without executing.",
    ),
) -> None:
    """Run pipeline stages: discover, enrich, score."""
    if not dry_run:
        load_env()

    from aptivi.pipeline.runner import run_pipeline

    stage_list = stages if stages else ["all"]

    # Validate stage names
    for s in stage_list:
        if s != "all" and s not in VALID_STAGES:
            console.print(
                f"[red]Unknown stage:[/red] '{s}'. "
                f"Valid stages: {', '.join(VALID_STAGES)}, all"
            )
            raise typer.Exit(code=1)

    from aptivi.config.loaders import load_search_config
    from aptivi.config.schemas import ConfigError, validate_sources

    try:
        validate_sources(source)

        if (
            source
            and "discover" not in stage_list
            and "all" not in stage_list
        ):
            raise ConfigError("--source requires the discover stage")
        load_search_config()

    except ConfigError as exc:
        console.print(
            str(exc),
            style="red",
            markup=False,
        )

        raise typer.Exit(code=1) from None

    # Gate AI stages behind Tier 2
    llm_stages = {"score"}

    if not dry_run and (
        any(
            s in stage_list
            for s in llm_stages
        )
        or "all" in stage_list
    ):
        from aptivi.runtime.capabilities import (
            check_tier,
        )
        check_tier(2, "AI scoring")

    result = run_pipeline(
        stages=stage_list,
        dry_run=dry_run,
        stream=stream,
        workers=workers,
        discovery_workers=discovery_workers,
        enrichment_workers=enrichment_workers,
        sources=source,
    )

    if result.get("errors"):
        raise typer.Exit(code=1)
