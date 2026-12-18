"""Checks for the hosted (external) database (ADR 0003; docs/runbooks/supabase.md).

    uv run python scripts/check_external_db.py probe          # make db-check-external
    uv run python scripts/check_external_db.py confirm <ref>  # make migrate-external CONFIRM=...
    uv run python scripts/check_external_db.py roles <ref>    # make db-roles-external CONFIRM=...

``probe`` connects with each of the three URLs (migration owner, runtime, relay) and reports the
server and pgvector versions, TLS, the schema revision, and whether each role is what it should
be. ``confirm`` refuses unless <ref> is the Supabase project ref of the migration URL, so a
migration never runs against a project nobody named.

``roles`` creates or updates the runtime and relay login roles from their URLs, as the migration
owner, after ``confirm``. It sends a SCRAM verifier computed by libpq on this machine, never the
password itself, so no plaintext password reaches the server, its logs or a dashboard's query
history. Same attributes as the local provisioning (ADR 0007): LOGIN, no elevated attribute,
member of exactly one group role. Prints hosts, roles and versions; never a
password.
"""

from __future__ import annotations

import os
import re
import sys
from urllib.parse import unquote, urlsplit

import psycopg
from psycopg import sql

URLS = {
    "migration (owner)": "PHIMAI_EXTERNAL_MIGRATION_DATABASE_URL",
    "runtime": "PHIMAI_EXTERNAL_DATABASE_URL",
    "relay": "PHIMAI_EXTERNAL_RELAY_DATABASE_URL",
}
EXPECTED_GROUP = {"runtime": "phimai_app", "relay": "phimai_system"}
LOGIN_ROLES = {
    "PHIMAI_EXTERNAL_DATABASE_URL": "phimai_app",
    "PHIMAI_EXTERNAL_RELAY_DATABASE_URL": "phimai_system",
}
ROLE_ATTRIBUTES = "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS INHERIT"
# A hosted owner is not a superuser: it may not name SUPERUSER, REPLICATION or BYPASSRLS in ALTER
# ROLE, even to turn them off. An existing role is checked for them instead.
ALTER_ATTRIBUTES = "LOGIN NOCREATEDB NOCREATEROLE INHERIT"
_LOGIN_ROLE = re.compile(r"^phimai_[a-z0-9_]{1,50}$")


def _url(variable: str) -> str:
    value = os.environ.get(variable, "")
    if not value:
        raise SystemExit(f"{variable} is not set (PHIMAI_DB=external block in .env)")
    return value.replace("postgresql+psycopg://", "postgresql://", 1)


def _project_refs(url: str) -> set[str]:
    """Supabase names the project in the pooler user (role.<ref>) or the direct host."""
    parts = urlsplit(url)
    user, host = unquote(parts.username or ""), parts.hostname or ""
    refs = set()
    if "." in user:
        refs.add(user.split(".", 1)[1])
    if host.startswith("db.") and host.endswith(".supabase.co"):
        refs.add(host.split(".")[1])
    return refs


def _where(url: str) -> str:
    parts = urlsplit(url)
    role = unquote(parts.username or "").split(".", 1)[0]
    return f"{role}@{parts.hostname}:{parts.port or 5432}{parts.path}"


def confirm(expected: str) -> int:
    url = _url(URLS["migration (owner)"])
    refs = _project_refs(url)
    if not refs:
        raise SystemExit("no Supabase project ref found in PHIMAI_EXTERNAL_MIGRATION_DATABASE_URL")
    if expected not in refs:
        raise SystemExit("CONFIRM does not match the project ref of the migration URL: nothing run")
    print(f"migrating {_where(url)} (project {expected})")
    return 0


