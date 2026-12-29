from typing import Annotated, TypeAlias

import typer

# ---- init ----
NonInteractive: TypeAlias = Annotated[
        bool,
        typer.Option(
            "--non-interactive",
            "-n",
            help="Generate configuration templates without prompting.",
        ),
    ]


# ---- check ----
CheckBoards: TypeAlias = Annotated[bool, typer.Option(
    "--check-boards",
    "-b",
    help="Probe public ATS boards during setup checks.",
)]


# ---- dashboard ----
ShowSources: TypeAlias = Annotated[bool, typer.Option(
    "--show-sources",
    "-s",
    help="Show vacancy counts by discovery source.",
)]

OpenHTML: TypeAlias = Annotated[bool, typer.Option(
    "--html",
    help="Open the HTML dashboard in your browser.",
)]


# ---- acquire & apply ----
Workers: TypeAlias = Annotated[int, typer.Option(
    "--workers",
    "-w",
    min=1,
    help="Number of parallel workers.",
)]

# ---- acquire ----
DiscoverySources: TypeAlias = Annotated[list[str] | None, typer.Option(
    "--source",
    help="Discovery provider. Repeat to select multiple.",
)]


# ---- dashboard & application ----
MinimumFitScore: TypeAlias = Annotated[int, typer.Option(
    "--min-score",
    help="Minimum fit score for readiness counts and job selection.",
)]


# ---- apply ----
ApplicationLimit: TypeAlias = Annotated[int | None, typer.Option(
    "--limit",
    "-l",
    min=1,
    help="Maximum application attempts. Defaults to unlimited.",
)]

AgentModel: TypeAlias = Annotated[str | None, typer.Option(
    "--model",
    "-m",
    help="Agent model name. Defaults depend on backend.",
)]

AgentBackend: TypeAlias = Annotated[str, typer.Option(
    "--agent",
    help="Select auto, claude or codex for application execution.",
)]

Continuous: TypeAlias = Annotated[bool, typer.Option(
    "--continuous",
    "-c",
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
