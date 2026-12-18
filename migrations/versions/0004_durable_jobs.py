"""Durable jobs: operations, transactional outbox, job events (P03).

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-15

- ``operations``: one durable record per unit of background work, owned by a user (the tenant key,
  ADR 0007). Status follows handouts §13. ``fence`` grows on every claim, so a worker that lost
  its lease can never finish the operation (compare-and-swap on ``fence``). At most one active
  (queued or running) operation exists per (owner, task type, subject): repeats reuse it.
- ``outbox_events``: a dispatch request written in the same transaction as the domain change.
  It carries no payload: the relay builds the queue message from the operation row, so a message
  can only ever contain IDs (handouts §12) and the runtime role cannot forge one.
- ``job_events``: append-only lifecycle history per operation (for SSE replay in P10b).

Runtime role ``phimai_app`` (RLS, own rows only): reads and writes operations, inserts outbox
rows (it cannot read them), reads and inserts job events.

``phimai_system`` (new NOLOGIN group role, NOBYPASSRLS, no table privileges at all) may only
EXECUTE the narrow SECURITY DEFINER functions below. The outbox relay logs in as a member of it.
Those functions return IDs and statuses, never document text or file data.

Downgrade drops the three tables and the functions (local data loss by design). The role stays,
like ``phimai_app``: roles are cluster-wide.
"""

from collections.abc import Sequence

from alembic import op

# Static DDL: f-strings below interpolate only literals defined in this file (table and
# function names, policy expressions), never runtime input. Semgrep's formatted-SQL audit
# rules are therefore suppressed line by line (nosemgrep), not globally.

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OWN = "owner_id = phimai_current_user_id()"
_STATUSES = (
    "'queued', 'running', 'waiting_provider', 'waiting_approval', 'waiting_context', "
    "'succeeded', 'failed', 'cancelled', 'needs_review'"
)
_TERMINAL = "'succeeded', 'failed', 'cancelled', 'needs_review'"


_SYSTEM_FUNCTIONS = (
    "phimai_outbox_claim(integer, integer)",
    "phimai_outbox_mark_published(bigint, integer)",
    "phimai_outbox_mark_failed(bigint, integer, text, integer, integer)",
    "phimai_reap_expired_operations(integer)",
    "phimai_redispatch_stale_operations(integer, integer)",
    "phimai_dead_letter_count()",
)


def upgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'phimai_system') THEN
                CREATE ROLE phimai_system NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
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
                SELECT 1 FROM pg_roles WHERE rolname = 'phimai_system' AND (
                    rolcanlogin OR rolsuper OR rolcreatedb OR rolcreaterole
                    OR rolreplication OR rolbypassrls
                )
            ) THEN
                ALTER ROLE phimai_system
                    NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
            END IF;
        END
        $$;
        """
    )
    op.execute("GRANT USAGE ON SCHEMA public TO phimai_system")

    # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
    op.execute(
        f"""
        CREATE TABLE operations (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            owner_id uuid NOT NULL,
            project_id uuid,
            task_type text NOT NULL,
            subject_id uuid NOT NULL,
            expected_version integer,
            status text NOT NULL DEFAULT 'queued',
            attempts integer NOT NULL DEFAULT 0,
            max_attempts integer NOT NULL,
            fence bigint NOT NULL DEFAULT 0,
            lease_expires_at timestamptz,
            available_at timestamptz NOT NULL DEFAULT now(),
            last_error text,
            cancel_requested_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            finished_at timestamptz,
            CONSTRAINT pk_operations PRIMARY KEY (id),
            CONSTRAINT uq_operations_id_owner UNIQUE (id, owner_id),
            CONSTRAINT fk_operations_owner_id_users
                FOREIGN KEY (owner_id) REFERENCES users (id) ON DELETE CASCADE,
            CONSTRAINT fk_operations_project FOREIGN KEY (project_id, owner_id)
                REFERENCES projects (id, owner_id) ON DELETE CASCADE,
            CONSTRAINT ck_operations_task_type
                CHECK (task_type ~ '^phimai\\.[a-z_]+\\.[a-z_]+$'
                       AND char_length(task_type) <= 100),
            CONSTRAINT ck_operations_status CHECK (status IN ({_STATUSES})),
            CONSTRAINT ck_operations_attempts
                CHECK (attempts >= 0 AND max_attempts BETWEEN 1 AND 20
                       AND attempts <= max_attempts),
            CONSTRAINT ck_operations_expected_version
                CHECK (expected_version IS NULL OR expected_version >= 0),
            CONSTRAINT ck_operations_lease
                CHECK ((status = 'running') = (lease_expires_at IS NOT NULL)),
            CONSTRAINT ck_operations_finished
                CHECK ((status IN ({_TERMINAL})) = (finished_at IS NOT NULL)),
            CONSTRAINT ck_operations_last_error
                CHECK (last_error IS NULL OR last_error ~ '^[a-z0-9_]{{1,64}}$')
        )
        """
    )
    # One active operation per subject and task: duplicate requests reuse it.
    op.execute(
        "CREATE UNIQUE INDEX uq_operations_active_subject ON operations "
        "(owner_id, task_type, subject_id) WHERE status IN ('queued', 'running')"
    )
    op.execute(
        "CREATE INDEX ix_operations_running_lease ON operations (lease_expires_at) "
        "WHERE status = 'running'"
    )
    op.execute(
        "CREATE INDEX ix_operations_queued ON operations (available_at) WHERE status = 'queued'"
    )
    op.execute("CREATE INDEX ix_operations_owner_status ON operations (owner_id, status)")

    op.execute(
        """
        CREATE TABLE outbox_events (
            id bigint GENERATED ALWAYS AS IDENTITY,
            owner_id uuid NOT NULL,
            operation_id uuid NOT NULL,
            status text NOT NULL DEFAULT 'pending',
            attempts integer NOT NULL DEFAULT 0,
            available_at timestamptz NOT NULL DEFAULT now(),
            claimed_until timestamptz,
            published_at timestamptz,
            last_error text,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_outbox_events PRIMARY KEY (id),
            CONSTRAINT fk_outbox_events_operation FOREIGN KEY (operation_id, owner_id)
                REFERENCES operations (id, owner_id) ON DELETE CASCADE,
            CONSTRAINT ck_outbox_events_status CHECK (status IN ('pending', 'published', 'dead')),
            CONSTRAINT ck_outbox_events_published
                CHECK ((status = 'published') = (published_at IS NOT NULL)),
            CONSTRAINT ck_outbox_events_attempts CHECK (attempts >= 0),
            CONSTRAINT ck_outbox_events_last_error
                CHECK (last_error IS NULL OR last_error ~ '^[a-z0-9_]{1,64}$')
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_outbox_events_pending ON outbox_events (id) WHERE status = 'pending'"
    )
    op.execute("CREATE INDEX ix_outbox_events_operation ON outbox_events (operation_id, id)")

    op.execute(
        """
        CREATE TABLE job_events (
            id bigint GENERATED ALWAYS AS IDENTITY,
            owner_id uuid NOT NULL,
            operation_id uuid NOT NULL,
            kind text NOT NULL,
            status text NOT NULL,
            detail jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_job_events PRIMARY KEY (id),
            CONSTRAINT fk_job_events_operation FOREIGN KEY (operation_id, owner_id)
                REFERENCES operations (id, owner_id) ON DELETE CASCADE,
            CONSTRAINT ck_job_events_kind CHECK (kind ~ '^[a-z_]{1,40}$'),
            CONSTRAINT ck_job_events_detail CHECK (octet_length(detail::text) <= 2048)
        )
        """
    )
    op.execute("CREATE INDEX ix_job_events_operation ON job_events (operation_id, id)")
    op.execute("CREATE INDEX ix_job_events_owner ON job_events (owner_id, id)")

    # ---- RLS for the runtime role --------------------------------------------------------------
    for table in ("operations", "outbox_events", "job_events"):
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
    op.execute(
        f"CREATE POLICY operations_select_own ON operations FOR SELECT TO phimai_app USING ({_OWN})"
    )
    # New operations start queued and unclaimed; nobody can insert a pre-claimed one.
    op.execute(
        f"CREATE POLICY operations_insert_own ON operations FOR INSERT TO phimai_app WITH CHECK "
        f"({_OWN} AND status = 'queued' AND attempts = 0 AND fence = 0)"
    )
    op.execute(
        f"CREATE POLICY operations_update_own ON operations FOR UPDATE TO phimai_app "
        f"USING ({_OWN}) WITH CHECK ({_OWN})"
    )
    op.execute(
        f"CREATE POLICY outbox_events_insert_own ON outbox_events FOR INSERT TO phimai_app "
        f"WITH CHECK ({_OWN} AND status = 'pending' AND attempts = 0)"
    )
    # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
    op.execute(
        f"CREATE POLICY job_events_select_own ON job_events FOR SELECT TO phimai_app USING ({_OWN})"
    )
    op.execute(
        f"CREATE POLICY job_events_insert_own ON job_events FOR INSERT TO phimai_app "
        f"WITH CHECK ({_OWN})"
    )

    op.execute("GRANT SELECT, INSERT ON operations TO phimai_app")
    op.execute(
        "GRANT UPDATE (status, attempts, fence, lease_expires_at, available_at, last_error, "
        "cancel_requested_at, updated_at, finished_at) ON operations TO phimai_app"
    )
    op.execute("GRANT INSERT ON outbox_events TO phimai_app")
    op.execute("GRANT SELECT, INSERT ON job_events TO phimai_app")

    # ---- system functions (relay and reconciliation) -------------------------------------------
    # Fair batch: round-robin across owners (oldest event of each owner first), so one user's
    # backlog cannot starve the others. SKIP LOCKED + a claim lease make concurrent relays safe.
    # The claim condition is repeated in the locking query ("picked") on purpose: under READ
    # COMMITTED, a row another relay claimed and committed after our snapshot is re-checked only
    # against the WHERE clause of the query that locks it. Without it, two relays could claim and
    # publish the same event (reproduced by test_concurrent_relays_never_double_claim_under_stress).
    op.execute(
        """
        CREATE FUNCTION phimai_outbox_claim(p_limit integer, p_lease_seconds integer)
        RETURNS TABLE (event_id bigint, attempt integer, envelope jsonb)
        LANGUAGE sql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$
            WITH candidates AS (
                SELECT e.id, e.owner_id
                FROM public.outbox_events e
                WHERE e.status = 'pending' AND e.available_at <= now()
                  AND (e.claimed_until IS NULL OR e.claimed_until < now())
                ORDER BY e.id
                LIMIT least(greatest(p_limit, 1), 500) * 20
            ),
            ranked AS (
                SELECT c.id, row_number() OVER (PARTITION BY c.owner_id ORDER BY c.id) AS rn
                FROM candidates c
            ),
            picked AS (
                SELECT e.id
                FROM public.outbox_events e
                JOIN ranked r ON r.id = e.id
                WHERE e.status = 'pending' AND e.available_at <= now()
                  AND (e.claimed_until IS NULL OR e.claimed_until < now())
                ORDER BY r.rn, e.id
                LIMIT least(greatest(p_limit, 1), 500)
                FOR UPDATE OF e SKIP LOCKED
            ),
            claimed AS (
                UPDATE public.outbox_events e
                SET attempts = e.attempts + 1,
                    claimed_until = now() + make_interval(secs => greatest(p_lease_seconds, 1))
                FROM picked
                WHERE e.id = picked.id AND e.status = 'pending'
                  AND (e.claimed_until IS NULL OR e.claimed_until < now())
                RETURNING e.id, e.attempts, e.operation_id
            )
            -- The queue message: IDs only (TaskEnvelope v1), built from the operation row.
            SELECT c.id, c.attempts, jsonb_strip_nulls(jsonb_build_object(
            'schema_version', 1,
            'task_type', o.task_type,
            'operation_id', o.id,
            'job_id', o.subject_id,
            'tenant_id', o.owner_id,
            'project_id', o.project_id,
            'expected_version', o.expected_version))
            FROM claimed c
            JOIN public.operations o ON o.id = c.operation_id
            ORDER BY c.id
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION phimai_outbox_mark_published(p_event_id bigint, p_attempt integer)
        RETURNS boolean
        LANGUAGE sql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$
            WITH done AS (
                UPDATE public.outbox_events
                SET status = 'published', published_at = now(), claimed_until = NULL,
                    last_error = NULL
                WHERE id = p_event_id AND status = 'pending' AND attempts = p_attempt
                RETURNING 1
            )
            SELECT EXISTS (SELECT 1 FROM done)
        $$
        """
    )
    # A dispatch that keeps failing dead-letters its event and fails the still-queued operation.
    op.execute(
        """
        CREATE FUNCTION phimai_outbox_mark_failed(
            p_event_id bigint, p_attempt integer, p_error text, p_retry_seconds integer,
            p_max_attempts integer
        ) RETURNS text
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            v_attempts integer;
            v_operation uuid;
            v_owner uuid;
        BEGIN
            SELECT attempts, operation_id, owner_id INTO v_attempts, v_operation, v_owner
            FROM public.outbox_events
            WHERE id = p_event_id AND status = 'pending' AND attempts = p_attempt
            FOR UPDATE;
            IF NOT FOUND THEN
                RETURN 'stale';
            END IF;
            IF v_attempts >= p_max_attempts THEN
                UPDATE public.outbox_events
                SET status = 'dead', claimed_until = NULL, last_error = p_error
                WHERE id = p_event_id;
                UPDATE public.operations
                SET status = 'failed', last_error = 'dispatch_failed', finished_at = now(),
                    updated_at = now()
                WHERE id = v_operation AND status = 'queued';
                IF FOUND THEN
                    INSERT INTO public.job_events (owner_id, operation_id, kind, status)
                    VALUES (v_owner, v_operation, 'dead_lettered', 'failed');
                END IF;
                RETURN 'dead';
            END IF;
            UPDATE public.outbox_events
            SET claimed_until = NULL, last_error = p_error,
                available_at = now() + make_interval(secs => greatest(p_retry_seconds, 1))
            WHERE id = p_event_id;
            RETURN 'retry';
        END
        $$
        """
    )
    # Crash recovery: a running operation whose lease expired had a dead or stuck worker.
    op.execute(
        """
        CREATE FUNCTION phimai_reap_expired_operations(p_limit integer)
        RETURNS integer
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            v_op record;
            v_count integer := 0;
        BEGIN
            FOR v_op IN
                SELECT id, owner_id, attempts, max_attempts, cancel_requested_at
                FROM public.operations
                WHERE status = 'running' AND lease_expires_at < now()
                ORDER BY lease_expires_at
                LIMIT least(greatest(p_limit, 1), 1000)
                FOR UPDATE SKIP LOCKED
            LOOP
                IF v_op.cancel_requested_at IS NOT NULL THEN
                    UPDATE public.operations
                    SET status = 'cancelled', lease_expires_at = NULL, finished_at = now(),
                        updated_at = now(), last_error = 'lease_expired'
                    WHERE id = v_op.id;
                    INSERT INTO public.job_events (owner_id, operation_id, kind, status)
                    VALUES (v_op.owner_id, v_op.id, 'lease_expired', 'cancelled');
                ELSIF v_op.attempts >= v_op.max_attempts THEN
                    UPDATE public.operations
                    SET status = 'failed', lease_expires_at = NULL, finished_at = now(),
                        updated_at = now(), last_error = 'lease_expired'
                    WHERE id = v_op.id;
                    INSERT INTO public.job_events (owner_id, operation_id, kind, status)
                    VALUES (v_op.owner_id, v_op.id, 'dead_lettered', 'failed');
                ELSE
                    UPDATE public.operations
                    SET status = 'queued', lease_expires_at = NULL, available_at = now(),
                        updated_at = now(), last_error = 'lease_expired'
                    WHERE id = v_op.id;
                    INSERT INTO public.outbox_events (owner_id, operation_id)
                    VALUES (v_op.owner_id, v_op.id);
                    INSERT INTO public.job_events (owner_id, operation_id, kind, status)
                    VALUES (v_op.owner_id, v_op.id, 'lease_expired', 'queued');
                END IF;
                v_count := v_count + 1;
            END LOOP;
            RETURN v_count;
        END
        $$
        """
    )
    # Broker loss: a queued operation whose last dispatch was published long ago and was never
    # claimed (message lost, broker rebuilt) is dispatched again. Duplicates are harmless: only
    # one claim can win.
    op.execute(
        """
        CREATE FUNCTION phimai_redispatch_stale_operations(
            p_older_than_seconds integer, p_limit integer
        ) RETURNS integer
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            v_op record;
            v_count integer := 0;
        BEGIN
            FOR v_op IN
                SELECT o.id, o.owner_id
                FROM public.operations o
                WHERE o.status = 'queued' AND o.available_at <= now()
                  AND NOT EXISTS (
                      SELECT 1 FROM public.outbox_events e
                      WHERE e.operation_id = o.id
                        AND (e.status = 'pending' OR e.published_at >= now()
                             - make_interval(secs => greatest(p_older_than_seconds, 0)))
                  )
                ORDER BY o.available_at
                LIMIT least(greatest(p_limit, 1), 1000)
                FOR UPDATE OF o SKIP LOCKED
            LOOP
                INSERT INTO public.outbox_events (owner_id, operation_id)
                VALUES (v_op.owner_id, v_op.id);
                INSERT INTO public.job_events (owner_id, operation_id, kind, status)
                VALUES (v_op.owner_id, v_op.id, 'redispatched', 'queued');
                v_count := v_count + 1;
            END LOOP;
            RETURN v_count;
        END
        $$
        """
    )
    # Monitoring only: counts, no identifiers.
    op.execute(
        """
        CREATE FUNCTION phimai_dead_letter_count()
        RETURNS TABLE (failed_operations bigint, dead_events bigint)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT
                (SELECT count(*) FROM public.operations
                 WHERE status IN ('failed', 'needs_review')),
                (SELECT count(*) FROM public.outbox_events WHERE status = 'dead')
        $$
        """
    )
    # Admission control: global queue depth as a single number, callable by the runtime role.
    op.execute(
        """
        CREATE FUNCTION phimai_queue_depth() RETURNS bigint
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$ SELECT count(*) FROM public.operations WHERE status IN ('queued', 'running') $$
        """
    )

    for fn in (*_SYSTEM_FUNCTIONS, "phimai_queue_depth()"):
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
    for fn in _SYSTEM_FUNCTIONS:
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO phimai_system")
    op.execute("GRANT EXECUTE ON FUNCTION phimai_queue_depth() TO phimai_app")


def downgrade() -> None:
    for fn in (*_SYSTEM_FUNCTIONS, "phimai_queue_depth()"):
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(f"DROP FUNCTION IF EXISTS {fn}")
    for table in ("job_events", "outbox_events", "operations"):
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(f"DROP TABLE IF EXISTS {table}")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'phimai_system') THEN
                REVOKE USAGE ON SCHEMA public FROM phimai_system;
            END IF;
        END
        $$;
        """
    )
