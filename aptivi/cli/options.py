from typing import Annotated, TypeAlias

import typer

AcquisitionWorkers: TypeAlias = Annotated[int, typer.Option(
    "--workers", "-w",
    min=1,
    help="Number of workers for discovery and enrichment.",
)]

DiscoverySources: TypeAlias = Annotated[list[str] | None, typer.Option(
    "--source",
    help="Discovery provider; repeat to select multiple.",
)]

ApplicationLimit: TypeAlias = Annotated[int | None, typer.Option(
    "--limit", "-l",
    min=1,
    help="Maximum application attempts. Defaults to unlimited.",
)]

MinimumFitScore: TypeAlias = Annotated[int, typer.Option(
    "--min-score",
    help="Minimum fit score for job selection.",
)]

AgentModel: TypeAlias = Annotated[str | None, typer.Option(
    "--model", "-m",
    help="Agent model name. Defaults depend on backend.",
)]

AgentBackend: TypeAlias = Annotated[str, typer.Option(
    "--agent",
    help="Auto-apply backend: auto, claude, or codex.",
)]

Continuous: TypeAlias = Annotated[bool, typer.Option(
    "--continuous", "-c",
    help="Run applications continuously, polling for new jobs.",
)]

ApplicationDryRun: TypeAlias = Annotated[bool, typer.Option(
    "--dry-run",
    help="Execute application actions without intended final submission.",
)]

Headless: TypeAlias = Annotated[bool, typer.Option(
    "--headless",
    help="Run application browsers in headless mode.",
)]

ShowLog: TypeAlias = Annotated[bool, typer.Option(
    "--show-log",
    help="Display application logging output.",
)]

TargetURL: TypeAlias = Annotated[str | None, typer.Option(
    "--url",
    help="Apply to a specific job URL.",
)]

SavePage: TypeAlias = Annotated[bool, typer.Option(
    "--save-page",
    help="Save the final application review page for diagnostics.",
)]
