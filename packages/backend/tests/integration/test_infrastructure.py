"""Integration tests against real Postgres (pgvector) and both Redis instances.

Require the compose stack (`make up`) and settings exported from .env (the Makefile does this).
Refuse to run against anything but a local/test environment.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from redis.asyncio import Redis
from redis.exceptions import AuthenticationError, ResponseError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from phimai.caching.client import CacheCheck, create_cache_client
from phimai.core.config import Environment, Settings, get_settings
from phimai.execution.broker import BrokerCheck, create_broker_probe_client
from phimai.persistence.database import create_async_db_engine, create_sync_db_engine
from phimai.persistence.health import DatabaseCheck

pytestmark = pytest.mark.integration
REPO_ROOT = Path(__file__).resolve().parents[4]


@pytest.fixture(scope="module")
def settings() -> Iterator[Settings]:
    get_settings.cache_clear()
    loaded = get_settings()
    if loaded.env not in {Environment.LOCAL, Environment.TEST}:
        pytest.fail("integration tests only run against local/test environments")
    yield loaded
    get_settings.cache_clear()


@pytest.fixture
async def engine(settings: Settings) -> AsyncIterator[AsyncEngine]:
    db = create_async_db_engine(settings)
    yield db
    await db.dispose()


@pytest.fixture
async def cache(settings: Settings) -> AsyncIterator[Redis]:
    client = create_cache_client(settings)
    yield client
    await client.aclose()


@pytest.fixture
async def broker(settings: Settings) -> AsyncIterator[Redis]:
    client = create_broker_probe_client(settings)
    yield client
    await client.aclose()


async def _config(client: Redis, key: str) -> str:
    """CONFIG GET value as text (redis-py may return str or bytes depending on version)."""
    result = await client.config_get(key)
    values = {(k.decode() if isinstance(k, bytes) else k): v for k, v in result.items()}
    value = values[key]
    return value.decode() if isinstance(value, bytes) else str(value)


async def test_readiness_checks_pass_against_real_services(
    engine: AsyncEngine, cache: Redis, broker: Redis
) -> None:
    await DatabaseCheck(engine).check()
    await CacheCheck(cache).check()
    await BrokerCheck(broker).check()


async def test_pgvector_distance_query(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        distance = await conn.scalar(text("SELECT '[1,2,3]'::vector <-> '[1,2,4]'::vector"))
    assert distance == pytest.approx(1.0)


def test_migrations_roundtrip(settings: Settings) -> None:
    """Downgrade to base and upgrade to head on the local database.

    Since 0002 this deletes every local user and audit row (documented in the migration). The
    phimai_app role survives downgrade, so the runtime login role keeps its membership.
    """
    config = Config(str(REPO_ROOT / "alembic.ini"))
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    runtime = create_sync_db_engine(settings)
    try:
        with runtime.connect() as conn:
            # Membership and grants are restored: the runtime role reads (and RLS hides) rows.
            assert conn.scalar(text("SELECT count(*) FROM users")) == 0
    finally:
        runtime.dispose()


async def test_cache_and_broker_are_separate_with_correct_policies(
    cache: Redis, broker: Redis
) -> None:
    assert await _config(cache, "maxmemory-policy") == "allkeys-lfu"
    assert await _config(broker, "maxmemory-policy") == "noeviction"
    assert await _config(broker, "appendonly") == "yes"
    cache_id = (await cache.info("server"))["run_id"]
    broker_id = (await broker.info("server"))["run_id"]
    assert cache_id != broker_id


@pytest.mark.parametrize("url_field", ["redis_cache_url", "redis_broker_url"])
async def test_redis_rejects_unauthenticated_clients(settings: Settings, url_field: str) -> None:
    url = getattr(settings, url_field).get_secret_value()
    host_part = url.split("@", 1)[1]
    anonymous = Redis.from_url(f"redis://{host_part}", socket_timeout=2)
    try:
        with pytest.raises((AuthenticationError, ResponseError)):
            await anonymous.get("any-key")
    finally:
        await anonymous.aclose()
