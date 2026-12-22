from sqlalchemy import ColumnElement, Integer, cast, select

from aptivi.config import loaders
from aptivi.config.schemas import Scoring


def scoring_weights(search: dict | None = None) -> dict:
    if search is None:
        search = loaders.load_search_config()

    weights = search.get("scoring", {}).get("weights")

    return Scoring().weights.model_dump() if weights is None else weights


def fit_score_expression(columns, weights: dict | None = None) -> ColumnElement:
    if weights is None:
        weights = scoring_weights()

    # Both components must be present. SQLite integer cast rounds a
    # nonnegative value down, preserving the previous half-up score scale.
    return cast(
        columns.suitability_score * weights["suitability"]
        + columns.desirability_score * weights["desirability"]
        + 0.5,
        Integer,
    ).label("fit_score")


def with_fit_score(table, weights: dict | None = None):
    return select(
        table,
        fit_score_expression(table.c, weights),
    ).subquery()
