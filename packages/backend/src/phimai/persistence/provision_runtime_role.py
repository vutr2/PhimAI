"""Create or update the local runtime login role. Local/test environments only.

Run after ``alembic upgrade head`` (the migration creates the ``phimai_app`` group role):

    python -m phimai.persistence.provision_runtime_role

Connects with ``PHIMAI_MIGRATION_DATABASE_URL`` (schema owner) and ensures the user named in
``PHIMAI_DATABASE_URL`` exists as a LOGIN role with that URL's password, no elevated attributes
and membership in ``phimai_app`` only. Hosted databases (staging/production) get their roles from
the owner through the provider's console; this command refuses to run there. Prints no secrets.
"""

from __future__ import annotations

import re
import sys
from urllib.parse import unquote, urlsplit

import psycopg
from psycopg import sql

from phimai.core.config import Environment, Settings, get_settings
from phimai.core.errors import ConfigurationError

GROUP_ROLE = "phimai_app"
_ROLE_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
_ATTRIBUTES = "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS INHERIT"


def _libpq_url(url: str) -> str:
    return url.replace("postgresql+psycopg://", "postgresql://", 1)


def provision(settings: Settings) -> str:
    if settings.env not in {Environment.LOCAL, Environment.TEST}:
        raise ConfigurationError("runtime role provisioning is local/test only")
    if settings.migration_database_url is None:
        raise ConfigurationError("PHIMAI_MIGRATION_DATABASE_URL is required")
    runtime = urlsplit(settings.database_url.get_secret_value())
    role = unquote(runtime.username or "")
    password = unquote(runtime.password or "")
    if not _ROLE_NAME.fullmatch(role) or role == GROUP_ROLE:
        raise ConfigurationError("runtime role name must be a plain lowercase identifier")
    if len(password) < 16:
        raise ConfigurationError("runtime role password must be at least 16 characters")

    owner_url = _libpq_url(settings.migration_database_url.get_secret_value())
    with psycopg.connect(owner_url, connect_timeout=5, autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone()
        if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (GROUP_ROLE,)).fetchone():
            raise ConfigurationError("group role missing: run alembic upgrade head first")
        verb = "ALTER" if exists else "CREATE"
        # Passwords cannot be bind parameters in DDL; sql.Literal quotes the value safely.
        conn.execute(
            sql.SQL("{} ROLE {} WITH {} PASSWORD {}").format(
                sql.SQL(verb),
                sql.Identifier(role),
                sql.SQL(_ATTRIBUTES),
                sql.Literal(password),
            )
        )
        conn.execute(
            sql.SQL("GRANT {} TO {}").format(sql.Identifier(GROUP_ROLE), sql.Identifier(role))
        )
    return role


def main() -> int:
    role = provision(get_settings())
    print(f"runtime role '{role}' is provisioned (member of {GROUP_ROLE})")  # noqa: T201
    return 0


if __name__ == "__main__":
    sys.exit(main())
