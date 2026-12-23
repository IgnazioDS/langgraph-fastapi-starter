import threading
import time
from concurrent.futures import ThreadPoolExecutor

import psycopg2
import pytest

from app.config import config
from app.db.connection import PoolTimeoutError, close_pool, db_conn, init_pool


def _backend_pid() -> int:
    with db_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT pg_backend_pid()")
        return int(cur.fetchone()[0])  # type: ignore[index]


@pytest.fixture
def small_pool(monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    monkeypatch.setattr(config, "database_pool_size", 2)
    monkeypatch.setattr(config, "database_pool_timeout", 5.0)
    close_pool()
    init_pool()
    yield
    monkeypatch.undo()
    close_pool()
    init_pool()


def test_callers_wait_for_a_free_connection(small_pool: None) -> None:
    def work(_: int) -> int:
        with db_conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT pg_sleep(0.05), pg_backend_pid()")
            return int(cur.fetchone()[1])  # type: ignore[index]

    with ThreadPoolExecutor(10) as executor:
        pids = list(executor.map(work, range(10)))
    assert len(set(pids)) == 2  # Bounded by the pool, and connections are reused


def test_exhausted_pool_times_out(small_pool: None, monkeypatch: pytest.MonkeyPatch) -> None:
    release = threading.Event()

    def hold() -> None:
        with db_conn():
            release.wait(5)

    with ThreadPoolExecutor(2) as executor:
        holders = [executor.submit(hold) for _ in range(2)]
        time.sleep(0.2)
        monkeypatch.setattr(config, "database_pool_timeout", 0.05)
        try:
            with pytest.raises(PoolTimeoutError), db_conn():
                pass
        finally:
            release.set()
        for holder in holders:
            holder.result()


def test_dead_connections_are_replaced(small_pool: None) -> None:
    pid = _backend_pid()
    admin = psycopg2.connect(config.database_url)
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute("SELECT pg_terminate_backend(%s)", (pid,))
    admin.close()
    time.sleep(0.1)
    assert _backend_pid() != pid


def test_error_rolls_back(small_pool: None) -> None:
    with pytest.raises(RuntimeError, match="stop"), db_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO agent_sessions (session_id, tenant_id) VALUES ('rollback', 'default')"
        )
        raise RuntimeError("stop")
    with db_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM agent_sessions")
        assert cur.fetchone() == (0,)
