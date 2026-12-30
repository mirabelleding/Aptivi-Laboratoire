import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import partial
from pathlib import Path

from aptivi.core import context
from aptivi.domain.acquire.requirements import valid_destination
from sqlalchemy import URL, Connection, Engine, MetaData, create_engine, event, inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import ConnectionPoolEntry

from .schema import jobs_metadata, memory_metadata, telemetry_metadata

ConnectListener = Callable[
    [sqlite3.Connection, ConnectionPoolEntry],
    None,
]

def _configure_jobs(conn: sqlite3.Connection) -> None:
    conn.create_function(
        "valid_application_destination",
        1,
        valid_destination,
        deterministic=True,
    )


def _initialize(
    conn: Connection,
    metadata: MetaData,
    wal: bool,
) -> None:
    if wal and conn.exec_driver_sql("PRAGMA journal_mode").scalar_one() != "wal":
        mode = conn.exec_driver_sql("PRAGMA journal_mode=WAL").scalar_one()

        if mode != "wal":
            raise RuntimeError("Could not enable SQLite WAL mode")

    # Registered views also appear in MetaData.tables.
    inspector = inspect(conn)
    missing = (
        set(metadata.tables)
        .difference(inspector.get_table_names())
    )

    if not missing or missing.issubset(inspector.get_view_names()):
        return

    # Only first-time setup needs a writer. Recheck after acquiring the lock.
    conn.commit()

    with conn.begin():
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        metadata.create_all(conn)


def _bootstrap(
    engine: Engine,
    metadata: MetaData,
    timeout: float,
    wal: bool,
) -> None:
    deadline = time.monotonic() + timeout

    while True:
        try:
            with engine.connect() as conn:
                _initialize(conn, metadata, wal)

            return

        except OperationalError as exc:
            # WAL transitions can fail before SQLite waits for busy_timeout.
            code = getattr(exc.orig, "sqlite_errorcode", 0) or 0
            remaining = deadline - time.monotonic()

            if (
                (code & 0xFF) not in {
                    sqlite3.SQLITE_BUSY,
                    sqlite3.SQLITE_LOCKED,
                }
                or remaining <= 0
            ):
                raise

            time.sleep(min(0.05, remaining))


def open_database(
    path: Path,
    *,
    metadata: MetaData,
    timeout: float,
    wal: bool = False,
    listeners: tuple[ConnectListener, ...] = (),
    read_only: bool = False,
) -> Engine:
    url = URL.create(
        "sqlite",
        database=str(path.absolute())
    )

    engine = create_engine(
        url,
        connect_args={"timeout": timeout},
    )

    try:
        for listener in (
            lambda conn, _: conn.execute("PRAGMA foreign_keys=ON").close(),
            *listeners,
        ):
            event.listen(engine, "connect", listener)

        if not read_only:
            _bootstrap(engine, metadata, timeout, wal)

    except BaseException:
        engine.dispose()
        raise

    return engine


@contextmanager
def connection(
    path: Path | str | None = None,
    **kwargs,
) -> Iterator[Connection]:
    engine = open_database(path, **kwargs)

    try:
        with engine.connect() as conn:
            yield conn

    finally:
        engine.dispose()


jobs_connection = partial(
    connection,
    path=context.JOBS_DB_PATH,
    metadata=jobs_metadata,
    listeners=(_configure_jobs,),
    timeout=10,
    wal=True,
)

memory_connection = partial(
    connection,
    path=context.MEMORY_DB_PATH,
    metadata=memory_metadata,
    timeout=30,
)

telemetry_connection = partial(
    connection,
    path=context.TELEMETRY_DB_PATH,
    metadata=telemetry_metadata,
    timeout=2,
    wal=True,
)