from concurrent.futures import ThreadPoolExecutor

import pytest

from aptivi.vacancies.database import pipeline_connection
from aptivi.vacancies.observations import (
    DiscoveryRun,
    discovery_transaction,
)
from aptivi.vacancies.reconciliation import reconcile_batch

DIRECT = "https://job-boards.greenhouse.io/acme/jobs/123"
ALIAS = "https://www.linkedin.com/jobs/view/123456789"
OTHER = "https://job-boards.greenhouse.io/acme/jobs/456"


def test_run_counts_resolve_aliases_after_enrichment(pipeline_db):
    run = DiscoveryRun()

    with pipeline_connection() as conn:
        with conn.begin():
            reconcile_batch(conn, [
                {"url": OTHER},
                {"url": "https://example.org/jobs/old"},
            ])

        with discovery_transaction(conn, run) as batch:
            reconcile_batch(conn, [
                {"url": DIRECT, "application_url": DIRECT},
                {"url": DIRECT, "description": "Repeated"},
                {"url": ALIAS},
            ], batch=batch)

        with discovery_transaction(conn, run) as batch:
            reconcile_batch(conn, [
                {"url": DIRECT},
                {"url": OTHER},
            ], batch=batch)

        with conn.begin():
            # Enrichment and availability-only refreshes are not discovery.
            reconcile_batch(conn, [
                {"url": ALIAS, "application_url": DIRECT},
                {"url": "https://example.org/jobs/old"},
            ])
            assert run.summarize(conn) == {
                "discovered": 5,
                "source_urls": 3,
                "unique": 2,
                "new_inserts": 2,
                "existing_matches": 2,
                "identity_holds": 0,
            }


def test_run_counts_exclude_rolled_back_batches(pipeline_db):
    run = DiscoveryRun()

    with pipeline_connection() as conn:
        with (
            pytest.raises(RuntimeError),
            discovery_transaction(conn, run) as batch,
        ):
            reconcile_batch(conn, [{"url": DIRECT}], batch=batch)
            raise RuntimeError("rollback")

        with conn.begin():
            assert run.summarize(conn) == {
                "discovered": 0,
                "source_urls": 0,
                "unique": 0,
                "new_inserts": 0,
                "existing_matches": 0,
                "identity_holds": 0,
            }


def test_concurrent_discovery_and_unresolved_records(pipeline_db):
    run = DiscoveryRun()

    def discover(url: str) -> None:
        with (
            pipeline_connection() as conn,
            discovery_transaction(conn, run) as batch,
        ):
            reconcile_batch(conn, [
                {"url": url, "application_url": DIRECT},
            ], batch=batch)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(discover, [ALIAS, DIRECT, OTHER]))

    with pipeline_connection() as conn, conn.begin():
        assert run.summarize(conn) == {
            "discovered": 3,
            "source_urls": 3,
            "unique": 1,
            "new_inserts": 1,
            "existing_matches": 1,
            "identity_holds": 1,
        }


def test_hold_summary_excludes_unrelated_conflicts(pipeline_db):
    run = DiscoveryRun()
    historical = "https://job-boards.greenhouse.io/acme/jobs/789"

    with pipeline_connection() as conn:
        with conn.begin():
            reconcile_batch(conn, [
                {"url": historical, "application_url": DIRECT},
            ])

        with discovery_transaction(conn, run) as batch:
            reconcile_batch(conn, [
                {"url": DIRECT, "application_url": DIRECT},
            ], batch=batch)
            reconcile_batch(conn, [
                {"url": OTHER, "application_url": DIRECT},
            ], batch=batch, discovery=False)

        with conn.begin():
            summary = run.summarize(conn)
            assert summary["discovered"] == summary["unique"] == 1
            assert summary["identity_holds"] == 1

            summary = run.summarize(conn, attempted={historical})
            assert summary["identity_holds"] == 2
