

from collections.abc import Callable
from typing import Any, NamedTuple

import polars as pl


class SourceConfig(NamedTuple):
    schemas: dict
    retrieve_fn: Callable[[Any],pl.DataFrame]
    transform_fn: Callable[[pl.DataFrame], pl.DataFrame]

    base_url: str | None = None
    params: dict | None = None
    payload_key: str | None = None