"""Upgrades a populated 001 database, in a database of its own."""

from collections.abc import Iterator
from urllib.parse import urlsplit, urlunsplit

import psycopg2
import pytest
from alembic import command

from app.config import config
from tests.conftest import alembic_config, create_database


@pytest.fixture
def database(monkeypatch: pytest.MonkeyPatch) -> Iterator[psycopg2.extensions.connection]:
    parts = urlsplit(config.database_url)
    url = urlunsplit(parts._replace(path=f"{parts.path}_migrations"))
    create_database(url)
    monkeypatch.setattr(config, "database_url_override", url)
    command.downgrade(alembic_config(), "base")
    conn = psycopg2.connect(url)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS agent_messages_quarantine")
    yield conn
    conn.close()


def test_002_attributes_orders_and_quarantines(
    database: psycopg2.extensions.connection,
) -> None:
    command.upgrade(alembic_config(), "001")
    cur = database.cursor()
    cur.execute("""
        INSERT INTO agent_sessions (session_id, tenant_id, message_count)
        VALUES ('solo', 'a', 2), ('shared', 'a', 4), ('shared', 'b', 4), ('orphan', 'a', 0)
    """)
    # One statement, so both rows get the same created_at, as the old code produced
    cur.execute("""
        INSERT INTO agent_messages (session_id, role, content)
        VALUES ('solo', 'user', 'q'), ('solo', 'assistant', 'a'),
               ('shared', 'user', 'whose?'), ('shared', 'assistant', 'unknown'),
               ('orphan', 'user', 'tenant b, session row deleted')
    """)

    command.upgrade(alembic_config(), "002")

    cur.execute("SELECT tenant_id, session_id, content FROM agent_messages ORDER BY seq")
    assert cur.fetchall() == [("a", "solo", "q"), ("a", "solo", "a")]
    cur.execute("SELECT content FROM agent_messages_quarantine ORDER BY content")
    assert cur.fetchall() == [
        ("tenant b, session row deleted",),
        ("unknown",),
        ("whose?",),
    ]
    cur.execute("SELECT session_id, tenant_id, message_count FROM agent_sessions ORDER BY 1, 2")
    assert cur.fetchall() == [
        ("orphan", "a", 0),
        ("shared", "a", 0),
        ("shared", "b", 0),
        ("solo", "a", 2),
    ]

    command.downgrade(alembic_config(), "001")
    cur.execute("SELECT COUNT(*) FROM agent_messages")
    assert cur.fetchone() == (2,)


def test_002_on_an_empty_database_creates_no_quarantine_table(
    database: psycopg2.extensions.connection,
) -> None:
    command.upgrade(alembic_config(), "head")
    cur = database.cursor()
    cur.execute("SELECT to_regclass('agent_messages_quarantine')")
    assert cur.fetchone() == (None,)
