from collections.abc import Callable
from functools import partial
from typing import NamedTuple

import polars as pl

from .utils import parse_html

TIMEZONE = "UTC" #TODO: move to config

class BoardConfig(NamedTuple):
    base_url: str
    fields: dict
    transform_fn: Callable[[pl.DataFrame], pl.DataFrame]
    params: dict | None = None
    payload_key: str | None = None


LEVER_FIELDS = {
    "id": pl.String,
    "text": pl.String,
    "hostedUrl": pl.String,
    "applyUrl": pl.String,
    "country": pl.String,
    "categories": pl.Struct({
        "location": pl.String,
        "allLocations": pl.List(pl.String),
        "commitment": pl.String,
    }),
    "workplaceType": pl.String,
    "createdAt": pl.Int64,
    "openingPlain": pl.String,
    "descriptionPlain": pl.String,
    "descriptionBodyPlain": pl.String,
    "additionalPlain": pl.String,
    "lists": pl.List(
        pl.Struct({
            "text": pl.String,
            "content": pl.String,
        })
    ),
    "salaryRange": pl.Struct({
        "min": pl.Float64,
        "max": pl.Float64,
        "currency": pl.String,
        "interval": pl.String,
    }),
}

GREENHOUSE_FIELDS = {
    "id": pl.String,
    "internal_job_id": pl.Int64,
    "title": pl.String,
    "absolute_url": pl.String,
    "location": pl.Struct({
        "name": pl.String,
    }),
    "content": pl.String,
    "first_published": pl.String,
}

ASHBY_FIELDS = {
    "id": pl.String,
    "title": pl.String,
    "jobUrl": pl.String,
    "applyUrl": pl.String,
    "location": pl.String,
    "secondaryLocations": pl.List(
        pl.Struct({
            "location": pl.String,
        })
    ),
    "workplaceType": pl.String,
    "employmentType": pl.String,
    "publishedAt": pl.String,
    "descriptionPlain": pl.String,
    "compensation": pl.Struct({
        "scrapeableCompensationSalarySummary": pl.String,
    }),
}

ASHBY_RENAME = {
    "id": "posting_id",
    "jobUrl": "url",
    "applyUrl": "apply_url",
    "descriptionPlain": "description",
    "publishedAt": "posted_at",
    "workplaceType": "workplace_type",
    "employmentType": "employment_type"
}
GREENHOUSE_RENAME = {
    "id": "posting_id",
    "absolute_url": "url",
    "content": "description",
    "first_published": "posted_at"
}
LEVER_RENAME = {
    "id": "posting_id",
    "text": "title",
    "hostedUrl": "url",
    "applyUrl": "apply_url",
    "workplaceType": "workplace_type",
    "salaryRange": "compensation",
}

COLS = [
    'posting_id',
    'title',
    'url',
    'apply_url',
    'workplace_type',
    'compensation',
    'employer',
    'description',
    'location',
    'employment_type',
    'posted_at'
 ]

def transform_ashby_df(df: pl.DataFrame) -> pl.DataFrame:
    return (
        df
        .with_columns(
            pl.concat_list(
                pl.col("location"),
                pl.col("secondaryLocations")
                .list.eval(pl.element().struct.field("location"))
                .fill_null(pl.lit([], dtype=pl.List(pl.String))),
            )
            .list.drop_nulls()
            .list.unique(maintain_order=True)
            .alias("location"),

            pl.col("compensation")
            .struct.field("scrapeableCompensationSalarySummary")
            .alias("compensation"),

            pl.col("publishedAt")
            .str.to_datetime(time_unit="us", time_zone=TIMEZONE)
        )
        .rename(ASHBY_RENAME)
    )


def transform_greenhouse_df(df: pl.LazyFrame) -> pl.LazyFrame:
    return (
        df
        .with_columns(
            pl.col("content").map_elements(
                partial(parse_html, escaped=True),
                return_dtype=pl.String,
            ),

            pl.concat_list(
                pl.col("location").struct.field("name")
            )
            .list.drop_nulls()
            .alias("location"),

            pl.col("first_published")
            .str.to_datetime(time_unit="us", time_zone=TIMEZONE)
        )
        .rename(GREENHOUSE_RENAME)
    )


def _assemble_lever_description() -> pl.Expr:
    sections = (
        pl.col("lists")
        .list.drop_nulls()
        .list.eval(
            pl.concat_list(
                pl.element().struct.field("text"),
                pl.element().struct.field("content")
                .fill_null("")
                .map_elements(parse_html, return_dtype=pl.String),
            )
        )
        .list.eval(pl.element().explode())
        .fill_null(pl.lit([], dtype=pl.List(pl.String)))
    )

    return (
        pl.concat_list(
            pl.col("openingPlain"),
            pl.col("descriptionPlain"),
            pl.col("descriptionBodyPlain"),
            sections,
            pl.col("additionalPlain"),
        )
        .list.eval(pl.element().str.strip_chars())
        .list.drop_nulls()
        .list.eval(pl.element().filter(pl.element() != ""))
        .list.unique(maintain_order=True)
        .list.join("\n")
        .replace("", None)
        .alias("description")
    )


def transform_lever_df(df: pl.DataFrame) -> pl.DataFrame:
    return (
        df
        .with_columns(
            _assemble_lever_description(),

            pl.col("categories")
            .struct.field("allLocations")
            .list.unique(maintain_order=True)
            .alias("location"),

            pl.col("categories")
            .struct.field("commitment")
            .alias("employment_type"),

            pl.from_epoch("createdAt", time_unit="ms")
            .dt.replace_time_zone(TIMEZONE)
            .alias("posted_at"),

            pl.from_epoch("createdAt", time_unit="ms")
            .dt.replace_time_zone(TIMEZONE)
            .dt.cast_time_unit("us")
        )
        .rename(LEVER_RENAME)
    )


BOARDS = {
    "greenhouse": BoardConfig(
        base_url="https://boards-api.greenhouse.io/v1/boards/{slug}/jobs",
        fields=GREENHOUSE_FIELDS,
        params={"content": "true"},
        payload_key="jobs",
        transform_fn=transform_greenhouse_df,
    ),
    "ashby": BoardConfig(
        base_url="https://api.ashbyhq.com/posting-api/job-board/{slug}",
        fields=ASHBY_FIELDS,
        params={"includeCompensation": "true"},
        payload_key="jobs",
        transform_fn=transform_ashby_df,
    ),
    "lever": BoardConfig(
        base_url="https://api.lever.co/v0/postings/{slug}",
        fields=LEVER_FIELDS,
        params={"mode": "json"},
        transform_fn=transform_lever_df,
    ),
}