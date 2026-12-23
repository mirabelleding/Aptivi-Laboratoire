from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from sqlite3 import Connection as SQLiteConnection

from alchemy_reflection import Database
from sqlalchemy import URL, Connection, event

from aptivi.acquisition.requirements import valid_destination
from aptivi.config.paths import PIPELINE_DB_PATH
from aptivi.runtime.security import private_directory
from aptivi.vacancies.schema import initialize_schema


def _configure_connection(conn: SQLiteConnection, _) -> None:
    conn.create_function(
        "valid_application_destination", 1, valid_destination,
        deterministic=True,
    )
    cursor = conn.cursor()

    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=10000")

    finally:
        cursor.close()


def open_pipeline_database(
    path: Path | str | None = None,
) -> Database:
    if path is None:
        path = PIPELINE_DB_PATH
        private_directory(path.parent)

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
        with db.engine.connect() as conn:
            conn.exec_driver_sql(
                "PRAGMA journal_mode=WAL"
            ).scalar_one()

        with db.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            initialize_schema(conn)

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
