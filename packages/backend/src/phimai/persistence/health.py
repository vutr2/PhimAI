"""Database readiness probe."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from phimai.core.errors import DependencyUnavailableError


class DatabaseCheck:
    """Healthy when Postgres answers and the pgvector extension exists (migrations applied)."""

    name = "postgres"

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def check(self) -> None:
        async with self._engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
            installed = await conn.scalar(
                text("SELECT count(*) FROM pg_extension WHERE extname = 'vector'")
            )
        if not installed:
            raise DependencyUnavailableError("pgvector extension missing; run migrations")
