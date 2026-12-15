"""User directory backed by PostgreSQL (migration 0002).

The runtime role cannot insert into ``users``; first sign-in goes through the SECURITY DEFINER
function ``phimai_resolve_user``, which only maps (provider, subject) to an internal UUID.
Reading a user row goes through RLS like every other private read.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine

from phimai.core.errors import DependencyUnavailableError
from phimai.persistence.rls import user_scope


@dataclass(frozen=True, slots=True)
class UserRecord:
    id: UUID
    identity_provider: str
    status: str
    created_at: datetime


class PostgresUserDirectory:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def resolve(self, provider: str, subject: str) -> UUID | None:
        """Internal user ID for an identity; creates the user on first sign-in.

        Returns None when the account exists but is disabled.
        """
        try:
            async with self._engine.begin() as conn:
                value = await conn.scalar(
                    text("SELECT phimai_resolve_user(:provider, :subject)"),
                    {"provider": provider, "subject": subject},
                )
        except (OperationalError, InterfaceError) as exc:
            raise DependencyUnavailableError("database unavailable during sign-in") from exc
        if value is None:
            return None
        return value if isinstance(value, UUID) else UUID(str(value))

    async def get(self, user_id: UUID) -> UserRecord | None:
        """The caller's own row. RLS returns nothing for any other user."""
        try:
            async with user_scope(self._engine, user_id) as conn:
                row = (
                    await conn.execute(
                        text(
                            "SELECT id, identity_provider, status, created_at "
                            "FROM users WHERE id = :id"
                        ),
                        {"id": user_id},
                    )
                ).one_or_none()
        except (OperationalError, InterfaceError) as exc:
            raise DependencyUnavailableError("database unavailable") from exc
        if row is None:
            return None
        return UserRecord(
            id=row.id,
            identity_provider=row.identity_provider,
            status=row.status,
            created_at=row.created_at,
        )
