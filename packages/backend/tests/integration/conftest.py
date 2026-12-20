"""Shared fixtures for integration tests on the compose stack (local/test environments only).

``runtime`` is the API/worker role (RLS applies); ``owner`` is the schema owner, used only to
arrange fixtures and to clean up. Users created by a test are named ``<run_id>-...`` and deleted,
with everything they own (ON DELETE CASCADE), when the test ends.
"""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator, Iterator
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from phimai.core.config import Environment, Settings, get_settings
from phimai.persistence.database import create_async_db_engine
from phimai.persistence.users import PostgresUserDirectory


@pytest.fixture(scope="module")
def settings() -> Iterator[Settings]:
    get_settings.cache_clear()
    loaded = get_settings()
    if loaded.env not in {Environment.LOCAL, Environment.TEST}:
        pytest.fail("integration tests only run against local/test environments")
    if loaded.migration_database_url is None:
        pytest.fail("PHIMAI_MIGRATION_DATABASE_URL is required (run make env / see README)")
    yield loaded
    get_settings.cache_clear()


@pytest.fixture
def run_id() -> str:
    return "it-" + secrets.token_hex(6)


@pytest.fixture
async def runtime(settings: Settings) -> AsyncIterator[AsyncEngine]:
    engine = create_async_db_engine(settings)
    yield engine
    await engine.dispose()


@pytest.fixture
async def owner(settings: Settings, run_id: str) -> AsyncIterator[AsyncEngine]:
    assert settings.migration_database_url is not None
    engine = create_async_engine(settings.migration_database_url.get_secret_value())
    yield engine
    async with engine.begin() as conn:
        # Billing records are append-only; erasing a test user's rows needs the purge setting
        # (owner role only: the runtime role has no DELETE on them at all).
        await conn.execute(text("SELECT set_config('phimai.ledger_purge', 'allow', true)"))
        await conn.execute(
            text(
                "DELETE FROM audit_events WHERE user_id IN "
                "(SELECT id FROM users WHERE subject LIKE :p)"
            ),
            {"p": f"{run_id}%"},
        )
        await conn.execute(text("DELETE FROM users WHERE subject LIKE :p"), {"p": f"{run_id}%"})
    await engine.dispose()


@pytest.fixture
async def two_users(runtime: AsyncEngine, owner: AsyncEngine, run_id: str) -> tuple[UUID, UUID]:
    directory = PostgresUserDirectory(runtime)
    alice = await directory.resolve("test", f"{run_id}-alice")
    bob = await directory.resolve("test", f"{run_id}-bob")
    assert alice is not None
    assert bob is not None
    return alice, bob
