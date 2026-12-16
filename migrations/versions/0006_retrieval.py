"""Lexical search for retrieval (P05): a full-text vector on published chunks.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-16

PostgreSQL has no Vietnamese text-search configuration. ``simple`` lowercases and splits on
punctuation and spaces, which keeps Vietnamese syllables with their diacritics (``ma``, ``má``
and ``mà`` stay distinct) and applies no stemming or stop words; the query side drops common
function words (rag/search.py). The column is generated, so it can never disagree with the text.

Vector search stays an exact scan inside one project and one pinned index version, so the scope
filters apply before any ranking (handouts §7). An approximate (HNSW) index would filter after
ranking; add one per model only when measured project sizes need it.

Downgrade drops the column and index (no data loss: it is derived).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE document_chunks ADD COLUMN body_tsv tsvector "
        "GENERATED ALWAYS AS (to_tsvector('simple', body)) STORED"
    )
    op.execute(
        "CREATE INDEX ix_document_chunks_body_tsv ON document_chunks USING gin (body_tsv) "
        "WHERE status = 'published'"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_document_chunks_body_tsv")
    op.execute("ALTER TABLE document_chunks DROP COLUMN IF EXISTS body_tsv")
