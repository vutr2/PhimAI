"""Identity and row-level security foundation (P01).

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-11

Creates:
- ``phimai_app``: NOLOGIN group role for runtime access. NOSUPERUSER, NOBYPASSRLS, owns nothing.
  Login roles (local: provisioned by ``python -m phimai.persistence.provision_runtime_role``;
  hosted: created by the owner) are granted membership. Roles are cluster-wide, so downgrade
  keeps the role and only revokes what this revision granted.
- ``users``: internal UUID per (identity provider, stable subject). No email or other personal
  data. One personal account per user: ``users.id`` is the tenant key (ADR 0007).
- ``audit_events``: append-only for the runtime role (SELECT/INSERT own rows only).
- ``phimai_current_user_id()``: reads the transaction-local ``phimai.user_id`` setting.
- ``phimai_resolve_user()``: SECURITY DEFINER, the only way the runtime role creates a user.

Tables are owned by the migration role. RLS is ENABLED but not FORCED, so the owner (used only by
migrations and by the narrow SECURITY DEFINER function) bypasses it; the runtime role never owns
tables and never has BYPASSRLS. Every future table must GRANT explicitly to ``phimai_app``.

Downgrade drops ``users`` and ``audit_events`` with all rows (local data loss by design).
"""

from collections.abc import Sequence

from alembic import op

# Static DDL: f-strings below interpolate only literals defined in this file (table and
# function names, policy expressions), never runtime input. Semgrep's formatted-SQL audit
# rules are therefore suppressed line by line (nosemgrep), not globally.

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'phimai_app') THEN
                CREATE ROLE phimai_app NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
                    NOREPLICATION NOBYPASSRLS;
            END IF;
        END
        $$;
        """
    )
    # Re-assert the group role's attributes only if it pre-existed with other settings. Changing
    # SUPERUSER, REPLICATION or BYPASSRLS needs a superuser even to turn them off, and a hosted
    # owner (Supabase's postgres) is not one; a role just created above already has them off.
    # A pre-existing role with elevated attributes still fails the migration there (fail closed).
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM pg_roles WHERE rolname = 'phimai_app' AND (
                    rolcanlogin OR rolsuper OR rolcreatedb OR rolcreaterole
                    OR rolreplication OR rolbypassrls
                )
            ) THEN
                ALTER ROLE phimai_app
                    NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
            END IF;
        END
        $$;
        """
    )
    op.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
    op.execute("GRANT USAGE ON SCHEMA public TO phimai_app")

    op.execute(
        """
        CREATE TABLE users (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            identity_provider text NOT NULL,
            subject text NOT NULL,
            status text NOT NULL DEFAULT 'active',
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_users PRIMARY KEY (id),
            CONSTRAINT uq_users_identity UNIQUE (identity_provider, subject),
            CONSTRAINT ck_users_identity_provider
                CHECK (identity_provider IN ('descope', 'test')),
            CONSTRAINT ck_users_subject CHECK (subject ~ '^[A-Za-z0-9_-]{1,128}$'),
            CONSTRAINT ck_users_status CHECK (status IN ('active', 'disabled'))
        )
        """
    )
    op.execute(
        """
        CREATE TABLE audit_events (
            id bigint GENERATED ALWAYS AS IDENTITY,
            occurred_at timestamptz NOT NULL DEFAULT now(),
            user_id uuid,
            action text NOT NULL,
            request_id text,
            detail jsonb NOT NULL DEFAULT '{}'::jsonb,
            CONSTRAINT pk_audit_events PRIMARY KEY (id),
            CONSTRAINT fk_audit_events_user_id_users
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE SET NULL,
            CONSTRAINT ck_audit_events_action
                CHECK (action ~ '^[a-z_]+(\\.[a-z_]+)+$' AND char_length(action) <= 64),
            CONSTRAINT ck_audit_events_request_id CHECK (char_length(request_id) <= 128),
            CONSTRAINT ck_audit_events_detail
                CHECK (jsonb_typeof(detail) = 'object' AND pg_column_size(detail) <= 4096)
        )
        """
    )
    op.execute("CREATE INDEX ix_audit_events_user_id ON audit_events (user_id, occurred_at)")

    op.execute(
        """
        CREATE FUNCTION phimai_current_user_id() RETURNS uuid
        LANGUAGE sql STABLE PARALLEL SAFE
        SET search_path = pg_catalog
        AS $$ SELECT NULLIF(current_setting('phimai.user_id', true), '')::uuid $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION phimai_resolve_user(p_provider text, p_subject text) RETURNS uuid
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            v_id uuid;
            v_status text;
        BEGIN
            INSERT INTO public.users (identity_provider, subject)
            VALUES (p_provider, p_subject)
            ON CONFLICT (identity_provider, subject) DO NOTHING
            RETURNING id INTO v_id;
            IF v_id IS NOT NULL THEN
                INSERT INTO public.audit_events (user_id, action)
                VALUES (v_id, 'user.created');
                RETURN v_id;
            END IF;
            SELECT id, status INTO v_id, v_status
            FROM public.users
            WHERE identity_provider = p_provider AND subject = p_subject;
            IF v_status <> 'active' THEN
                RETURN NULL;
            END IF;
            RETURN v_id;
        END
        $$
        """
    )
    for fn in ("phimai_current_user_id()", "phimai_resolve_user(text, text)"):
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO phimai_app")

    op.execute("ALTER TABLE users ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE audit_events ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY users_select_own ON users FOR SELECT TO phimai_app "
        "USING (id = phimai_current_user_id())"
    )
    op.execute(
        "CREATE POLICY audit_events_select_own ON audit_events FOR SELECT TO phimai_app "
        "USING (user_id = phimai_current_user_id())"
    )
    op.execute(
        "CREATE POLICY audit_events_insert_own ON audit_events FOR INSERT TO phimai_app "
        "WITH CHECK (user_id = phimai_current_user_id())"
    )
    # Least privilege: no INSERT/UPDATE/DELETE on users, no UPDATE/DELETE on audit_events.
    op.execute("GRANT SELECT ON users TO phimai_app")
    op.execute("GRANT SELECT, INSERT ON audit_events TO phimai_app")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS audit_events")
    op.execute("DROP TABLE IF EXISTS users")
    op.execute("DROP FUNCTION IF EXISTS phimai_resolve_user(text, text)")
    op.execute("DROP FUNCTION IF EXISTS phimai_current_user_id()")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'phimai_app') THEN
                REVOKE USAGE ON SCHEMA public FROM phimai_app;
            END IF;
        END
        $$;
        """
    )
    # The role itself stays: it is cluster-wide and login roles keep their membership.
