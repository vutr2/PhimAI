"""Service wiring and FastAPI dependencies. Adapters are constructed here, nowhere else."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from fastapi import Request
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from phimai.billing.factory import build_billing_service
from phimai.billing.service import BillingService
from phimai.caching.client import CacheCheck, create_cache_client
from phimai.core.config import Settings
from phimai.core.contracts import DependencyCheck
from phimai.execution.broker import BrokerCheck, create_broker_probe_client
from phimai.execution.jobs import AdmissionLimits, JobQueue
from phimai.identity.factory import build_identity_service
from phimai.identity.service import IdentityService
from phimai.orchestration.runs import RunService
from phimai.persistence.database import create_async_db_engine
from phimai.persistence.health import DatabaseCheck
from phimai.persistence.users import PostgresUserDirectory
from phimai.projects.service import ProjectService
from phimai.providers.contracts import ProviderSet
from phimai.providers.factory import build_providers
from phimai.storage.s3 import S3ObjectStore


@dataclass
class AppContainer:
    settings: Settings
    readiness_checks: Sequence[DependencyCheck]
    providers: ProviderSet | None = None
    identity: IdentityService | None = None
    projects: ProjectService | None = None
    billing: BillingService | None = None
    runs: RunService | None = None
    _engine: AsyncEngine | None = field(default=None, repr=False)
    _redis_clients: tuple[Redis, ...] = field(default=(), repr=False)

    async def aclose(self) -> None:
        if self.identity is not None:
            await self.identity.aclose()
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
    identity = build_identity_service(settings, PostgresUserDirectory(engine))
    # Without storage settings the project routes still work; upload/download answer 503.
    store = S3ObjectStore.from_settings(settings) if settings.storage_configured else None
    # The API never publishes to the broker: background work goes through the outbox (P03).
    jobs = JobQueue(
        AdmissionLimits(
            max_active_per_user=settings.queue_max_active_per_user,
            max_queue_depth=settings.queue_max_depth,
            retry_after_seconds=settings.queue_retry_after_seconds,
        )
    )
    billing = build_billing_service(settings, engine)
    return AppContainer(
        settings=settings,
        readiness_checks=(DatabaseCheck(engine), CacheCheck(cache), BrokerCheck(broker)),
        providers=providers,
        identity=identity,
        projects=ProjectService(engine, store, jobs),
        billing=billing,
        runs=RunService(engine, billing, jobs),
        _engine=engine,
        _redis_clients=(cache, broker),
    )


def get_container(request: Request) -> AppContainer:
    container: AppContainer = request.app.state.container
    return container
