"""Credits, payments, quotes, holds and metering (P06, ADR 0013).

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-20

Money rules (handouts §5, skills S08):

- Credits are integers. VND amounts are integers (VND has no minor unit). Provider costs are
  integer USD micros. Customer credits and company cost are kept apart.
- ``credit_accounts`` and ``credit_ledger`` change only through ``phimai_ledger_post``, a
  SECURITY DEFINER function. It locks the account, refuses a duplicate event key, refuses
  anything that would make the balance or the available credit negative, enforces the user's
  daily hold cap under that lock, and writes the ledger row and the new balance together. The
  runtime role cannot touch either table directly, so the balance always equals the ledger sum.
- The ledger, payment transactions and usage records are append-only: a trigger refuses UPDATE
  always, and DELETE unless ``phimai.ledger_purge = 'allow'``. That setting exists for erasing a
  test or deleted user; the runtime role has no DELETE privilege anyway.
- Payment callbacks have no user session. ``phimai_payment_order_owner`` maps an order code to
  its owner, so the callback is applied in that owner's scope; ``phimai_record_unmatched_payment``
  stores a payment that matches no order, for manual reconciliation.
- ``phimai_schedule_payment_reconciliation`` is called by the outbox relay (phimai_system). It
  queues one durable reconcile operation per due open order (P03 outbox).

Downgrade drops every billing table and function: local data loss by design (this is money:
never downgrade a database holding real payments).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    "credit_accounts",
    "credit_ledger",
    "payment_orders",
    "payment_transactions",
    "credit_quotes",
    "credit_holds",
    "credit_reservations",
    "usage_records",
    "idempotency_keys",
    "billing_daily_costs",
)


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE credit_accounts (
            owner_id uuid NOT NULL,
            balance bigint NOT NULL DEFAULT 0,
            held bigint NOT NULL DEFAULT 0,
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_credit_accounts PRIMARY KEY (owner_id),
            CONSTRAINT fk_credit_accounts_owner FOREIGN KEY (owner_id)
                REFERENCES users (id) ON DELETE CASCADE,
            CONSTRAINT ck_credit_accounts_balance CHECK (balance >= 0),
            CONSTRAINT ck_credit_accounts_held CHECK (held >= 0 AND held <= balance)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE credit_ledger (
            id bigint GENERATED ALWAYS AS IDENTITY,
            owner_id uuid NOT NULL,
            kind text NOT NULL,
            balance_delta bigint NOT NULL,
            held_delta bigint NOT NULL,
            balance_after bigint NOT NULL,
            held_after bigint NOT NULL,
            event_key text NOT NULL,
            order_id uuid,
            hold_id uuid,
            reservation_id uuid,
            project_id uuid,
            note text NOT NULL DEFAULT '',
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_credit_ledger PRIMARY KEY (id),
            CONSTRAINT uq_credit_ledger_event UNIQUE (owner_id, event_key),
            CONSTRAINT fk_credit_ledger_owner FOREIGN KEY (owner_id)
                REFERENCES users (id) ON DELETE CASCADE,
            CONSTRAINT ck_credit_ledger_kind CHECK (
                (kind = 'topup' AND balance_delta > 0 AND held_delta = 0)
                OR (kind = 'hold' AND balance_delta = 0 AND held_delta > 0)
                OR (kind = 'release' AND balance_delta = 0 AND held_delta < 0)
                OR (kind = 'charge' AND balance_delta < 0 AND held_delta = balance_delta)
                OR (kind = 'refund' AND balance_delta > 0 AND held_delta = 0)
                OR (kind = 'adjustment' AND balance_delta <> 0 AND held_delta = 0)
            ),
            CONSTRAINT ck_credit_ledger_after
                CHECK (balance_after >= 0 AND held_after >= 0 AND held_after <= balance_after),
            CONSTRAINT ck_credit_ledger_event_key
                CHECK (event_key ~ '^[a-z_]+:[A-Za-z0-9:_-]{1,150}$'),
            CONSTRAINT ck_credit_ledger_note CHECK (char_length(note) <= 200)
        )
        """
    )
    op.execute("CREATE INDEX ix_credit_ledger_owner ON credit_ledger (owner_id, id DESC)")
    op.execute(
        "CREATE INDEX ix_credit_ledger_holds ON credit_ledger (owner_id, created_at) "
        "WHERE kind = 'hold'"
    )

    op.execute(
        """
        CREATE TABLE payment_orders (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            owner_id uuid NOT NULL,
            provider text NOT NULL,
            code text NOT NULL,
            package_id text NOT NULL,
            pricing_version text NOT NULL,
            credits bigint NOT NULL,
            amount_vnd bigint NOT NULL,
            currency text NOT NULL DEFAULT 'VND',
            status text NOT NULL DEFAULT 'pending',
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL,
            paid_at timestamptz,
            last_checked_at timestamptz,
            CONSTRAINT pk_payment_orders PRIMARY KEY (id),
            CONSTRAINT uq_payment_orders_id_owner UNIQUE (id, owner_id),
            CONSTRAINT uq_payment_orders_code UNIQUE (provider, code),
            CONSTRAINT fk_payment_orders_owner FOREIGN KEY (owner_id)
                REFERENCES users (id) ON DELETE CASCADE,
            CONSTRAINT ck_payment_orders_provider CHECK (provider IN ('mock', 'sepay')),
            CONSTRAINT ck_payment_orders_code CHECK (code ~ '^PHIM[0-9A-Z]{8}$'),
            CONSTRAINT ck_payment_orders_package CHECK (package_id ~ '^[a-z0-9-]{1,32}$'),
            CONSTRAINT ck_payment_orders_amounts CHECK (credits > 0 AND amount_vnd > 0),
            CONSTRAINT ck_payment_orders_currency CHECK (currency = 'VND'),
            CONSTRAINT ck_payment_orders_status CHECK (status IN
                ('pending', 'confirming', 'paid', 'failed', 'expired', 'refunded', 'disputed')),
            CONSTRAINT ck_payment_orders_paid
                CHECK ((status IN ('paid', 'refunded', 'disputed')) = (paid_at IS NOT NULL))
        )
        """
    )
    op.execute("CREATE INDEX ix_payment_orders_owner ON payment_orders (owner_id, created_at DESC)")
    op.execute(
        "CREATE INDEX ix_payment_orders_open ON payment_orders "
        "((coalesce(last_checked_at, created_at))) WHERE status IN ('pending', 'confirming')"
    )

    op.execute(
        """
        CREATE TABLE payment_transactions (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            provider text NOT NULL,
            provider_txn_id text NOT NULL,
            owner_id uuid,
            order_id uuid,
            order_code text,
            amount_vnd bigint NOT NULL,
            currency text NOT NULL,
            provider_status text NOT NULL,
            outcome text NOT NULL,
            occurred_at timestamptz,
            received_at timestamptz NOT NULL DEFAULT now(),
            evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
            CONSTRAINT pk_payment_transactions PRIMARY KEY (id),
            CONSTRAINT uq_payment_transactions_provider UNIQUE (provider, provider_txn_id),
            CONSTRAINT fk_payment_transactions_owner FOREIGN KEY (owner_id)
                REFERENCES users (id) ON DELETE CASCADE,
            CONSTRAINT fk_payment_transactions_order FOREIGN KEY (order_id, owner_id)
                REFERENCES payment_orders (id, owner_id) ON DELETE CASCADE,
            CONSTRAINT ck_payment_transactions_txn
                CHECK (provider_txn_id ~ '^[A-Za-z0-9_.:-]{1,100}$'),
            CONSTRAINT ck_payment_transactions_amount CHECK (amount_vnd >= 0),
            CONSTRAINT ck_payment_transactions_currency CHECK (currency ~ '^[A-Z]{3}$'),
            CONSTRAINT ck_payment_transactions_status
                CHECK (provider_status IN ('succeeded', 'failed', 'pending')),
            CONSTRAINT ck_payment_transactions_outcome CHECK (outcome IN
                ('credited', 'late_credited', 'amount_mismatch', 'currency_mismatch',
                 'order_not_payable', 'not_succeeded', 'unmatched')),
            CONSTRAINT ck_payment_transactions_owner
                CHECK ((outcome = 'unmatched') = (owner_id IS NULL)),
            CONSTRAINT ck_payment_transactions_evidence CHECK (pg_column_size(evidence) <= 4096)
        )
        """
    )
    op.execute("CREATE INDEX ix_payment_transactions_order ON payment_transactions (order_id)")

    op.execute(
        """
        CREATE TABLE credit_quotes (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            owner_id uuid NOT NULL,
            project_id uuid NOT NULL,
            kind text NOT NULL,
            plan_version integer NOT NULL,
            pricing_version text NOT NULL,
            lines jsonb NOT NULL,
            retry_reserve bigint NOT NULL,
            total bigint NOT NULL,
            status text NOT NULL DEFAULT 'issued',
            issued_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL,
            approved_at timestamptz,
            CONSTRAINT pk_credit_quotes PRIMARY KEY (id),
            CONSTRAINT uq_credit_quotes_id_owner UNIQUE (id, owner_id),
            CONSTRAINT fk_credit_quotes_project FOREIGN KEY (project_id, owner_id)
                REFERENCES projects (id, owner_id) ON DELETE CASCADE,
            CONSTRAINT ck_credit_quotes_kind CHECK (kind IN ('preproduction', 'production')),
            CONSTRAINT ck_credit_quotes_amounts
                CHECK (plan_version >= 0 AND retry_reserve >= 0 AND total > 0),
            CONSTRAINT ck_credit_quotes_status
                CHECK (status IN ('issued', 'approved', 'expired', 'superseded')),
            CONSTRAINT ck_credit_quotes_approved
                CHECK ((status = 'approved') = (approved_at IS NOT NULL)),
            CONSTRAINT ck_credit_quotes_lines CHECK (jsonb_typeof(lines) = 'array')
        )
        """
    )
    op.execute("CREATE INDEX ix_credit_quotes_project ON credit_quotes (project_id, issued_at)")

    op.execute(
        """
        CREATE TABLE credit_holds (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            owner_id uuid NOT NULL,
            project_id uuid NOT NULL,
            quote_id uuid NOT NULL,
            amount bigint NOT NULL,
            reserved bigint NOT NULL DEFAULT 0,
            charged bigint NOT NULL DEFAULT 0,
            released bigint NOT NULL DEFAULT 0,
            status text NOT NULL DEFAULT 'active',
            created_at timestamptz NOT NULL DEFAULT now(),
            closed_at timestamptz,
            CONSTRAINT pk_credit_holds PRIMARY KEY (id),
            CONSTRAINT uq_credit_holds_id_owner UNIQUE (id, owner_id),
            CONSTRAINT uq_credit_holds_quote UNIQUE (quote_id),
            CONSTRAINT fk_credit_holds_quote FOREIGN KEY (quote_id, owner_id)
                REFERENCES credit_quotes (id, owner_id) ON DELETE CASCADE,
            CONSTRAINT fk_credit_holds_project FOREIGN KEY (project_id, owner_id)
                REFERENCES projects (id, owner_id) ON DELETE CASCADE,
            CONSTRAINT ck_credit_holds_amounts CHECK (
                amount > 0 AND reserved >= 0 AND charged >= 0 AND released >= 0
                AND charged + reserved <= amount AND charged + released <= amount
            ),
            CONSTRAINT ck_credit_holds_status CHECK (status IN ('active', 'closed')),
            CONSTRAINT ck_credit_holds_closed CHECK (
                (status = 'closed') = (closed_at IS NOT NULL)
                AND (status = 'active' OR (reserved = 0 AND charged + released = amount))
            )
        )
        """
    )
    op.execute("CREATE INDEX ix_credit_holds_owner ON credit_holds (owner_id, status)")

    op.execute(
        """
        CREATE TABLE credit_reservations (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            owner_id uuid NOT NULL,
            hold_id uuid NOT NULL,
            operation_id uuid NOT NULL,
            call_key text NOT NULL,
            provider text NOT NULL,
            kind text NOT NULL,
            max_credits bigint NOT NULL,
            max_cost_micros bigint NOT NULL,
            cost_day date NOT NULL,
            status text NOT NULL DEFAULT 'reserved',
            charged_credits bigint,
            cost_micros bigint,
            provider_ref text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_credit_reservations PRIMARY KEY (id),
            CONSTRAINT uq_credit_reservations_id_owner UNIQUE (id, owner_id),
            CONSTRAINT uq_credit_reservations_call UNIQUE (operation_id, call_key),
            CONSTRAINT fk_credit_reservations_hold FOREIGN KEY (hold_id, owner_id)
                REFERENCES credit_holds (id, owner_id) ON DELETE CASCADE,
            CONSTRAINT ck_credit_reservations_call CHECK (call_key ~ '^[a-z0-9:_-]{1,100}$'),
            CONSTRAINT ck_credit_reservations_provider CHECK (provider ~ '^[a-z0-9_-]{1,40}$'),
            CONSTRAINT ck_credit_reservations_kind CHECK (kind ~ '^[a-z_]{1,20}$'),
            CONSTRAINT ck_credit_reservations_max CHECK (max_credits >= 0 AND max_cost_micros >= 0),
            CONSTRAINT ck_credit_reservations_status
                CHECK (status IN ('reserved', 'settled', 'released', 'uncertain')),
            CONSTRAINT ck_credit_reservations_settled CHECK (
                (status = 'settled') = (charged_credits IS NOT NULL AND cost_micros IS NOT NULL)
                AND (charged_credits IS NULL OR charged_credits BETWEEN 0 AND max_credits)
                AND (cost_micros IS NULL OR cost_micros >= 0)
            ),
            CONSTRAINT ck_credit_reservations_ref
                CHECK (provider_ref IS NULL OR provider_ref ~ '^[A-Za-z0-9_.:-]{1,120}$')
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_credit_reservations_open ON credit_reservations (hold_id) "
        "WHERE status IN ('reserved', 'uncertain')"
    )

    op.execute(
        """
        CREATE TABLE usage_records (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            owner_id uuid NOT NULL,
            project_id uuid NOT NULL,
            operation_id uuid NOT NULL,
            reservation_id uuid NOT NULL,
            provider text NOT NULL,
            kind text NOT NULL,
            units bigint NOT NULL,
            customer_credits bigint NOT NULL,
            cost_micros bigint NOT NULL,
            provider_ref text,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_usage_records PRIMARY KEY (id),
            CONSTRAINT uq_usage_records_reservation UNIQUE (reservation_id),
            CONSTRAINT fk_usage_records_reservation FOREIGN KEY (reservation_id, owner_id)
                REFERENCES credit_reservations (id, owner_id) ON DELETE CASCADE,
            CONSTRAINT ck_usage_records_amounts
                CHECK (units >= 0 AND customer_credits >= 0 AND cost_micros >= 0)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_usage_records_provider_ref "
        "ON usage_records (provider, provider_ref) "
        "WHERE provider_ref IS NOT NULL"
    )

    op.execute(
        """
        CREATE TABLE idempotency_keys (
            owner_id uuid NOT NULL,
            scope text NOT NULL,
            key text NOT NULL,
            fingerprint text NOT NULL,
            resource_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_idempotency_keys PRIMARY KEY (owner_id, scope, key),
            CONSTRAINT fk_idempotency_keys_owner FOREIGN KEY (owner_id)
                REFERENCES users (id) ON DELETE CASCADE,
            CONSTRAINT ck_idempotency_keys_scope CHECK (scope ~ '^[a-z_.]{1,64}$'),
            CONSTRAINT ck_idempotency_keys_key CHECK (key ~ '^[A-Za-z0-9_.:-]{8,128}$'),
            CONSTRAINT ck_idempotency_keys_fingerprint CHECK (fingerprint ~ '^[0-9a-f]{64}$')
        )
        """
    )

    # Company-wide provider cost per billing day. Not tenant data: no RLS, service code only.
    op.execute(
        """
        CREATE TABLE billing_daily_costs (
            day date NOT NULL,
            reserved_micros bigint NOT NULL DEFAULT 0,
            spent_micros bigint NOT NULL DEFAULT 0,
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_billing_daily_costs PRIMARY KEY (day),
            CONSTRAINT ck_billing_daily_costs_amounts
                CHECK (reserved_micros >= 0 AND spent_micros >= 0)
        )
        """
    )

    # ---- append-only records ---------------------------------------------------------------
    op.execute(
        """
        CREATE FUNCTION phimai_append_only() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp
        AS $$
        BEGIN
            IF TG_OP = 'DELETE'
               AND current_setting('phimai.ledger_purge', true) = 'allow' THEN
                RETURN OLD;
            END IF;
            RAISE EXCEPTION '% is append-only', TG_TABLE_NAME USING ERRCODE = '42501';
        END
        $$
        """
    )
    for table in ("credit_ledger", "payment_transactions", "usage_records"):
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(
            f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION phimai_append_only()"
        )

    # ---- RLS and grants (runtime role phimai_app) --------------------------------------------
    for table in TABLES[:-1]:  # billing_daily_costs is company-wide, not tenant data
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    own = "USING (owner_id = phimai_current_user_id())"
    own_check = "WITH CHECK (owner_id = phimai_current_user_id())"
    # Accounts and the ledger: read your own; written only by phimai_ledger_post.
    for table in ("credit_accounts", "credit_ledger"):
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(f"CREATE POLICY {table}_select_own ON {table} FOR SELECT TO phimai_app {own}")
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(f"GRANT SELECT ON {table} TO phimai_app")
    # Read, insert and update your own rows (state transitions in service code).
    for table in ("payment_orders", "credit_quotes", "credit_holds", "credit_reservations"):
        for action, clause in (("select", own), ("insert", own_check), ("update", own)):
            # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
            op.execute(
                f"CREATE POLICY {table}_{action}_own ON {table} FOR {action.upper()} "
                f"TO phimai_app {clause}"
            )
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(f"GRANT SELECT, INSERT, UPDATE ON {table} TO phimai_app")
    # Append-only: read and insert your own rows.
    for table in ("payment_transactions", "usage_records", "idempotency_keys"):
        for action, clause in (("select", own), ("insert", own_check)):
            # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
            op.execute(
                f"CREATE POLICY {table}_{action}_own ON {table} FOR {action.upper()} "
                f"TO phimai_app {clause}"
            )
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(f"GRANT SELECT, INSERT ON {table} TO phimai_app")
    op.execute("GRANT SELECT, INSERT, UPDATE ON billing_daily_costs TO phimai_app")

    # ---- functions ------------------------------------------------------------------------
    op.execute(
        """
        CREATE FUNCTION phimai_ledger_post(
            p_kind text,
            p_balance_delta bigint,
            p_held_delta bigint,
            p_event_key text,
            p_order_id uuid,
            p_hold_id uuid,
            p_reservation_id uuid,
            p_project_id uuid,
            p_note text,
            p_hold_cap bigint,
            p_cap_since timestamptz
        )
        RETURNS TABLE (outcome text, balance bigint, held bigint)
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            v_owner uuid := public.phimai_current_user_id();
            v_balance bigint;
            v_held bigint;
            v_today bigint;
        BEGIN
            IF v_owner IS NULL THEN
                RAISE EXCEPTION 'no user scope' USING ERRCODE = '42501';
            END IF;
            INSERT INTO public.credit_accounts (owner_id) VALUES (v_owner)
                ON CONFLICT (owner_id) DO NOTHING;
            SELECT a.balance, a.held INTO v_balance, v_held
                FROM public.credit_accounts a WHERE a.owner_id = v_owner FOR UPDATE;
            IF EXISTS (SELECT 1 FROM public.credit_ledger l
                       WHERE l.owner_id = v_owner AND l.event_key = p_event_key) THEN
                RETURN QUERY SELECT 'duplicate'::text, v_balance, v_held;
                RETURN;
            END IF;
            IF v_balance + p_balance_delta < 0 OR v_held + p_held_delta < 0
               OR v_held + p_held_delta > v_balance + p_balance_delta THEN
                RETURN QUERY SELECT 'insufficient'::text, v_balance, v_held;
                RETURN;
            END IF;
            IF p_kind = 'hold' AND p_hold_cap IS NOT NULL THEN
                SELECT coalesce(sum(l.held_delta), 0) INTO v_today FROM public.credit_ledger l
                    WHERE l.owner_id = v_owner AND l.kind = 'hold'
                    AND l.created_at >= p_cap_since;
                IF v_today + p_held_delta > p_hold_cap THEN
                    RETURN QUERY SELECT 'daily_cap'::text, v_balance, v_held;
                    RETURN;
                END IF;
            END IF;
            INSERT INTO public.credit_ledger (
                owner_id, kind, balance_delta, held_delta, balance_after, held_after,
                event_key, order_id, hold_id, reservation_id, project_id, note
            ) VALUES (
                v_owner, p_kind, p_balance_delta, p_held_delta,
                v_balance + p_balance_delta, v_held + p_held_delta,
                p_event_key, p_order_id, p_hold_id, p_reservation_id, p_project_id,
                coalesce(p_note, '')
            );
            UPDATE public.credit_accounts
                SET balance = v_balance + p_balance_delta, held = v_held + p_held_delta,
                    updated_at = now()
                WHERE owner_id = v_owner;
            RETURN QUERY SELECT 'posted'::text, v_balance + p_balance_delta, v_held + p_held_delta;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION phimai_payment_order_owner(p_provider text, p_code text) RETURNS uuid
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT o.owner_id FROM public.payment_orders o
            WHERE o.provider = p_provider AND o.code = p_code
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION phimai_record_unmatched_payment(
            p_provider text,
            p_txn_id text,
            p_code text,
            p_amount_vnd bigint,
            p_currency text,
            p_status text,
            p_occurred_at timestamptz,
            p_evidence jsonb
        ) RETURNS boolean
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$
        BEGIN
            INSERT INTO public.payment_transactions (
                provider, provider_txn_id, owner_id, order_id, order_code, amount_vnd, currency,
                provider_status, outcome, occurred_at, evidence
            ) VALUES (
                p_provider, p_txn_id, NULL, NULL, left(p_code, 40), p_amount_vnd, p_currency,
                p_status, 'unmatched', p_occurred_at, p_evidence
            ) ON CONFLICT (provider, provider_txn_id) DO NOTHING;
            RETURN FOUND;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION phimai_schedule_payment_reconciliation(
            p_after_seconds integer, p_limit integer
        ) RETURNS integer
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            v_count integer := 0;
            v_order record;
            v_operation uuid;
        BEGIN
            FOR v_order IN
                SELECT o.id, o.owner_id FROM public.payment_orders o
                WHERE o.status IN ('pending', 'confirming')
                  AND coalesce(o.last_checked_at, o.created_at)
                      <= now() - make_interval(secs => p_after_seconds)
                ORDER BY coalesce(o.last_checked_at, o.created_at)
                LIMIT least(greatest(p_limit, 1), 500)
                FOR UPDATE SKIP LOCKED
            LOOP
                UPDATE public.payment_orders SET last_checked_at = now()
                    WHERE id = v_order.id;
                v_operation := NULL;
                INSERT INTO public.operations (owner_id, task_type, subject_id, max_attempts)
                    VALUES (v_order.owner_id, 'phimai.billing.reconcile_order', v_order.id, 5)
                    ON CONFLICT (owner_id, task_type, subject_id)
                        WHERE status IN ('queued', 'running') DO NOTHING
                    RETURNING id INTO v_operation;
                IF v_operation IS NOT NULL THEN
                    INSERT INTO public.outbox_events (owner_id, operation_id)
                        VALUES (v_order.owner_id, v_operation);
                    INSERT INTO public.job_events (owner_id, operation_id, kind, status, detail)
                        VALUES (v_order.owner_id, v_operation, 'queued', 'queued',
                                jsonb_build_object('task', 'phimai.billing.reconcile_order'));
                    v_count := v_count + 1;
                END IF;
            END LOOP;
            RETURN v_count;
        END
        $$
        """
    )
    for fn in (
        "phimai_ledger_post(text, bigint, bigint, text, uuid, uuid, uuid, uuid, text, bigint, "
        "timestamptz)",
        "phimai_payment_order_owner(text, text)",
        "phimai_record_unmatched_payment(text, text, text, bigint, text, text, timestamptz, jsonb)",
        "phimai_schedule_payment_reconciliation(integer, integer)",
        "phimai_append_only()",
    ):
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION phimai_ledger_post(text, bigint, bigint, text, uuid, uuid, "
        "uuid, uuid, text, bigint, timestamptz) TO phimai_app"
    )
    op.execute("GRANT EXECUTE ON FUNCTION phimai_payment_order_owner(text, text) TO phimai_app")
    op.execute(
        "GRANT EXECUTE ON FUNCTION phimai_record_unmatched_payment(text, text, text, bigint, "
        "text, text, timestamptz, jsonb) TO phimai_app"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION phimai_schedule_payment_reconciliation(integer, integer) "
        "TO phimai_system"
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS phimai_schedule_payment_reconciliation(integer, integer)")
    op.execute(
        "DROP FUNCTION IF EXISTS phimai_record_unmatched_payment(text, text, text, bigint, text, "
        "text, timestamptz, jsonb)"
    )
    op.execute("DROP FUNCTION IF EXISTS phimai_payment_order_owner(text, text)")
    op.execute(
        "DROP FUNCTION IF EXISTS phimai_ledger_post(text, bigint, bigint, text, uuid, uuid, uuid, "
        "uuid, text, bigint, timestamptz)"
    )
    for table in reversed(TABLES):
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(f"DROP TABLE IF EXISTS {table}")
    op.execute("DROP FUNCTION IF EXISTS phimai_append_only()")
