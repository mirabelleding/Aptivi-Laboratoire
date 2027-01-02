from functools import partial
from html import unescape

import polars as pl
from bs4 import BeautifulSoup

from aptivi.core.context import TIMEZONE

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

JOBSPY_RENAME = {
    "id": "posting_id",
    "job_url": "url",
    "job_url_direct": "apply_url",
    "company": "employer",
    "date_posted": "posted_at",
    "job_type": "employment_type",
}

JOB_COLS = [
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


def parse_html(
    content: str,
    *,
    escaped: bool = False,
) -> str:
    return BeautifulSoup(
        unescape(content) if escaped else content,
        "html.parser",
    ).get_text("\n", strip=True)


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

def _assemble_jobspy_compensation() -> pl.Expr:
    salary_source = (
        pl.col("salary_source")
        .replace("direct_data", None)
    )

    amount = pl.concat_str(
        "min_amount",
        "max_amount",
        separator=" – ",
        ignore_nulls=True,
    ).replace("", None)

    return (
        pl.when(amount.is_not_null())
        .then(
            pl.concat_str(
                "currency",
                amount,
                "interval",
                salary_source,
                separator=" ",
                ignore_nulls=True,
            )
        )
        .alias("compensation")
    )


def transform_jobspy_df(df: pl.LazyFrame) -> pl.LazyFrame:
    return (
        df.with_columns(
            pl.col("date_posted")
            .str.to_datetime(
                format="%Y-%m-%d",
                time_unit="us",
                time_zone="UTC",
            ),

            pl.concat_list("location").list.drop_nulls(),

            _assemble_jobspy_compensation(),

            pl.col("job_type")
            .str.split(",")
            .list.eval(pl.element().str.strip_chars()),

            pl.when(pl.col("is_remote"))
            .then(pl.lit("remote"))
            .alias("workplace_type")
        )
        .rename(JOBSPY_RENAME)
    )