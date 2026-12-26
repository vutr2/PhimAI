"""Promotional credits: campaigns, expiring grants and promo-first spending (ADR 0015).

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-25

Owner decisions (2026-12-25): purchased credits never expire. Credits given away (the welcome
gift, later campaigns) expire 90 days after the grant and are spent before purchased credits.
The giveaway budget is funded by the ElevenLabs grant and capped per campaign.

- ``promo_campaigns``: company-wide configuration (credits per grant, validity, budget). Only
  the SECURITY DEFINER functions below read or change it; the application role has no grant,
  so a compromised API cannot raise a budget or an amount.
- ``promo_grants``: one row per user and campaign (granted once). ``remaining`` falls as the
  credits are spent or expire; the balance itself stays in ``credit_accounts``, so the
  "balance = ledger sum" invariant is unchanged.
- Ledger kinds ``promo`` (credit in) and ``promo_expire`` (credit out).
- ``phimai_ledger_post`` (replaced, same signature): a ``charge`` is attributed to the user's
  grants first, soonest expiry first, in the same locked transaction.
- ``phimai_promo_grant(campaign)``: grants the current user one campaign's credits once, within
  the campaign's budget (row lock: concurrent grants cannot overspend it).
- ``phimai_promo_expire_own()``: removes the current user's expired, unspent promo credits, as
  much as is not held. A held part is spent by its charge, or expires at a later check after
  the hold closes.
- ``phimai_schedule_promo_expiry(after, limit)`` (``phimai_system``, from the relay): queues one
  ``phimai.billing.expire_promos`` operation per user with expired credits.
- Seed: the ``welcome`` campaign, 800 credits valid 90 days, budget 590,000 credits (about 40%
  of the ElevenLabs grant at the estimated cost of a 60-second film; ADR 0015).

Downgrade restores the P06 function and ledger kinds. It fails while ``promo`` or
``promo_expire`` ledger rows exist: the ledger is append-only, never downgrade a database that
holds real credits.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EXPIRE_TASK = "phimai.billing.expire_promos"

LEDGER_POST_SIGNATURE = (
    "phimai_ledger_post(text, bigint, bigint, text, uuid, uuid, uuid, uuid, text, bigint, "
    "timestamptz)"
)

KINDS_P06 = """
    (kind = 'topup' AND balance_delta > 0 AND held_delta = 0)
    OR (kind = 'hold' AND balance_delta = 0 AND held_delta > 0)
    OR (kind = 'release' AND balance_delta = 0 AND held_delta < 0)
    OR (kind = 'charge' AND balance_delta < 0 AND held_delta = balance_delta)
    OR (kind = 'refund' AND balance_delta > 0 AND held_delta = 0)
    OR (kind = 'adjustment' AND balance_delta <> 0 AND held_delta = 0)
"""
KINDS_PROMO = (
    KINDS_P06
    + """
    OR (kind = 'promo' AND balance_delta > 0 AND held_delta = 0)
    OR (kind = 'promo_expire' AND balance_delta < 0 AND held_delta = 0)
