"""Alembic environment. Uses validated settings; never reads credentials from alembic.ini."""

from __future__ import annotations

from alembic import context
from sqlalchemy import create_engine, pool

from phimai.core.config import get_settings
from phimai.core.errors import ConfigurationError
from phimai.persistence.base import Base

target_metadata = Base.metadata


def _url() -> str:
    """Migrations run as the schema owner, never as the runtime role (P01)."""
    url = get_settings().migration_database_url
    if url is None:
        raise ConfigurationError("PHIMAI_MIGRATION_DATABASE_URL is required for migrations")
    return url.get_secret_value()


def run_migrations_offline() -> None:
    context.configure(
        url=_url(), target_metadata=target_metadata, literal_binds=True, compare_type=True
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_url(), poolclass=pool.NullPool, hide_parameters=True)
    try:
        with engine.connect() as connection:
            context.configure(
                connection=connection, target_metadata=target_metadata, compare_type=True
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
