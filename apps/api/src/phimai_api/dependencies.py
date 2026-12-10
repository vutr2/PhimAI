"""Service wiring and FastAPI dependencies. Adapters are constructed here, nowhere else."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from fastapi import Request
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from phimai.caching.client import CacheCheck, create_cache_client
from phimai.core.config import Settings
from phimai.core.contracts import DependencyCheck
from phimai.execution.broker import BrokerCheck, create_broker_probe_client
from phimai.persistence.database import create_async_db_engine
from phimai.persistence.health import DatabaseCheck
from phimai.providers.contracts import ProviderSet
from phimai.providers.factory import build_providers


@dataclass
class AppContainer:
    settings: Settings
    readiness_checks: Sequence[DependencyCheck]
    providers: ProviderSet | None = None
    _engine: AsyncEngine | None = field(default=None, repr=False)
    _redis_clients: tuple[Redis, ...] = field(default=(), repr=False)

    async def aclose(self) -> None:
        for client in self._redis_clients:
            await client.aclose()
        if self._engine is not None:
            await self._engine.dispose()


def build_container(settings: Settings) -> AppContainer:
    """Build real adapters. Readiness covers essential dependencies only, not AI providers."""
    providers = build_providers(settings)  # fails closed for live/unapproved modes
    engine = create_async_db_engine(settings)
    cache = create_cache_client(settings)
    broker = create_broker_probe_client(settings)
    return AppContainer(
        settings=settings,
        readiness_checks=(DatabaseCheck(engine), CacheCheck(cache), BrokerCheck(broker)),
        providers=providers,
        _engine=engine,
        _redis_clients=(cache, broker),
    )


def get_container(request: Request) -> AppContainer:
    container: AppContainer = request.app.state.container
    return container
