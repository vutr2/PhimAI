"""Create or update the local runtime login role. Local/test environments only.

Run after ``alembic upgrade head`` (the migration creates the ``phimai_app`` group role):

    python -m phimai.persistence.provision_runtime_role

Connects with ``PHIMAI_MIGRATION_DATABASE_URL`` (schema owner) and ensures the user named in
``PHIMAI_DATABASE_URL`` exists as a LOGIN role with that URL's password, no elevated attributes
and membership in ``phimai_app`` only. When ``PHIMAI_RELAY_DATABASE_URL`` is set, its user is
provisioned the same way with membership in ``phimai_system`` only (the outbox relay).
Hosted databases (staging/production) get their roles from the owner through the provider's
console; this command refuses to run there. Prints no secrets.
"""

from __future__ import annotations

import re
import sys
from urllib.parse import unquote, urlsplit

import psycopg
from psycopg import sql

from phimai.core.config import Environment, Settings, get_settings
from phimai.core.errors import ConfigurationError

# Role DDL is composed with psycopg's sql.SQL / sql.Identifier / sql.Literal, the safe
# composition API (identifiers and the password are quoted by psycopg). Semgrep's raw-query
# audit rule cannot see that, so it is suppressed line by line (nosemgrep).

GROUP_ROLE = "phimai_app"
SYSTEM_GROUP_ROLE = "phimai_system"  # outbox relay (migration 0004)
_GROUP_ROLES = frozenset({GROUP_ROLE, SYSTEM_GROUP_ROLE})
_ROLE_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
_ATTRIBUTES = "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS INHERIT"


def _libpq_url(url: str) -> str:
    return url.replace("postgresql+psycopg://", "postgresql://", 1)


def _ensure_login(conn: psycopg.Connection, url: str, group: str) -> str:
    """Create or update a LOGIN role from ``url`` with membership in ``group`` only."""
    parts = urlsplit(url)
    role = unquote(parts.username or "")
    password = unquote(parts.password or "")
    if not _ROLE_NAME.fullmatch(role) or role in _GROUP_ROLES:
        raise ConfigurationError("login role name must be a plain lowercase identifier")
    if len(password) < 16:
        raise ConfigurationError("login role password must be at least 16 characters")
    if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (group,)).fetchone():
        raise ConfigurationError("group role missing: run alembic upgrade head first")
    exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone()
    verb = "ALTER" if exists else "CREATE"
    # Passwords cannot be bind parameters in DDL; sql.Literal quotes the value safely.
    # nosemgrep: sqlalchemy-execute-raw-query
    conn.execute(
        sql.SQL("{} ROLE {} WITH {} PASSWORD {}").format(
            sql.SQL(verb), sql.Identifier(role), sql.SQL(_ATTRIBUTES), sql.Literal(password)
        )
    )
    for other in _GROUP_ROLES - {group}:  # membership in exactly one group
        # nosemgrep: sqlalchemy-execute-raw-query
        conn.execute(
            sql.SQL("REVOKE {} FROM {}").format(sql.Identifier(other), sql.Identifier(role))
        )
    # nosemgrep: sqlalchemy-execute-raw-query
    conn.execute(sql.SQL("GRANT {} TO {}").format(sql.Identifier(group), sql.Identifier(role)))
    return role


def provision(settings: Settings) -> list[str]:
    if settings.env not in {Environment.LOCAL, Environment.TEST}:
        raise ConfigurationError("runtime role provisioning is local/test only")
    if settings.migration_database_url is None:
        raise ConfigurationError("PHIMAI_MIGRATION_DATABASE_URL is required")
    owner_url = _libpq_url(settings.migration_database_url.get_secret_value())
    provisioned = []
    with psycopg.connect(owner_url, connect_timeout=5, autocommit=True) as conn:
        runtime = _ensure_login(conn, settings.database_url.get_secret_value(), GROUP_ROLE)
        provisioned.append(f"'{runtime}' (member of {GROUP_ROLE})")
        if settings.relay_database_url is not None:
            relay = _ensure_login(
                conn, settings.relay_database_url.get_secret_value(), SYSTEM_GROUP_ROLE
            )
            provisioned.append(f"'{relay}' (member of {SYSTEM_GROUP_ROLE})")
    return provisioned


def main() -> int:
    for line in provision(get_settings()):
        print(f"login role {line} is provisioned")  # noqa: T201
    return 0


if __name__ == "__main__":
    sys.exit(main())
