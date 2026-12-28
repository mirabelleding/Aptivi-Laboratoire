from aptivi.domain.acquire.discovery.results import summarize


def render_summary(console, results):
    from rich.table import Table
    table = Table(title="Discovery Summary")

    for title in (
        "Source",
        "New",
        "Existing",
        "Errors",
        "Failed",
        "Partial",
        "Attempts",
        "Time",
        "Status",
    ):
        table.add_column(
            title,
            justify=(
                "right"
                if title in {
                    "New",
                    "Existing",
                    "Errors",
                    "Failed",
                    "Partial",
                    "Attempts",
                    "Time",
                }
                else "left"
            ),
        )
    colors = {
        "ok": "green",
        "partial": "yellow",
        "failed": "red",
        "skipped": "dim",
    }

    for row in results:
        table.add_row(
            row.source,
            str(row.new),
            str(row.existing),
            str(row.errors),
            str(row.failed),
            str(row.partial),
            str(row.attempted),
            f"{row.elapsed:.1f}s",
            f"[{colors[row.status]}]{row.status}[/]",
        )
    total = summarize(results)
    table.add_section()
    table.add_row(
        "Total",
        *(
            str(total[key])
            for key in (
                "new",
                "existing",
                "errors",
                "failed",
                "partial",
                "attempted",
            )
        ),
        f"{sum(r.elapsed for r in results):.1f}s",
        total["status"],
    )
    console.print(table)

    for row in results:
        if row.detail:
            console.print(
                f"  {row.source}: {row.detail}",
                markup=False,
            )
