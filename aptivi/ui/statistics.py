from __future__ import annotations

from rich.table import Table


def _render_score_distribution(
    title: str,
    distribution: list[tuple[int, int]],
) -> Table:
    table = Table(
        title=title,
        show_header=True,
        header_style="bold medium_purple",
    )
    table.add_column("Score", justify="center")
    table.add_column("Count", justify="right")
    table.add_column("Bar", width=30)

    counts = dict(distribution)
    max_count = max(
        counts.values(),
        default=0,
    ) or 1

    for score in range(10, 0, -1):
        count = counts.get(score, 0)
        bar_len = (
            max(
                1,
                int(count / max_count * 30),
            )
            if count
            else 0
        )

        color = (
            "sea_green3" if score >= 7
            else "tan" if score >= 5
            else "indian_red"
        )

        bar = f"[{color}]{'=' * bar_len}[/{color}]"
        table.add_row(
            str(score),
            str(count),
            bar,
        )

    table.add_section()
    table.add_row(
        "Total",
        str(
            sum(
                counts.values(),
            ),
        ),
        "",
        style="bold",
    )

    return table
