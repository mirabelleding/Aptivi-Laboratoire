import logging
from urllib.parse import quote

import httpx
import polars as pl

from .boards import COLS, BoardConfig
from .utils import iter_predicates

logger = logging.getLogger(__name__)


class AcquisitionManager:

    def __init__(
        self,
        config: BoardConfig,
        slugs: list[str],
    ) -> None:
        self.base_url = config.base_url
        self.params = config.params
        self.payload_key = config.payload_key
        self.fields = config.fields
        self.slugs = slugs
        self.transform_fn = config.transform_fn

    def _retrieve_postings(self, slug: str) -> list[dict]:
        url = self.base_url.format(
            slug=quote(slug, safe=""),
        )
        response = httpx.get(
            url,
            params=self.params,
            timeout=30,
        )
        response.raise_for_status()

        payload = response.json()

        return (
            payload[self.payload_key]
            if self.payload_key else payload
        )

    def _collect_postings(self) -> list[dict]:
        postings = []

        for slug in self.slugs:
            try:
                records = self._retrieve_postings(slug)
            except httpx.HTTPError as exc:
                logger.warning("Acquisition failed for %s: %s", slug, exc)
                continue

            postings.extend(
                {**record, "employer": slug}
                for record in records
            )

        return postings

    @staticmethod
    def _project_columns(df: pl.LazyFrame) -> pl.LazyFrame:
        existing = set(df.collect_schema().names())

        return (
            df.with_columns(
                pl.lit(None).alias(col)
                for col in COLS
                if col not in existing
            )
            .select(COLS)
        )

    def acquire(self, preference) -> pl.DataFrame:
        return (
            pl.DataFrame(
                self._collect_postings(),
                schema={
                    **self.fields,
                    "employer": pl.String,
                },
                strict=False,   # compensation format may come in float or int
            )
            .lazy()
            .pipe(self.transform_fn)
            .pipe(self._project_columns)
            .filter(*iter_predicates(preference))
            .collect()
        )