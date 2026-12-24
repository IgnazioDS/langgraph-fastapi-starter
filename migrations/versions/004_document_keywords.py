"""Add keyword search to documents

Revision ID: 004
Revises: 003
Create Date: 2026-12-24
"""
from typing import Sequence, Union

from alembic import op

revision: str = "004"
down_revision: Union[str, None] = "003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # PostgreSQL fills this in, for existing rows too, so nothing has to be ingested again.
    #
    # EXTENSION POINT: 'english' decides which word forms match ("rope" finds "ropes") and which
    # words are ignored. For documents in another language, change it here and in
    # SEARCH_DOCUMENTS. `SELECT cfgname FROM pg_ts_config` lists the languages.
    op.execute("""
        ALTER TABLE documents
        ADD COLUMN keywords tsvector
        GENERATED ALWAYS AS (to_tsvector('english', content)) STORED
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE documents DROP COLUMN keywords")
