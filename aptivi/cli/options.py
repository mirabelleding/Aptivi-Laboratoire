from typing import Annotated, TypeAlias

import typer

# ---- init ----
NonInteractive: TypeAlias = Annotated[
        bool,
        typer.Option(
            "--non-interactive",
            "-n",
            help="Skip the interactions and directly generate configuration templates.",
        ),
    ]


# ---- check ----
CheckBoards: TypeAlias = Annotated[bool, typer.Option(
    "--boards",
    "-b",
    help="Perform acquisition source health checks.",
)]


# ---- dashboard ----
ShowSources: TypeAlias = Annotated[bool, typer.Option(
    "--show-sources",
    "-s",
    help="Show vacancy counts by discovery source.",
)]

OpenHTML: TypeAlias = Annotated[bool, typer.Option(
    "--html",
    "-h",
    help="Generate an HTML version of the dashboard and open in browser.",
)]


# ---- acquire ----
DiscoverySources: TypeAlias = Annotated[list[str] | None, typer.Option(
    "--source",
    "-s",
    help="Acquisition source provider; supports multiple selections.",
)]


# ---- dashboard & application ----
MinimumFitScore: TypeAlias = Annotated[int, typer.Option(
    "--min-score",
    "-s",
    help="Minimum fit score filter",
)]


# ---- apply ----
Workers: TypeAlias = Annotated[int, typer.Option(
    "--workers",
    "-w",
    min=1,
    help="Number of parallel workers.",
)]

ApplicationDryRun: TypeAlias = Annotated[bool, typer.Option(
    "--dry-run",
    "-d",
    help="Execute application workflow without final submission.",
)]

Headless: TypeAlias = Annotated[bool, typer.Option(
    "--headless",
    "-h",
    help="Run application browsers in headless mode.",
)]

ShowLog: TypeAlias = Annotated[bool, typer.Option(
    "--show-log",
    "-l",
    help="Display application logging output.",
)]

ApplyURL: TypeAlias = Annotated[str | None, typer.Option(
    "--url",
    "-u",
    help="Apply to a specific job URL.",
)]

SavePage: TypeAlias = Annotated[bool, typer.Option(
    "--save-page",
    "-p",
    help="Save the final application review page for diagnostics.",
)]
