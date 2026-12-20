from __future__ import annotations

from aptivi.config import loaders as config_loaders
from aptivi.vacancies.employers import normalize_employer


class EmployerExclusions:
    def __init__(self, search: dict | None = None):
        if search is None:
            search = config_loaders.load_search_config()
        self.names = frozenset(
            filter(
                None,
                map(
                    normalize_employer,
                    search.get("exclude_employers", []),
                ),
            )
        )

    def matches(self, *names: object) -> bool:
        return any(
            normalize_employer(name) in self.names
            for name in names
        )
