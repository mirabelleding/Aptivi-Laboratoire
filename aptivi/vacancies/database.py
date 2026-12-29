import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from sqlite3 import SQLITE_BUSY, SQLITE_LOCKED
from sqlite3 import Connection as SQLiteConnection

from alchemy_reflection import Database
from sqlalchemy import URL, Connection, event, inspect
from sqlalchemy.exc import OperationalError

from aptivi.config.paths import PIPELINE_DB_PATH
from aptivi.domain.acquire.requirements import valid_destination
from aptivi.runtime.security import ensure_private_directory
from aptivi.vacancies.schema import initialize_schema, metadata

_BUSY_TIMEOUT_MS = 10_000
_BOOTSTRAP_RETRY_INTERVAL = 0.05


def _configure_connection(conn: SQLiteConnection, _) -> None:
    conn.create_function(
        "valid_application_destination", 1, valid_destination,
        deterministic=True,
    )
    cursor = conn.cursor()

    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute(f"PRAGMA busy_timeout={_BUSY_TIMEOUT_MS}")

    finally:
        cursor.close()


def _bootstrap_database(db: Database) -> None:
    deadline = time.monotonic() + _BUSY_TIMEOUT_MS / 1_000

    while True:
        try:
            with db.engine.connect() as conn:
                mode = conn.exec_driver_sql(
                    "PRAGMA journal_mode",
                ).scalar_one()

                if mode != "wal":
                    mode = conn.exec_driver_sql(
                        "PRAGMA journal_mode=WAL",
                    ).scalar_one()

                    if mode != "wal":
                        raise RuntimeError(
                            "Could not enable SQLite WAL mode",
                        )

                if set(metadata.tables).issubset(
                    inspect(conn).get_table_names(),
                ):
                    return

                conn.commit()

                with conn.begin():
                    conn.exec_driver_sql("BEGIN IMMEDIATE")
                    initialize_schema(conn)

            return

        except OperationalError as exc:
            # WAL transitions can return SQLITE_BUSY before busy_timeout.
            code = getattr(exc.orig, "sqlite_errorcode", 0) or 0
            remaining = deadline - time.monotonic()

            if (
                (code & 0xFF) not in {SQLITE_BUSY, SQLITE_LOCKED}
                or remaining <= 0
            ):
                raise

            time.sleep(min(_BOOTSTRAP_RETRY_INTERVAL, remaining))


def open_pipeline_database(
    path: Path | str | None = None,
) -> Database:
    if path is None:
        path = PIPELINE_DB_PATH
        ensure_private_directory(path.parent)

    else:
        path = Path(path)
        path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

    db = Database(
        URL.create(
            "sqlite",
            database=str(path.absolute()),
        ),
    )

    event.listen(
        db.engine,
        "connect",
        _configure_connection,
    )

    try:
        _bootstrap_database(db)

    except BaseException:
        db.dispose()
        raise

    return db


@contextmanager
def pipeline_connection(
    path: Path | str | None = None,
) -> Iterator[Connection]:
    db = open_pipeline_database(path)

    try:
        with db.engine.connect() as conn:
            yield conn

    finally:
        db.dispose()
