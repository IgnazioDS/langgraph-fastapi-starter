"""Scope agent_messages to a tenant and give messages a stable order

Revision ID: 002
Revises: 001
Create Date: 2026-12-23

Before this revision agent_messages stored only session_id, so two tenants that used the
same session_id shared one history. Messages written in one transaction also had the same
created_at, which left their order undefined.
"""
from typing import Sequence, Union

from alembic import op

revision: str = "002"
down_revision: Union[str, None] = "001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Must come before any UPDATE: existing rows are numbered in physical order, which
    # is insertion order only while the table has never been rewritten.
    op.execute("ALTER TABLE agent_messages ADD COLUMN seq BIGINT GENERATED ALWAYS AS IDENTITY")
    op.execute("ALTER TABLE agent_messages ADD COLUMN tenant_id TEXT")

    # Assign messages whose session_id has exactly one tenant. More messages than that session
    # counted means another tenant wrote some before its session row was deleted by hand.
    op.execute("""
        UPDATE agent_messages m
        SET tenant_id = s.tenant_id
        FROM (
            SELECT session_id, MIN(tenant_id) AS tenant_id, MIN(message_count) AS counted
            FROM agent_sessions
            GROUP BY session_id
            HAVING COUNT(*) = 1
        ) s
        JOIN (
            SELECT session_id, COUNT(*) AS stored FROM agent_messages GROUP BY session_id
        ) c ON c.session_id = s.session_id
        WHERE m.session_id = s.session_id AND c.stored <= s.counted
    """)

    # The rest may belong to several tenants and nothing records which. Guessing would make
    # the leak permanent, so they are set aside for manual review instead.
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM agent_messages WHERE tenant_id IS NULL) THEN
                CREATE TABLE IF NOT EXISTS agent_messages_quarantine (
                    id UUID PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    metadata JSONB,
                    created_at TIMESTAMPTZ NOT NULL
                );
                INSERT INTO agent_messages_quarantine
                    SELECT id, session_id, role, content, metadata, created_at
                    FROM agent_messages WHERE tenant_id IS NULL;
                DELETE FROM agent_messages WHERE tenant_id IS NULL;
                RAISE WARNING 'Messages shared between tenants were moved to '
                    'agent_messages_quarantine. Review them, then drop the table.';
            END IF;
        END $$
    """)
    op.execute("""
        UPDATE agent_sessions s
        SET message_count = (
            SELECT COUNT(*) FROM agent_messages m
            WHERE m.session_id = s.session_id AND m.tenant_id = s.tenant_id
        )
    """)

    op.execute("ALTER TABLE agent_messages ALTER COLUMN tenant_id SET NOT NULL")
    op.execute("""
        ALTER TABLE agent_messages
        ADD CONSTRAINT agent_messages_session_fkey
        FOREIGN KEY (session_id, tenant_id)
        REFERENCES agent_sessions (session_id, tenant_id) ON DELETE CASCADE
    """)
    op.execute(
        "CREATE UNIQUE INDEX messages_history_idx "
        "ON agent_messages (tenant_id, session_id, seq)"
    )
    op.execute("DROP INDEX messages_session_idx")
    op.execute("DROP INDEX messages_created_idx")


def downgrade() -> None:
    # Quarantined messages stay in agent_messages_quarantine: putting them back would
    # expose them to every tenant that shares the session_id.
    op.execute("CREATE INDEX messages_session_idx ON agent_messages (session_id)")
    op.execute("CREATE INDEX messages_created_idx ON agent_messages (session_id, created_at)")
    op.execute("DROP INDEX messages_history_idx")
    op.execute("ALTER TABLE agent_messages DROP CONSTRAINT agent_messages_session_fkey")
    op.execute("ALTER TABLE agent_messages DROP COLUMN tenant_id")
    op.execute("ALTER TABLE agent_messages DROP COLUMN seq")
