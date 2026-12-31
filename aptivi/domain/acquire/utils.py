import re
from collections.abc import Iterable, Iterator
from datetime import datetime, timedelta
from html import unescape
from typing import NamedTuple
from zoneinfo import ZoneInfo

import polars as pl
from bs4 import BeautifulSoup


def parse_html(content: str, *, escaped: bool = False) -> str:
    return BeautifulSoup(
        unescape(content) if escaped else content,
        "html.parser",
    ).get_text("\n", strip=True)


class ApplicantPreference(NamedTuple):
    accepted_locations: tuple[str, ...] = ()
    accepted_remote_locations: tuple[str, ...] = ()
    accepted_employment_types: tuple[str, ...] = ()
    accepted_workplace_types: tuple[str, ...] = ()

    excluded_titles: tuple[str, ...] = ()
    excluded_employers: tuple[str, ...] = ()
    excluded_employment_types: tuple[str, ...] = ()
    post_max_age: timedelta | None = None


TIMEZONE = ZoneInfo("UTC")

TYPE_SEPARATORS = r"[\s_-]+"


def _normalize_string(expr: pl.Expr) -> pl.Expr:
    return (
        expr.cast(pl.String)
        .str.to_lowercase()
        .str.replace_all(TYPE_SEPARATORS, "")
    )

def _build_location_predicate(
    accepted_locations: Iterable[str],
    accepted_remote_locations: Iterable[str],
) -> pl.Expr:
    local_match, remote_match = (
        (
            pl.col("location")
            .list.eval(
                pl.element().str.contains_any(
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
            (accepted_locations, accepted_remote_locations),
        )
    )

    is_remote = (
        _normalize_string(pl.col("workplace_type"))
        .eq("remote")
        .fill_null(False)
    )

    return local_match | (is_remote & remote_match)


def iter_predicates(
    preference: ApplicantPreference,
) -> Iterator[pl.Expr]:

    employment_type, workplace_type = (
        _normalize_string(pl.col(column))
        for column in ("employment_type", "workplace_type")
    )

    if preference.accepted_locations or preference.accepted_remote_locations:
        yield _build_location_predicate(
            preference.accepted_locations,
            preference.accepted_remote_locations,
        )

    for expr, values, exclude in (
        (employment_type, preference.accepted_employment_types, False),
        (workplace_type, preference.accepted_workplace_types, False),
        (employment_type, preference.excluded_employment_types, True),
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

    if preference.post_max_age is not None:
        cutoff = datetime.now(TIMEZONE) - preference.post_max_age
        yield (pl.col("posted_at") >= cutoff).fill_null(True)

    if preference.excluded_employers:
        yield ~pl.col("employer").is_in(
            preference.excluded_employers
        )

    if preference.excluded_titles:
        pattern = "|".join(map(re.escape, preference.excluded_titles))

        yield ~(
            pl.col("title")
            .str.contains(rf"(?i)\b(?:{pattern})\b")
            .fill_null(False)
        )