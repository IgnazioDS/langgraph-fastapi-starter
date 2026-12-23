"""Add the documents table used for retrieval

Revision ID: 003
Revises: 002
Create Date: 2026-12-23
"""
from typing import Sequence, Union

from alembic import op

revision: str = "003"
down_revision: Union[str, None] = "002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # One row per chunk. source is the file the chunk came from.
    #
    # embedding has no fixed size, so any embedding model works without a migration.
    # Vectors from different models cannot be compared, which is why each row names its model.
    #
    # EXTENSION POINT: there is no vector index on purpose. Searches scan one tenant's rows
    # (found through the UNIQUE index) and are exact. An HNSW index applies the tenant filter
    # after the search, so it can return too few results. Add one when measurements call for
    # it: fix the column size, then see "Filtering" and "Iterative Index Scans" in the
    # pgvector README.
    op.execute("""
        CREATE TABLE documents (
            id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
            tenant_id TEXT NOT NULL,
            source TEXT NOT NULL,
            chunk_index INTEGER NOT NULL,
            content TEXT NOT NULL,
            embedding_model TEXT NOT NULL,
            embedding vector NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (tenant_id, source, chunk_index)
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE documents")
