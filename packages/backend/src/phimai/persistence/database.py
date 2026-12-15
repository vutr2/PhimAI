"""Engine factories. One driver (psycopg 3) serves both async API and sync worker code."""

from __future__ import annotations

from pydantic import SecretStr
from sqlalchemy import Engine, create_engine
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from phimai.core.config import Settings

_CONNECT_TIMEOUT_SECONDS = 5

# Other modules name the engine type through persistence, never through SQLAlchemy directly.
DatabaseEngine = AsyncEngine
DbConnection = AsyncConnection


def create_async_db_engine(settings: Settings) -> AsyncEngine:
    return create_async_engine(
        settings.database_url.get_secret_value(),
        pool_size=settings.db_pool_size,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"connect_timeout": _CONNECT_TIMEOUT_SECONDS},
    )


def create_task_db_engine(settings: Settings) -> AsyncEngine:
    """For one worker task run under ``asyncio.run``: no pool outlives the event loop."""
    return create_async_engine(
        settings.database_url.get_secret_value(),
        poolclass=NullPool,
        hide_parameters=True,
        connect_args={"connect_timeout": _CONNECT_TIMEOUT_SECONDS},
    )


def create_sync_db_engine(settings: Settings) -> Engine:
    return create_engine(
        settings.database_url.get_secret_value(),
        pool_size=settings.db_pool_size,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"connect_timeout": _CONNECT_TIMEOUT_SECONDS},
    )


def create_system_db_engine(url: SecretStr, *, pool_size: int = 2) -> AsyncEngine:
    """For the outbox relay and reconciliation: a ``phimai_system`` member, never the app role."""
    return create_async_engine(
        url.get_secret_value(),
        pool_size=pool_size,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"connect_timeout": _CONNECT_TIMEOUT_SECONDS},
    )
