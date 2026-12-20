from dataclasses import dataclass
from itertools import groupby
from random import Random


@dataclass(frozen=True)
class Posterior:
    successes: int = 0
    failures: int = 0

    @property
    def alpha(self) -> int:
        return 1 + self.successes

    @property
    def beta(self) -> int:
        return 1 + self.failures

    @property
    def mean(self) -> float:
        return self.alpha / (self.alpha + self.beta)

    @property
    def variance(self) -> float:
        a, b = self.alpha, self.beta

        return a * b / ((a + b) ** 2 * (a + b + 1))


@dataclass(frozen=True)
class Candidate:
    category: str
    observation: str
    occurrences: int
    posterior: Posterior
    efficiency: tuple[float, float, float] | None = None

    def prompt_record(self) -> dict:
        return {
            "category": self.category,
            "observation": self.observation,
            "occurrences": self.occurrences,
        }


def rank_candidates(
    candidates: list[Candidate],
    scores: list[float],
    *,
    efficiency_enabled: bool = False,
) -> list[Candidate]:
    """
    Rank by success; optionally compare efficiency within 1-point bands.
    Missing efficiency retains its position within the primary-score band.
    """
    ranked = sorted(
        zip(scores, candidates, strict=True),
        key=lambda pair: -pair[0],
    )
    result = []

    def band(pair: tuple[float, Candidate]) -> float:
        return round(pair[0], 2) if efficiency_enabled else pair[0]

    for _, group in groupby(ranked, key=band):
        tied = [candidate for _, candidate in group]

        if efficiency_enabled:
            measured = iter(
                sorted(
                    (c for c in tied if c.efficiency is not None),
                    key=lambda c: c.efficiency,
                    reverse=True,
                ),
            )

            tied = [
                next(measured) if c.efficiency is not None else c
                for c in tied
            ]

        result.extend(tied)

    return result


def thompson_rank(
    candidates: list[Candidate],
    rng: Random,
    *,
    efficiency_enabled: bool = False,
) -> list[Candidate]:
    scores = [
        rng.betavariate(c.posterior.alpha, c.posterior.beta)
        for c in candidates
    ]

    return rank_candidates(
        candidates,
        scores,
        efficiency_enabled=efficiency_enabled,
    )
