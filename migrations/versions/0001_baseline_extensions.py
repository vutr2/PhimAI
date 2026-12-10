"""Baseline: enable pgvector. Domain tables arrive with their owning phases (P01+).

Revision ID: 0001
Revises:
Create Date: 2026-12-05

Note: CREATE EXTENSION needs a privileged migration role. Runtime application roles (non-owner,
NOBYPASSRLS) are introduced in P01; the app must never run as the migration/owner role.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")


def downgrade() -> None:
    # Safe only while no table uses the vector type; later migrations depend on this revision.
    op.execute("DROP EXTENSION IF EXISTS vector")
