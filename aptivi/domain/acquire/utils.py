import re
from collections.abc import Iterable, Iterator
from datetime import datetime, timedelta
from html import unescape
from zoneinfo import ZoneInfo

import polars as pl
from bs4 import BeautifulSoup

from aptivi.core.config.schemas import VacancyConfig

TYPE_SEPARATORS = r"[\s_-]+"


def parse_html(
    content: str,
    *,
    escaped: bool = False,
) -> str:
    return BeautifulSoup(
        unescape(content) if escaped else content,
        "html.parser",
    ).get_text("\n", strip=True)


def _normalize_string(expr: pl.Expr) -> pl.Expr:
    return (
        expr.cast(pl.String)
        .str.to_lowercase()
        .str.replace_all(TYPE_SEPARATORS, "")
    )


def _build_location_predicate(
    location_accept: Iterable[str],
    location_remote_accept: Iterable[str],
) -> pl.Expr:
    local_match, remote_match = (
        (
            pl.col("location")
            .list.eval(
                pl.element()
                .str.contains_any(
                    patterns,
                    ascii_case_insensitive=True,
                )
            )
            .list.any()
            .fill_null(False)
        )
        if patterns else pl.lit(False)
        for patterns in map(
            list,
            (location_accept, location_remote_accept),
        )
    )

    is_remote = (
        _normalize_string(pl.col("workplace_type"))
        .eq("remote")
        .fill_null(False)
    )

    return local_match | (is_remote & remote_match)


def iter_predicates(
    config: VacancyConfig,
    timezone: str = ZoneInfo("UTC"),
) -> Iterator[pl.Expr]:

    employment_type, workplace_type = (
        _normalize_string(pl.col(column))
        for column in (
            "employment_type",
            "workplace_type",
        )
    )

    if config.location_accept or config.location_remote_accept:
        yield _build_location_predicate(
            config.location_accept,
            config.location_remote_accept,
        )

    for expr, values, exclude in (
        (employment_type, config.employment_types, False),
        (workplace_type, config.workplace_types, False),
        (employment_type, config.employment_types_exclude, True),
    ):
        if not values:
            continue

        patterns = [
            re.sub(TYPE_SEPARATORS, "", value.lower())
            for value in values
        ]

        match = expr.str.contains_any(patterns)

        yield (
            ~match if exclude else match
        ).fill_null(True)

    if config.max_post_age_hours is not None:
        cutoff = datetime.now(timezone) - config.max_post_age_hours

        yield (
            pl.col("posted_at") >= cutoff
        ).fill_null(True)

    if config.employers_exclude:
        yield ~pl.col("employer").is_in(
            config.employers_exclude
        )

    if config.titles_exclude:
        pattern = "|".join(
            map(re.escape, config.titles_exclude)
        )

        yield ~(
            pl.col("title")
            .str.contains(rf"(?i)\b(?:{pattern})\b")
            .fill_null(False)
        )