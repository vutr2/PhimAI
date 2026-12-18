"""Hosted API roles get no access to our objects (ADR 0003: Supabase as Postgres only).

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-18

Supabase creates the Data API roles ``anon``, ``authenticated`` and ``service_role`` (the last
bypasses RLS), and its documented default privileges grant them every privilege on new tables,
sequences and functions that ``postgres`` creates in ``public``. Our SECURITY DEFINER functions
(user creation, the outbox relay) were protected by ``REVOKE ... FROM PUBLIC``, which does not
remove grants made to a role by name. With the Data API on, anyone holding the public anon key
could have called them.

For each of these roles that exists, this revokes everything on our tables, sequences, routines
and on the schema, and removes the default privileges of the migration role (per schema and
global), so tables created by later migrations are not granted either. On a database without
these roles (local Postgres) it does nothing. Alembic runs every migration in one transaction,
so a fresh hosted database never commits our objects with those grants.

The Data API is also disabled in the Supabase dashboard; this migration does not rely on it.
``tests/integration/test_database_privileges.py`` audits every grant on our objects.

Downgrade does nothing on purpose: re-granting would reopen the hole, and nothing depends on it.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Static SQL (no string formatting): one block per role, run only where the role exists.
REVOKE_HOSTED_API_ROLES = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON ALL TABLES IN SCHEMA public FROM anon;
        REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM anon;
        REVOKE ALL ON ALL ROUTINES IN SCHEMA public FROM anon;
        REVOKE ALL ON SCHEMA public FROM anon;
        ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM anon;
        ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM anon;
        ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON ROUTINES FROM anon;
        ALTER DEFAULT PRIVILEGES REVOKE ALL ON TABLES FROM anon;
        ALTER DEFAULT PRIVILEGES REVOKE ALL ON SEQUENCES FROM anon;
        ALTER DEFAULT PRIVILEGES REVOKE ALL ON ROUTINES FROM anon;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON ALL TABLES IN SCHEMA public FROM authenticated;
        REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM authenticated;
        REVOKE ALL ON ALL ROUTINES IN SCHEMA public FROM authenticated;
        REVOKE ALL ON SCHEMA public FROM authenticated;
        ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM authenticated;
        ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM authenticated;
        ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON ROUTINES FROM authenticated;
        ALTER DEFAULT PRIVILEGES REVOKE ALL ON TABLES FROM authenticated;
        ALTER DEFAULT PRIVILEGES REVOKE ALL ON SEQUENCES FROM authenticated;
        ALTER DEFAULT PRIVILEGES REVOKE ALL ON ROUTINES FROM authenticated;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
        REVOKE ALL ON ALL TABLES IN SCHEMA public FROM service_role;
        REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM service_role;
        REVOKE ALL ON ALL ROUTINES IN SCHEMA public FROM service_role;
        REVOKE ALL ON SCHEMA public FROM service_role;
        ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM service_role;
        ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM service_role;
        ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON ROUTINES FROM service_role;
        ALTER DEFAULT PRIVILEGES REVOKE ALL ON TABLES FROM service_role;
        ALTER DEFAULT PRIVILEGES REVOKE ALL ON SEQUENCES FROM service_role;
        ALTER DEFAULT PRIVILEGES REVOKE ALL ON ROUTINES FROM service_role;
    END IF;
END
$$;
"""


def upgrade() -> None:
    op.execute(REVOKE_HOSTED_API_ROLES)


def downgrade() -> None:
    pass  # intentionally irreversible: see the module docstring
