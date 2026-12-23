from __future__ import annotations

import typer
from rich import get_console
from rich.columns import Columns
from rich.table import Table

from aptivi.config.environ import (
    initialize_environment,
)
from aptivi.ui.statistics import _render_score_distribution

console = get_console()


def status(
    show_sources: bool = typer.Option(
        False,
        "--show-sources",
        help="Display job counts by discovery source.",
    ),
    min_score: int = typer.Option(
        7,
        "--min-score",
        help="Minimum fit score for readiness counts.",
    ),
) -> None:
    """Show pipeline statistics from the database."""
    initialize_environment()

    from aptivi.memory.store import count_open_issues
    from aptivi.vacancies.database import pipeline_connection
    from aptivi.vacancies.repository import get_stats

    with pipeline_connection() as conn, conn.begin():
        stats = get_stats(conn, min_score=min_score)

    console.print("\n[bold]Aptivi Pipeline Status[/bold]\n")

    summary = Table(
        title="Pipeline Overview",
        show_header=True,
        header_style="bold cyan",
    )
    summary.add_column("Metric", min_width=24)
    summary.add_column("Count", width=8, justify="right")

    summary.add_row(
        "Acquisition",
        "",
        style="bold sky_blue2",
    )

    summary.add_row(
        "Unique vacancies",
        str(stats["total"]),
    )

    summary.add_row(
        "Source URLs",
        str(stats["source_records"]),
    )
    summary.add_row(
        "Identity holds",
        str(stats["identity_conflicts"]),
    )
    summary.add_row(
        "With complete description",
        str(stats["with_description"]),
    )

    summary.add_row(
        "Pending enrichment",
        str(stats["pending_detail"]),
    )

    summary.add_row(
        "Enrichment errors",
        f"[red]{stats['detail_errors']}[/red]",
    )

    summary.add_section()
    summary.add_row("Scoring", "", style="bold sky_blue2")
    summary.add_row(
        "Scored by LLM",
        str(stats["scored"]),
    )

    summary.add_row(
        "Pending scoring",
        str(stats["unscored"]),
    )

    summary.add_section()
    summary.add_row("Applications", "", style="bold sky_blue2")
    summary.add_row(
        f"Ready to apply ({min_score}+)",
        f"[tan]{stats['ready_to_apply']}[/tan]",
    )

    status_colours = {
        "applied": "sea_green3",
        "failed": "indian_red",
        "needs_review": "plum2",
        "human_required": "tan",
    }

    for status, count in stats["application_counts"].items():
        label = status.replace("_", " ").capitalize()
        colour = status_colours.get(status)
        value = (
            f"[{colour}]{count}[/{colour}]"
            if colour
            else str(count)
        )
        summary.add_row(label, value)

    open_issues = count_open_issues()
    issue_count = (
        "[dim]N/A[/dim]"
        if open_issues is None
        else str(open_issues)
    )

    if open_issues:
        issue_count = f"[tan]{open_issues}[/tan]"

    summary.add_section()
    summary.add_row("Agent Learning", "", style="bold sky_blue2")
    summary.add_row("Open issues", issue_count)

    console.print(summary)

    if stats["score_distribution"]:
        distributions = [
            _render_score_distribution(
                "Score Distribution (Total)",
                stats["score_distribution"],
            ),
            _render_score_distribution(
                "Score Distribution (Applied)",
                stats["applied_score_distribution"],
            ),
        ]

        console.print()
        console.print(
            Columns(distributions, padding=(0, 2)),
        )

    if show_sources and stats["by_site"]:
        site_table = Table(
            title="\nJobs by Source",
            show_header=True,
            header_style="bold magenta",
        )
        site_table.add_column("Site")
        site_table.add_column("Count", justify="right")

        for site, count in stats["by_site"]:
            site_table.add_row(
                site or "Unknown",
                str(count),
            )

        console.print(site_table)

    console.print()


def dashboard() -> None:    #TODO: move arg status to dashboard; html to dashboard --html
    """Generate and open the HTML dashboard in your browser."""
    initialize_environment()

    from aptivi.ui.dashboard import open_dashboard

    open_dashboard()
