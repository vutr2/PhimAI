"""Row-level-security scope for the runtime role.

Policies read ``phimai.user_id`` through ``phimai_current_user_id()``. The value is set with
``set_config(..., is_local => true)``, so PostgreSQL discards it at COMMIT or ROLLBACK: a pooled
connection never carries one request's identity into the next. Without a scope the setting is
empty, the function returns NULL and every owner-scoped policy matches no rows (fail closed).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

RLS_USER_SETTING = "phimai.user_id"


@asynccontextmanager
async def user_scope(engine: AsyncEngine, user_id: UUID) -> AsyncIterator[AsyncConnection]:
    """One transaction in which RLS sees ``user_id`` as the current user."""
    if not isinstance(user_id, UUID):
        raise TypeError("user_id must be a UUID derived server-side")
    async with engine.begin() as conn:
        await conn.execute(
            text("SELECT set_config(:name, :value, true)"),
            {"name": RLS_USER_SETTING, "value": str(user_id)},
        )
        yield conn