"""
)


def _ledger_post(charge_attribution: str) -> str:
    """The P06 body of phimai_ledger_post, with an optional block after the account update."""
    # Module constants only (no input reaches this text).
    return f"""
        CREATE OR REPLACE FUNCTION phimai_ledger_post(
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
            v_left bigint;
            v_take bigint;
            v_grant record;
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
            {charge_attribution}
            RETURN QUERY SELECT 'posted'::text, v_balance + p_balance_delta, v_held + p_held_delta;
        END
        $$
        """  # noqa: S608


# A charge spends promotional credits first, soonest expiry first (expired ones included: a
# held part that could not expire is spent by its charge).
CHARGE_ATTRIBUTION = """
            IF p_kind = 'charge' THEN
                v_left := -p_balance_delta;
                FOR v_grant IN
                    SELECT g.id, g.remaining FROM public.promo_grants g
                    WHERE g.owner_id = v_owner AND g.remaining > 0
                    ORDER BY g.expires_at, g.id
                    FOR UPDATE
                LOOP
                    EXIT WHEN v_left = 0;
                    v_take := least(v_grant.remaining, v_left);
                    UPDATE public.promo_grants SET remaining = remaining - v_take
                        WHERE id = v_grant.id;
                    v_left := v_left - v_take;
                END LOOP;
            END IF;
"""


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE promo_campaigns (
            id text NOT NULL,
            credits_per_grant bigint NOT NULL,
            valid_days integer NOT NULL,
            budget_credits bigint NOT NULL,
            granted_credits bigint NOT NULL DEFAULT 0,
            active boolean NOT NULL DEFAULT true,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_promo_campaigns PRIMARY KEY (id),
            CONSTRAINT ck_promo_campaigns_id CHECK (id ~ '^[a-z0-9-]{1,32}$'),
            CONSTRAINT ck_promo_campaigns_amounts CHECK (
                credits_per_grant > 0 AND valid_days BETWEEN 1 AND 365
                AND budget_credits >= 0 AND granted_credits >= 0
                AND granted_credits <= budget_credits
            )
        )
        """
    )
    op.execute(
        """
        CREATE TABLE promo_grants (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            owner_id uuid NOT NULL,
            campaign_id text NOT NULL,
            credits bigint NOT NULL,
            remaining bigint NOT NULL,
            expires_at timestamptz NOT NULL,
            checked_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_promo_grants PRIMARY KEY (id),
            CONSTRAINT uq_promo_grants_once UNIQUE (owner_id, campaign_id),
            CONSTRAINT fk_promo_grants_owner FOREIGN KEY (owner_id)
                REFERENCES users (id) ON DELETE CASCADE,
            CONSTRAINT fk_promo_grants_campaign FOREIGN KEY (campaign_id)
                REFERENCES promo_campaigns (id),
            CONSTRAINT ck_promo_grants_amounts
                CHECK (credits > 0 AND remaining >= 0 AND remaining <= credits)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_promo_grants_open ON promo_grants (owner_id, expires_at) "
        "WHERE remaining > 0"
    )
    op.execute("CREATE INDEX ix_promo_grants_due ON promo_grants (expires_at) WHERE remaining > 0")
    op.execute("ALTER TABLE credit_ledger DROP CONSTRAINT ck_credit_ledger_kind")
    # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
    op.execute(
        f"ALTER TABLE credit_ledger ADD CONSTRAINT ck_credit_ledger_kind CHECK ({KINDS_PROMO})"
    )

    # RLS stated explicitly (Supabase auto-enables it anyway; ADR 0014).
    op.execute("ALTER TABLE promo_campaigns ENABLE ROW LEVEL SECURITY")  # no policy: definer only
    op.execute("ALTER TABLE promo_grants ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY promo_grants_select_own ON promo_grants FOR SELECT TO phimai_app "
        "USING (owner_id = phimai_current_user_id())"
    )
    op.execute("GRANT SELECT ON promo_grants TO phimai_app")

    op.execute(_ledger_post(CHARGE_ATTRIBUTION))
    op.execute(
        """
        CREATE FUNCTION phimai_promo_grant(p_campaign text)
        RETURNS TABLE (outcome text, grant_id uuid, credits bigint, expires_at timestamptz)
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$
        #variable_conflict use_column
        DECLARE
            v_owner uuid := public.phimai_current_user_id();
            v_campaign record;
            v_grant record;
            v_posted text;
        BEGIN
            IF v_owner IS NULL THEN
                RAISE EXCEPTION 'no user scope' USING ERRCODE = '42501';
            END IF;
            SELECT * INTO v_campaign FROM public.promo_campaigns c
                WHERE c.id = p_campaign FOR UPDATE;
            IF NOT FOUND THEN
                RETURN QUERY SELECT 'unknown'::text, NULL::uuid, 0::bigint, NULL::timestamptz;
                RETURN;
            END IF;
            SELECT g.id, g.credits, g.expires_at INTO v_grant FROM public.promo_grants g
                WHERE g.owner_id = v_owner AND g.campaign_id = p_campaign;
            IF FOUND THEN
                RETURN QUERY SELECT 'duplicate'::text, v_grant.id, v_grant.credits,
                    v_grant.expires_at;
                RETURN;
            END IF;
            IF NOT v_campaign.active THEN
                RETURN QUERY SELECT 'inactive'::text, NULL::uuid, 0::bigint, NULL::timestamptz;
                RETURN;
            END IF;
            IF v_campaign.granted_credits + v_campaign.credits_per_grant
               > v_campaign.budget_credits THEN
                RETURN QUERY SELECT 'budget_exhausted'::text, NULL::uuid, 0::bigint,
                    NULL::timestamptz;
                RETURN;
            END IF;
            INSERT INTO public.promo_grants (owner_id, campaign_id, credits, remaining, expires_at)
                VALUES (v_owner, p_campaign, v_campaign.credits_per_grant,
                        v_campaign.credits_per_grant,
                        now() + make_interval(days => v_campaign.valid_days))
                RETURNING id, promo_grants.credits, promo_grants.expires_at INTO v_grant;
            UPDATE public.promo_campaigns
                SET granted_credits = granted_credits + v_campaign.credits_per_grant
                WHERE id = p_campaign;
            SELECT p.outcome INTO v_posted FROM public.phimai_ledger_post(
                'promo', v_campaign.credits_per_grant, 0, 'promo:' || v_grant.id::text,
                NULL, NULL, NULL, NULL, 'Quà tặng credit (hết hạn sau '
                    || v_campaign.valid_days || ' ngày)', NULL, NULL) p;
            IF v_posted <> 'posted' THEN
                RAISE EXCEPTION 'promo grant not posted: %', v_posted;
            END IF;
            RETURN QUERY SELECT 'granted'::text, v_grant.id, v_grant.credits, v_grant.expires_at;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION phimai_promo_expire_own() RETURNS bigint
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            v_owner uuid := public.phimai_current_user_id();
            v_grant record;
            v_balance bigint;
            v_held bigint;
            v_take bigint;
            v_total bigint := 0;
            v_posted text;
        BEGIN
            IF v_owner IS NULL THEN
                RAISE EXCEPTION 'no user scope' USING ERRCODE = '42501';
            END IF;
            FOR v_grant IN
                SELECT g.id, g.remaining FROM public.promo_grants g
                WHERE g.owner_id = v_owner AND g.remaining > 0 AND g.expires_at <= now()
                ORDER BY g.expires_at, g.id
                FOR UPDATE
            LOOP
                SELECT a.balance, a.held INTO v_balance, v_held
                    FROM public.credit_accounts a WHERE a.owner_id = v_owner FOR UPDATE;
                v_take := least(v_grant.remaining, coalesce(v_balance - v_held, 0));
                IF v_take > 0 THEN
                    SELECT p.outcome INTO v_posted FROM public.phimai_ledger_post(
                        'promo_expire', -v_take, 0,
                        'promo_expire:' || v_grant.id::text || ':' || v_grant.remaining,
                        NULL, NULL, NULL, NULL, 'Credit tặng đã hết hạn', NULL, NULL) p;
                    IF v_posted = 'posted' THEN
                        UPDATE public.promo_grants SET remaining = remaining - v_take
                            WHERE id = v_grant.id;
                        v_total := v_total + v_take;
                    END IF;
                END IF;
            END LOOP;
            RETURN v_total;
        END
        $$
        """
    )
    # The task name is a module constant: no input reaches this SQL.
    # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
    op.execute(
        f"""
        CREATE FUNCTION phimai_schedule_promo_expiry(p_after_seconds integer, p_limit integer)
        RETURNS integer
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            v_count integer := 0;
            v_owner uuid;
            v_operation uuid;
        BEGIN
            FOR v_owner IN
                SELECT DISTINCT g.owner_id FROM public.promo_grants g
                WHERE g.remaining > 0 AND g.expires_at <= now()
                  AND (g.checked_at IS NULL
                       OR g.checked_at <= now() - make_interval(secs => p_after_seconds))
                LIMIT least(greatest(p_limit, 1), 500)
            LOOP
                UPDATE public.promo_grants SET checked_at = now()
                    WHERE owner_id = v_owner AND remaining > 0 AND expires_at <= now();
                v_operation := NULL;
                INSERT INTO public.operations (owner_id, task_type, subject_id, max_attempts)
                    VALUES (v_owner, '{EXPIRE_TASK}', v_owner, 5)
                    ON CONFLICT (owner_id, task_type, subject_id)
                        WHERE status IN ('queued', 'running') DO NOTHING
                    RETURNING id INTO v_operation;
                IF v_operation IS NOT NULL THEN
                    INSERT INTO public.outbox_events (owner_id, operation_id)
                        VALUES (v_owner, v_operation);
                    INSERT INTO public.job_events (owner_id, operation_id, kind, status, detail)
                        VALUES (v_owner, v_operation, 'queued', 'queued',
                                jsonb_build_object('task', '{EXPIRE_TASK}'));
                    v_count := v_count + 1;
                END IF;
            END LOOP;
            RETURN v_count;
        END
        $$
        """  # noqa: S608
    )
    for fn in (
        "phimai_promo_grant(text)",
        "phimai_promo_expire_own()",
        "phimai_schedule_promo_expiry(integer, integer)",
    ):
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION phimai_promo_grant(text) TO phimai_app")
    op.execute("GRANT EXECUTE ON FUNCTION phimai_promo_expire_own() TO phimai_app")
    op.execute(
        "GRANT EXECUTE ON FUNCTION phimai_schedule_promo_expiry(integer, integer) TO phimai_system"
    )
    op.execute(
        "INSERT INTO promo_campaigns (id, credits_per_grant, valid_days, budget_credits) "
        "VALUES ('welcome', 800, 90, 590000)"
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS phimai_schedule_promo_expiry(integer, integer)")
    op.execute("DROP FUNCTION IF EXISTS phimai_promo_expire_own()")
    op.execute("DROP FUNCTION IF EXISTS phimai_promo_grant(text)")
    op.execute(_ledger_post(""))
    op.execute("ALTER TABLE credit_ledger DROP CONSTRAINT ck_credit_ledger_kind")
    # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
    op.execute(
        f"ALTER TABLE credit_ledger ADD CONSTRAINT ck_credit_ledger_kind CHECK ({KINDS_P06})"
    )
    op.execute("DROP TABLE IF EXISTS promo_grants")
    op.execute("DROP TABLE IF EXISTS promo_campaigns")