def roles(expected: str) -> int:
    confirm(expected)
    groups = set(LOGIN_ROLES.values())
    with psycopg.connect(
        _url(URLS["migration (owner)"]), connect_timeout=10, autocommit=True
    ) as conn:
        for variable, group in LOGIN_ROLES.items():
            url = _url(variable)
            parts = urlsplit(url)
            role = unquote(parts.username or "").split(".", 1)[0]
            password = unquote(parts.password or "")
            if expected not in _project_refs(url):
                raise SystemExit(f"{variable} points at another project: nothing changed")
            if not _LOGIN_ROLE.fullmatch(role) or role in groups:
                raise SystemExit(f"{variable}: the login role must be phimai_<name>")
            if len(password) < 24 or not password.isalnum():
                raise SystemExit(f"{variable}: use a generated password (24+ letters and digits)")
            if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (group,)).fetchone():
                raise SystemExit(f"group role {group} missing: run make migrate-external first")
            verifier = conn.pgconn.encrypt_password(
                password.encode(), role.encode(), b"scram-sha-256"
            ).decode()
            exists = conn.execute(
                "SELECT rolsuper OR rolreplication OR rolbypassrls FROM pg_roles "
                "WHERE rolname = %s",
                (role,),
            ).fetchone()
            if exists and exists[0]:
                raise SystemExit(
                    f"{role} has SUPERUSER, REPLICATION or BYPASSRLS; only a superuser can remove "
                    "them: nothing changed"
                )
            verb = "ALTER" if exists else "CREATE"
            attributes = ALTER_ATTRIBUTES if exists else ROLE_ATTRIBUTES
            # Identifiers and the verifier are quoted by psycopg's sql composition.
            # nosemgrep: sqlalchemy-execute-raw-query
            conn.execute(
                sql.SQL("{} ROLE {} WITH {} PASSWORD {}").format(
                    sql.SQL(verb),
                    sql.Identifier(role),
                    sql.SQL(attributes),
                    sql.Literal(verifier),
                )
            )
            for other in groups - {group}:  # membership in exactly one group
                # nosemgrep: sqlalchemy-execute-raw-query
                conn.execute(
                    sql.SQL("REVOKE {} FROM {}").format(sql.Identifier(other), sql.Identifier(role))
                )
            # nosemgrep: sqlalchemy-execute-raw-query
            conn.execute(
                sql.SQL("GRANT {} TO {}").format(sql.Identifier(group), sql.Identifier(role))
            )
            done = "created" if verb == "CREATE" else "updated"
            print(f"login role {role}: {done}, member of {group} only (SCRAM verifier)")
    return 0


def probe() -> int:
    failures = 0
    for label, variable in URLS.items():
        url = _url(variable)
        try:
            with psycopg.connect(url, connect_timeout=10, autocommit=True) as conn:
                row = conn.execute(
                    "SELECT current_user, current_setting('server_version'), "
                    "(SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid())"
                ).fetchone()
                if row is None:
                    raise SystemExit("the server returned no session details")
                user, version, ssl = row
                print(
                    f"{label}: connected as {user} to {_where(url)}; Postgres {version}; TLS {ssl}"
                )
                if label == "migration (owner)":
                    vector = conn.execute(
                        "SELECT default_version, installed_version FROM pg_available_extensions "
                        "WHERE name = 'vector'"
                    ).fetchone()
                    print(f"  pgvector available/installed: {vector}")
                    # Two steps: a query naming a missing table fails even in an untaken branch.
                    exists = conn.execute(
                        "SELECT to_regclass('public.alembic_version') IS NOT NULL"
                    ).fetchone()
                    revision = (
                        conn.execute(
                            "SELECT max(version_num) FROM public.alembic_version"
                        ).fetchone()
                        if exists and exists[0]
                        else None
                    )
                    print(
                        f"  schema revision: {revision[0] if revision else 'none (not migrated)'}"
                    )
                    roles = conn.execute(
                        "SELECT rolname FROM pg_roles WHERE rolname IN "
                        "('phimai_app', 'phimai_system', 'phimai_runtime', 'phimai_relay', "
                        "'anon', 'authenticated', 'service_role') ORDER BY rolname"
                    ).fetchall()
                    print(f"  roles present: {[r[0] for r in roles]}")
                else:
                    group = EXPECTED_GROUP[label]
                    attrs = conn.execute(
                        "SELECT rolsuper, rolbypassrls, pg_has_role(current_user, %s, 'member') "
                        "FROM pg_roles WHERE rolname = current_user",
                        (group,),
                    ).fetchone()
                    if attrs is None:
                        raise SystemExit("the login role is missing from pg_roles")
                    superuser, bypass, member = attrs
                    ok = not superuser and not bypass and member
                    failures += 0 if ok else 1
                    print(
                        f"  superuser={superuser} bypassrls={bypass} member of {group}={member}"
                        f" -> {'OK' if ok else 'WRONG'}"
                    )
        except psycopg.Error as exc:
            failures += 1
            print(f"{label}: cannot connect to {_where(url)}: {type(exc).__name__}: {exc}".strip())
    return 1 if failures else 0


def main() -> int:
    if len(sys.argv) >= 2 and sys.argv[1] == "probe":
        return probe()
    if len(sys.argv) == 3 and sys.argv[1] == "confirm":
        return confirm(sys.argv[2])
    if len(sys.argv) == 3 and sys.argv[1] == "roles":
        return roles(sys.argv[2])
    raise SystemExit("usage: check_external_db.py probe | confirm <ref> | roles <ref>")


if __name__ == "__main__":
    sys.exit(main())
