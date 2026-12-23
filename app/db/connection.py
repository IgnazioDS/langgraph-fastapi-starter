import threading
from collections.abc import Generator
from contextlib import contextmanager

import psycopg2
from psycopg2.extensions import connection
from psycopg2.pool import ThreadedConnectionPool

from app.config import config


class PoolTimeoutError(RuntimeError):
    """No database connection became free within DATABASE_POOL_TIMEOUT seconds."""


_pool: ThreadedConnectionPool | None = None
# psycopg2's pool raises as soon as it is empty. The semaphore makes callers wait instead.
_slots: threading.BoundedSemaphore | None = None


def init_pool() -> None:
    """Initialize the connection pool. Called once at application startup."""
    global _pool, _slots
    _pool = ThreadedConnectionPool(
        minconn=1,
        maxconn=config.database_pool_size,
        dsn=config.database_url,
    )
    # psycopg2 also uses minconn as the number of idle connections it keeps. Raise it after
    # startup so connections are opened lazily but reused, not reopened on every request.
    _pool.minconn = config.database_pool_size
    _slots = threading.BoundedSemaphore(config.database_pool_size)


def close_pool() -> None:
    """Close all connections. Called once at application shutdown."""
    global _pool, _slots
    if _pool is not None:
        _pool.closeall()
        _pool = None
        _slots = None


def _is_alive(conn: connection) -> bool:
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
        conn.rollback()
        return True
    except psycopg2.Error:
        return False


def _checkout(pool: ThreadedConnectionPool) -> connection:
    """Borrow a live connection, discarding any that died while idle (e.g. a DB restart)."""
    while True:
        conn: connection = pool.getconn()
        # Terminates: each dead connection is dropped, and opening a new one to a
        # database that is down raises OperationalError.
        if _is_alive(conn):
            return conn
        pool.putconn(conn, close=True)


@contextmanager
def db_conn() -> Generator[connection, None, None]:
    """Context manager for database connections.

    Commits on clean exit, rolls back on exception, always releases the connection.
    This is the only way database connections are used in the rest of the codebase.

    This blocks. From async code, call it inside asyncio.to_thread().

    Usage:
        with db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(SOME_QUERY, {"param": value})
                result = cur.fetchone()
    """
    pool, slots = _pool, _slots
    if pool is None or slots is None:
        raise RuntimeError("Connection pool not initialized. Call init_pool() at startup.")
    if not slots.acquire(timeout=config.database_pool_timeout):
        raise PoolTimeoutError(
            f"No database connection available after {config.database_pool_timeout}s"
        )
    try:
        conn = _checkout(pool)
        try:
            yield conn
            conn.commit()
        except BaseException:
            if not conn.closed:
                conn.rollback()
            raise
        finally:
            # After close_pool() the connection is already closed, and putconn() would raise
            # and hide the original error.
            if not pool.closed:
                pool.putconn(conn)
    finally:
        slots.release()
