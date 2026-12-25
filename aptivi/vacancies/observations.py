from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from threading import Lock

from sqlalchemy import Connection, select

from aptivi.vacancies.schema import identity_holds, job_sources


def _url_batches(urls: Iterable[str]) -> Iterator[list[str]]:
    values = list(urls)

    for start in range(0, len(values), 500):
        yield values[start:start + 500]


def held_source_urls(
    conn: Connection,
    urls: Iterable[str],
) -> set[str]:
    return {
        url
        for batch in _url_batches(urls)
        for url in conn.scalars(
            select(identity_holds.c.source_url)
            .where(identity_holds.c.source_url.in_(batch)),
        )
    }


@dataclass
class DiscoveryBatch:
    discovered: int = 0
    urls: set[str] = field(default_factory=set)
    refreshed_urls: set[str] = field(default_factory=set)
    new: int = 0
    existing: int = 0


class DiscoveryRun:

    def __init__(self):
        self._totals = DiscoveryBatch()
        self._lock = Lock()

    def record(self, batch: DiscoveryBatch) -> None:
        with self._lock:
            self._totals.discovered += batch.discovered
            self._totals.urls.update(batch.urls)
            self._totals.refreshed_urls.update(batch.refreshed_urls)
            self._totals.new += batch.new
            self._totals.existing += batch.existing

    def summarize(
        self,
        conn: Connection,
        attempted: Iterable[str] = (),
    ) -> dict[str, int]:
        """Resolve observed URLs against final identities, after enrichment."""
        totals = self._totals
        resolved = set()
        held = held_source_urls(
            conn,
            totals.urls | totals.refreshed_urls | set(attempted),
        )

        for urls in _url_batches(totals.urls - held):
            resolved.update(
                conn.scalars(
                    select(job_sources.c.job_id)
                    .where(job_sources.c.source_url.in_(urls))
                    .distinct(),
                ),
            )

        return {
            "discovered": totals.discovered,
            "source_urls": len(totals.urls),
            "unique": len(resolved),
            "new_inserts": totals.new,
            "existing_matches": totals.existing,
            "identity_holds": len(held),
        }


@contextmanager
def discovery_transaction(
    conn: Connection,
    run: DiscoveryRun | None,
) -> Iterator[DiscoveryBatch | None]:
    batch = DiscoveryBatch() if run is not None else None

    with conn.begin():
        yield batch

    if run is not None and batch is not None:
        run.record(batch)
