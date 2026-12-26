"""Film runs, plans, quality reports, decisions and LangGraph checkpoints (P07, ADR 0014).

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-20

- ``production_runs``: one FilmGraph thread per run (thread id = run id), with the brief, the
  status shown to the owner, the current plan and quote, the holds, and a fenced lease. Only
  one worker may advance a run at a time. There is at most one active run per project.
- ``project_plans``: the Director's structured plans, versioned per project. A plan is written
  once per ``(run, attempt)``, so replaying a node never adds a version.
- ``quality_reports``: Verifier results, once per ``(run, plan version, stage)``.
- ``run_decisions``: the owner's approve, revise or cancel decisions. Each is queued as its own
  durable operation and applied once.
- ``run_events``: progress steps for the Studio, written once per ``(run, step, attempt,
  state)``.
- LangGraph checkpoint tables, from ``langgraph-checkpoint-postgres`` 3.3.0
  (``BasePostgresSaver.MIGRATIONS``, versions 0 to 9), created here instead of by ``setup()``
  at runtime. The library's ``CREATE INDEX CONCURRENTLY`` cannot run inside a transaction; on
  these new, empty tables a plain index is equivalent. ``checkpoint_migrations`` records every
  version, so the library never migrates by itself. A unit test fails if the pinned library
  adds a migration. Checkpoints are keyed by thread id, not owner: graph code reaches a thread
  only after reading its run through RLS. The state holds IDs and statuses, never documents,
  binaries or secrets.
- RLS that is explicit everywhere. Supabase enables RLS on every new table in ``public`` (its
  ``rls_auto_enable`` event trigger), so a table meant to be reachable without a per-user policy
  needs one stated here. That covers the checkpoint tables and P06's company-wide
  ``billing_daily_costs``. The application role gets a permissive policy on exactly those, and
  the privilege test checks that every table the role can reach has RLS and a policy.

Downgrade drops these tables (local data loss by design).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RUN_TABLES = ("production_runs", "project_plans", "quality_reports", "run_decisions", "run_events")
CHECKPOINT_TABLES = (
    "checkpoints",
    "checkpoint_blobs",
    "checkpoint_writes",
    "checkpoint_migrations",
)
CHECKPOINT_VERSIONS = 10  # len(BasePostgresSaver.MIGRATIONS) in langgraph-checkpoint-postgres 3.3.0


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE production_runs (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            owner_id uuid NOT NULL,
            project_id uuid NOT NULL,
            status text NOT NULL DEFAULT 'preproduction',
            brief jsonb NOT NULL,
            plan_version integer,
            quote_id uuid,
            preproduction_hold_id uuid,
            production_hold_id uuid,
            failure_note text,
            graph_fence bigint NOT NULL DEFAULT 0,
            graph_lease_until timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_production_runs PRIMARY KEY (id),
            CONSTRAINT uq_production_runs_id_owner UNIQUE (id, owner_id),
            CONSTRAINT fk_production_runs_project FOREIGN KEY (project_id, owner_id)
                REFERENCES projects (id, owner_id) ON DELETE CASCADE,
            CONSTRAINT ck_production_runs_status CHECK (status IN (
                'preproduction', 'awaiting_approval', 'producing', 'completed',
                'needs_review', 'failed', 'cancelled')),
            CONSTRAINT ck_production_runs_brief
                CHECK (jsonb_typeof(brief) = 'object' AND pg_column_size(brief) <= 16384),
            CONSTRAINT ck_production_runs_plan_version
                CHECK (plan_version IS NULL OR plan_version >= 1),
            CONSTRAINT ck_production_runs_note
                CHECK (failure_note IS NULL OR char_length(failure_note) <= 300)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_production_runs_active ON production_runs (project_id) "
        "WHERE status IN ('preproduction', 'awaiting_approval', 'producing')"
    )
    op.execute("CREATE INDEX ix_production_runs_owner ON production_runs (owner_id, created_at)")

    op.execute(
        """
        CREATE TABLE project_plans (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            owner_id uuid NOT NULL,
            project_id uuid NOT NULL,
            run_id uuid NOT NULL,
            attempt integer NOT NULL,
            version integer NOT NULL,
            status text NOT NULL DEFAULT 'draft',
            plan jsonb NOT NULL,
            production jsonb,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_project_plans PRIMARY KEY (id),
            CONSTRAINT uq_project_plans_version UNIQUE (project_id, version),
            CONSTRAINT uq_project_plans_attempt UNIQUE (run_id, attempt),
            CONSTRAINT fk_project_plans_run FOREIGN KEY (run_id, owner_id)
                REFERENCES production_runs (id, owner_id) ON DELETE CASCADE,
            CONSTRAINT ck_project_plans_numbers CHECK (attempt >= 1 AND version >= 1),
            CONSTRAINT ck_project_plans_status CHECK (status IN
                ('draft', 'verified', 'rejected', 'approved', 'superseded')),
            CONSTRAINT ck_project_plans_size CHECK (
                jsonb_typeof(plan) = 'object' AND pg_column_size(plan) <= 262144
                AND (production IS NULL OR pg_column_size(production) <= 262144)
            )
        )
        """
    )

    op.execute(
        """
        CREATE TABLE quality_reports (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            owner_id uuid NOT NULL,
            run_id uuid NOT NULL,
            plan_version integer NOT NULL,
            stage text NOT NULL,
            approved boolean NOT NULL,
            issues jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_quality_reports PRIMARY KEY (id),
            CONSTRAINT uq_quality_reports_stage UNIQUE (run_id, plan_version, stage),
            CONSTRAINT fk_quality_reports_run FOREIGN KEY (run_id, owner_id)
                REFERENCES production_runs (id, owner_id) ON DELETE CASCADE,
            CONSTRAINT ck_quality_reports_stage CHECK (stage IN ('plan', 'final')),
            CONSTRAINT ck_quality_reports_issues CHECK (
                jsonb_typeof(issues) = 'array' AND pg_column_size(issues) <= 65536
            )
        )
        """
    )

    op.execute(
        """
        CREATE TABLE run_decisions (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            owner_id uuid NOT NULL,
            run_id uuid NOT NULL,
            kind text NOT NULL,
            quote_id uuid,
            plan_version integer,
            hold_id uuid,
            feedback text,
            status text NOT NULL DEFAULT 'pending',
            created_at timestamptz NOT NULL DEFAULT now(),
            applied_at timestamptz,
            CONSTRAINT pk_run_decisions PRIMARY KEY (id),
            CONSTRAINT fk_run_decisions_run FOREIGN KEY (run_id, owner_id)
                REFERENCES production_runs (id, owner_id) ON DELETE CASCADE,
            CONSTRAINT ck_run_decisions_kind CHECK (kind IN ('approve', 'revise', 'cancel')),
            CONSTRAINT ck_run_decisions_status CHECK (status IN ('pending', 'applied', 'void')),
            CONSTRAINT ck_run_decisions_applied
                CHECK ((status = 'pending') = (applied_at IS NULL)),
            CONSTRAINT ck_run_decisions_feedback
                CHECK (feedback IS NULL OR char_length(feedback) BETWEEN 1 AND 2000),
            CONSTRAINT ck_run_decisions_approve CHECK (kind <> 'approve' OR (
                quote_id IS NOT NULL AND plan_version IS NOT NULL AND hold_id IS NOT NULL))
        )
        """
    )
    # One pending decision per run: a second answer before the first is applied is refused.
    op.execute(
        "CREATE UNIQUE INDEX uq_run_decisions_pending ON run_decisions (run_id) "
        "WHERE status = 'pending'"
    )

    op.execute(
        """
        CREATE TABLE run_events (
            id bigint GENERATED ALWAYS AS IDENTITY,
            owner_id uuid NOT NULL,
            run_id uuid NOT NULL,
            step text NOT NULL,
            attempt integer NOT NULL DEFAULT 1,
            state text NOT NULL,
            detail text NOT NULL DEFAULT '',
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_run_events PRIMARY KEY (id),
            CONSTRAINT uq_run_events_step UNIQUE (run_id, step, attempt, state),
            CONSTRAINT fk_run_events_run FOREIGN KEY (run_id, owner_id)
                REFERENCES production_runs (id, owner_id) ON DELETE CASCADE,
            CONSTRAINT ck_run_events_step CHECK (step ~ '^[a-z_]{1,32}$'),
            CONSTRAINT ck_run_events_state CHECK (state IN ('running', 'done', 'failed')),
            CONSTRAINT ck_run_events_detail CHECK (char_length(detail) <= 300)
        )
        """
    )

    # ---- RLS: own rows for the application role -----------------------------------------------
    own = "owner_id = phimai_current_user_id()"
    for table in RUN_TABLES:
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(
            f"CREATE POLICY {table}_select_own ON {table} FOR SELECT TO phimai_app USING ({own})"
        )
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(
            f"CREATE POLICY {table}_insert_own ON {table} FOR INSERT TO phimai_app "
            f"WITH CHECK ({own})"
        )
    for table in ("production_runs", "project_plans", "run_decisions"):
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(
            f"CREATE POLICY {table}_update_own ON {table} FOR UPDATE TO phimai_app USING ({own})"
        )
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(f"GRANT SELECT, INSERT, UPDATE ON {table} TO phimai_app")
    op.execute("GRANT SELECT, INSERT ON quality_reports, run_events TO phimai_app")

    # ---- LangGraph checkpoints (langgraph-checkpoint-postgres 3.3.0, migrations 0-9) ----------
    op.execute("CREATE TABLE checkpoint_migrations (v INTEGER PRIMARY KEY)")
    op.execute(
        """
        CREATE TABLE checkpoints (
            thread_id TEXT NOT NULL,
            checkpoint_ns TEXT NOT NULL DEFAULT '',
            checkpoint_id TEXT NOT NULL,
            parent_checkpoint_id TEXT,
            type TEXT,
            checkpoint JSONB NOT NULL,
            metadata JSONB NOT NULL DEFAULT '{}',
            PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE checkpoint_blobs (
            thread_id TEXT NOT NULL,
            checkpoint_ns TEXT NOT NULL DEFAULT '',
            channel TEXT NOT NULL,
            version TEXT NOT NULL,
            type TEXT NOT NULL,
            blob BYTEA,
            PRIMARY KEY (thread_id, checkpoint_ns, channel, version)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE checkpoint_writes (
            thread_id TEXT NOT NULL,
            checkpoint_ns TEXT NOT NULL DEFAULT '',
            checkpoint_id TEXT NOT NULL,
            task_id TEXT NOT NULL,
            idx INTEGER NOT NULL,
            channel TEXT NOT NULL,
            type TEXT,
            blob BYTEA NOT NULL,
            task_path TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
        )
        """
    )
    op.execute("CREATE INDEX checkpoints_thread_id_idx ON checkpoints (thread_id)")
    op.execute("CREATE INDEX checkpoint_blobs_thread_id_idx ON checkpoint_blobs (thread_id)")
    op.execute("CREATE INDEX checkpoint_writes_thread_id_idx ON checkpoint_writes (thread_id)")
    op.execute(
        "INSERT INTO checkpoint_migrations (v) SELECT generate_series(0, 9) ON CONFLICT DO NOTHING"
    )

    # ---- explicit RLS on tables reached without a per-user policy ----------------------------
    for table in (*CHECKPOINT_TABLES, "billing_daily_costs"):
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(
            f"CREATE POLICY {table}_service ON {table} FOR ALL TO phimai_app "
            "USING (true) WITH CHECK (true)"
        )
    for table in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO phimai_app")
    op.execute("GRANT SELECT ON checkpoint_migrations TO phimai_app")


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS billing_daily_costs_service ON billing_daily_costs")
    op.execute("ALTER TABLE billing_daily_costs DISABLE ROW LEVEL SECURITY")
    for table in reversed((*RUN_TABLES, *CHECKPOINT_TABLES)):
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(f"DROP TABLE IF EXISTS {table}")
