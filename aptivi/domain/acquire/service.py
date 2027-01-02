import logging
import re
from collections.abc import Iterable, Iterator
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import polars as pl

from aptivi.core.config.schemas import VacancyConfig
from aptivi.core.context import TIMEZONE

from .transformations import JOB_COLS
from .types import SourceConfig

logger = logging.getLogger(__name__)


class AcquisitionManager:

    def __init__(
        self,
        config: SourceConfig,
    ) -> None:
        self.fields = config.schemas
        self.retrieve_fn = config.retrieve_fn
        self.transform_fn = config.transform_fn

    @staticmethod
    def _normalize_job_types(df: pl.LazyFrame) -> pl.LazyFrame:
        return df.with_columns(
            pl.col("employment_type")
            .str.to_lowercase()
            .str.replace_all(r"(full|part)[\s_-]+time\b", "${1}time"),

            pl.col("workplace_type").str.to_lowercase(),
        )

    @staticmethod
    def _build_location_predicate(
        location_accept: Iterable[str],
        location_remote_accept: Iterable[str],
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
                (location_accept, location_remote_accept),
            )
        )

        is_remote = (
            pl.col("workplace_type")
            .eq("remote")
            .fill_null(False)
        )

        return local_match | (is_remote & remote_match)

    @classmethod
    def iter_predicates(
        cls,
        config: VacancyConfig,
        timezone: str = TIMEZONE,
    ) -> Iterator[pl.Expr]:

        if config.location_accept or config.location_remote_accept:
            yield cls._build_location_predicate(
                config.location_accept,
                config.location_remote_accept,
            )

        if config.workplace_types:
            yield (
                pl.col("workplace_type")
                .is_in(config.workplace_types)
                .fill_null(True)
            )

        for values, exclude in (
            (config.employment_types, False),
            (config.employment_types_exclude, True),
        ):
            if values:
                match = (
                    pl.col("employment_type")
                    .str.contains_any(values)
                )

                yield (
                    (~match if exclude else match)
                    .fill_null(True)
                )

        if config.max_post_age_hours is not None:
            cutoff = (
                datetime.now(ZoneInfo(timezone))
                - timedelta(hours=config.max_post_age_hours)
            )

            yield (
                (pl.col("posted_at") >= cutoff)
                .fill_null(True)
            )

        if config.employers_exclude:
            yield (
                ~pl.col("employer")
                .is_in(config.employers_exclude)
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

    @staticmethod
    def _project_columns(df: pl.LazyFrame) -> pl.LazyFrame:
        existing = set(df.collect_schema().names())

        return (
            df.with_columns(
                pl.lit(None).alias(col)
                for col in JOB_COLS
                if col not in existing
            )
            .select(JOB_COLS)
        )

    def acquire(
        self,
        preference: VacancyConfig,
        **kwargs,
    ) -> pl.DataFrame:
        return (
            self.retrieve_fn(**kwargs)
            .lazy()
            .pipe(self.transform_fn)
            .pipe(self._project_columns)
            .pipe(self._normalize_job_types)
            .filter(*self.iter_predicates(preference))
            .collect()
        )