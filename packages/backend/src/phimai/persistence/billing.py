"""SQL for credits, payments, quotes, holds and metering (migration 0008).

Every function takes a connection from ``rls.user_scope`` unless it says otherwise; RLS limits
each statement to the scoped user's rows. Balances and the ledger change only through
``ledger_post`` (the ``phimai_ledger_post`` SECURITY DEFINER function). Literal SQL only.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


@dataclass(frozen=True, slots=True)
class PostResult:
    outcome: str  # posted | duplicate | insufficient | daily_cap
    balance: int
    held: int


@dataclass(frozen=True, slots=True)
class LedgerRow:
    id: int
    kind: str
    balance_delta: int
    held_delta: int
    balance_after: int
    held_after: int
    order_id: UUID | None
    hold_id: UUID | None
    reservation_id: UUID | None
    project_id: UUID | None
    note: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class OrderRow:
    id: UUID
    owner_id: UUID
    provider: str
    code: str
    package_id: str
    pricing_version: str
    credits: int
    amount_vnd: int
    currency: str
    status: str
    created_at: datetime
    expires_at: datetime
    paid_at: datetime | None


@dataclass(frozen=True, slots=True)
class QuoteRow:
    id: UUID
    owner_id: UUID
    project_id: UUID
    kind: str
    plan_version: int
    pricing_version: str
    lines: list[dict[str, Any]]
    retry_reserve: int
    total: int
    status: str
    issued_at: datetime
    expires_at: datetime
    approved_at: datetime | None


@dataclass(frozen=True, slots=True)
class HoldRow:
    id: UUID
    owner_id: UUID
    project_id: UUID
    quote_id: UUID
    amount: int
    reserved: int
    charged: int
    released: int
    status: str
    created_at: datetime
    closed_at: datetime | None


@dataclass(frozen=True, slots=True)
class ReservationRow:
    id: UUID
    owner_id: UUID
    hold_id: UUID
    operation_id: UUID
    call_key: str
    provider: str
    kind: str
    max_credits: int
    max_cost_micros: int
    cost_day: date
    status: str
    charged_credits: int | None
    cost_micros: int | None
    provider_ref: str | None


_ORDER_COLUMNS = (
    "id, owner_id, provider, code, package_id, pricing_version, credits, amount_vnd, currency, "
    "status, created_at, expires_at, paid_at"
)
_QUOTE_COLUMNS = (
    "id, owner_id, project_id, kind, plan_version, pricing_version, lines, retry_reserve, total, "
    "status, issued_at, expires_at, approved_at"
)
_HOLD_COLUMNS = (
    "id, owner_id, project_id, quote_id, amount, reserved, charged, released, status, "
    "created_at, closed_at"
)
_RESERVATION_COLUMNS = (
    "id, owner_id, hold_id, operation_id, call_key, provider, kind, max_credits, "
    "max_cost_micros, cost_day, status, charged_credits, cost_micros, provider_ref"
)


# ---- accounts and ledger ---------------------------------------------------------------------


async def ledger_post(
    conn: AsyncConnection,
    *,
    kind: str,
    balance_delta: int,
    held_delta: int,
    event_key: str,
    order_id: UUID | None = None,
    hold_id: UUID | None = None,
    reservation_id: UUID | None = None,
    project_id: UUID | None = None,
    note: str = "",
    hold_cap: int | None = None,
    cap_since: datetime | None = None,
) -> PostResult:
    row = (
        await conn.execute(
            text(
                "SELECT outcome, balance, held FROM phimai_ledger_post(:kind, :balance_delta, "
                ":held_delta, :event_key, :order_id, :hold_id, :reservation_id, :project_id, "
                ":note, :hold_cap, :cap_since)"
            ),
            {
                "kind": kind,
                "balance_delta": balance_delta,
                "held_delta": held_delta,
                "event_key": event_key,
                "order_id": order_id,
                "hold_id": hold_id,
                "reservation_id": reservation_id,
                "project_id": project_id,
                "note": note,
                "hold_cap": hold_cap,
                "cap_since": cap_since,
            },
        )
    ).one()
    return PostResult(row.outcome, row.balance, row.held)


async def get_account(conn: AsyncConnection) -> tuple[int, int]:
    row = (await conn.execute(text("SELECT balance, held FROM credit_accounts"))).one_or_none()
    return (row.balance, row.held) if row is not None else (0, 0)


async def list_ledger(conn: AsyncConnection, limit: int) -> list[LedgerRow]:
    result = await conn.execute(
        text(
            "SELECT id, kind, balance_delta, held_delta, balance_after, held_after, order_id, "
            "hold_id, reservation_id, project_id, note, created_at FROM credit_ledger "
            "ORDER BY id DESC LIMIT :limit"
        ),
        {"limit": limit},
    )
    return [LedgerRow(**row._mapping) for row in result]


async def ledger_totals(conn: AsyncConnection) -> tuple[int, int]:
    """Sum of every ledger delta for the scoped user: must equal the account (an invariant)."""
    row = (
        await conn.execute(
            text(
                "SELECT coalesce(sum(balance_delta), 0) AS b, coalesce(sum(held_delta), 0) AS h "
                "FROM credit_ledger"
            )
        )
    ).one()
    return int(row.b), int(row.h)


# ---- payment orders and transactions ---------------------------------------------------------


async def insert_order(
    conn: AsyncConnection,
    *,
    order_id: UUID,
    owner_id: UUID,
    provider: str,
    code: str,
    package_id: str,
    pricing_version: str,
    credits: int,
    amount_vnd: int,
    expires_at: datetime,
) -> OrderRow | None:
    """None when the code is already taken for this provider (retry with another code)."""
    row = (
        await conn.execute(
            text(
                "INSERT INTO payment_orders (id, owner_id, provider, code, package_id, "
                "pricing_version, credits, amount_vnd, expires_at) VALUES (:id, :owner, "
                ":provider, :code, :package, :version, :credits, :amount, :expires) "
                "ON CONFLICT (provider, code) DO NOTHING RETURNING id, owner_id, provider, code, "
                "package_id, pricing_version, credits, amount_vnd, currency, status, created_at, "
                "expires_at, paid_at"
            ),
            {
                "id": order_id,
                "owner": owner_id,
                "provider": provider,
                "code": code,
                "package": package_id,
                "version": pricing_version,
                "credits": credits,
                "amount": amount_vnd,
                "expires": expires_at,
            },
        )
    ).one_or_none()
    return OrderRow(**row._mapping) if row is not None else None


async def get_order(
    conn: AsyncConnection, order_id: UUID, *, for_update: bool = False
) -> OrderRow | None:
    if for_update:
        statement = text(
            "SELECT id, owner_id, provider, code, package_id, pricing_version, credits, "
            "amount_vnd, currency, status, created_at, expires_at, paid_at FROM payment_orders "
            "WHERE id = :id FOR UPDATE"
        )
    else:
        statement = text(
            "SELECT id, owner_id, provider, code, package_id, pricing_version, credits, "
            "amount_vnd, currency, status, created_at, expires_at, paid_at FROM payment_orders "
            "WHERE id = :id"
        )
    row = (await conn.execute(statement, {"id": order_id})).one_or_none()
    return OrderRow(**row._mapping) if row is not None else None


async def get_order_by_code_for_update(
    conn: AsyncConnection, provider: str, code: str
) -> OrderRow | None:
    row = (
        await conn.execute(
            text(
                "SELECT id, owner_id, provider, code, package_id, pricing_version, credits, "
                "amount_vnd, currency, status, created_at, expires_at, paid_at "
                "FROM payment_orders WHERE provider = :provider AND code = :code FOR UPDATE"
            ),
            {"provider": provider, "code": code},
        )
    ).one_or_none()
    return OrderRow(**row._mapping) if row is not None else None


async def count_open_orders(conn: AsyncConnection) -> int:
    value = await conn.scalar(
        text("SELECT count(*) FROM payment_orders WHERE status IN ('pending', 'confirming')")
    )
    return int(value or 0)


async def list_orders(conn: AsyncConnection, limit: int) -> list[OrderRow]:
    result = await conn.execute(
        text(
            "SELECT id, owner_id, provider, code, package_id, pricing_version, credits, "
            "amount_vnd, currency, status, created_at, expires_at, paid_at FROM payment_orders "
            "ORDER BY created_at DESC LIMIT :limit"
        ),
        {"limit": limit},
    )
    return [OrderRow(**row._mapping) for row in result]


async def set_order_status(
    conn: AsyncConnection, order_id: UUID, status: str, *, paid_at: datetime | None
) -> None:
    await conn.execute(
        text(
            "UPDATE payment_orders SET status = :status, paid_at = :paid_at, updated_at = now() "
            "WHERE id = :id"
        ),
        {"id": order_id, "status": status, "paid_at": paid_at},
    )


async def order_owner(conn: AsyncConnection, provider: str, code: str) -> UUID | None:
    """Any runtime connection (no user scope needed): who owns the order with this code."""
    value = await conn.scalar(
        text("SELECT phimai_payment_order_owner(:provider, :code)"),
        {"provider": provider, "code": code},
    )
    return value if isinstance(value, UUID) else None


async def insert_transaction(
    conn: AsyncConnection,
    *,
    provider: str,
    provider_txn_id: str,
    owner_id: UUID,
    order_id: UUID,
    order_code: str,
    amount_vnd: int,
    currency: str,
    provider_status: str,
    outcome: str,
    occurred_at: datetime | None,
    evidence: dict[str, str],
) -> bool:
    """False when this provider transaction was already recorded (a duplicate callback)."""
    row = (
        await conn.execute(
            text(
                "INSERT INTO payment_transactions (provider, provider_txn_id, owner_id, order_id, "
                "order_code, amount_vnd, currency, provider_status, outcome, occurred_at, "
                "evidence) VALUES (:provider, :txn, :owner, :order_id, :code, :amount, "
                ":currency, :status, :outcome, :occurred, CAST(:evidence AS jsonb)) "
                "ON CONFLICT (provider, provider_txn_id) DO NOTHING RETURNING id"
            ),
            {
                "provider": provider,
                "txn": provider_txn_id,
                "owner": owner_id,
                "order_id": order_id,
                "code": order_code,
                "amount": amount_vnd,
                "currency": currency,
                "status": provider_status,
                "outcome": outcome,
                "occurred": occurred_at,
                "evidence": json.dumps(evidence, sort_keys=True),
            },
        )
    ).one_or_none()
    return row is not None


async def transaction_recorded(conn: AsyncConnection, provider: str, provider_txn_id: str) -> bool:
    """Whether the scoped user already has this provider transaction."""
    value = await conn.scalar(
        text(
            "SELECT 1 FROM payment_transactions WHERE provider = :provider "
            "AND provider_txn_id = :txn"
        ),
        {"provider": provider, "txn": provider_txn_id},
    )
    return value is not None


async def record_unmatched_payment(
    conn: AsyncConnection,
    *,
    provider: str,
    provider_txn_id: str,
    order_code: str,
    amount_vnd: int,
    currency: str,
    provider_status: str,
    occurred_at: datetime | None,
    evidence: dict[str, str],
) -> bool:
    """Any runtime connection: store a payment that matches no order (False if a duplicate)."""
    value = await conn.scalar(
        text(
            "SELECT phimai_record_unmatched_payment(:provider, :txn, :code, :amount, :currency, "
            ":status, :occurred, CAST(:evidence AS jsonb))"
        ),
        {
            "provider": provider,
            "txn": provider_txn_id,
            "code": order_code,
            "amount": amount_vnd,
            "currency": currency,
            "status": provider_status,
            "occurred": occurred_at,
            "evidence": json.dumps(evidence, sort_keys=True),
        },
    )
    return bool(value)


async def schedule_payment_reconciliation(
    conn: AsyncConnection, *, after_seconds: int, limit: int
) -> int:
    """Relay connection (phimai_system): queue reconcile operations for due open orders."""
    value = await conn.scalar(
        text("SELECT phimai_schedule_payment_reconciliation(:after, :limit)"),
        {"after": after_seconds, "limit": limit},
    )
    return int(value or 0)


# ---- promotional credits (migration 0010, ADR 0015) -----------------------------------------


@dataclass(frozen=True, slots=True)
class PromoGrantResult:
    outcome: str  # granted, duplicate, inactive, budget_exhausted, unknown
    grant_id: UUID | None
    credits: int
    expires_at: datetime | None


@dataclass(frozen=True, slots=True)
class PromoSummary:
    remaining: int  # unspent promotional credits that have not expired
    next_expiry: datetime | None


async def promo_grant(conn: AsyncConnection, campaign: str) -> PromoGrantResult:
    """Grant the current user a campaign's credits once, within the campaign budget."""
    row = (
        await conn.execute(
            text("SELECT outcome, grant_id, credits, expires_at FROM phimai_promo_grant(:c)"),
            {"c": campaign},
        )
    ).one()
    return PromoGrantResult(row.outcome, row.grant_id, int(row.credits), row.expires_at)


async def promo_expire_own(conn: AsyncConnection) -> int:
    """Remove the current user's expired, unspent promotional credits (as much as is free)."""
    return int(await conn.scalar(text("SELECT phimai_promo_expire_own()")) or 0)


async def promo_summary(conn: AsyncConnection) -> PromoSummary:
    row = (
        await conn.execute(
            text(
                "SELECT coalesce(sum(remaining), 0) AS remaining, min(expires_at) AS next_expiry "
                "FROM promo_grants WHERE remaining > 0 AND expires_at > now()"
            )
        )
    ).one()
    return PromoSummary(int(row.remaining), row.next_expiry)


async def schedule_promo_expiry(conn: AsyncConnection, *, after_seconds: int, limit: int) -> int:
    """Relay connection (phimai_system): queue expiry operations for users with expired gifts."""
    value = await conn.scalar(
        text("SELECT phimai_schedule_promo_expiry(:after, :limit)"),
        {"after": after_seconds, "limit": limit},
    )
    return int(value or 0)


# ---- idempotency keys ----------------------------------------------------------------------


async def claim_idempotency_key(
    conn: AsyncConnection,
    *,
    owner_id: UUID,
    scope: str,
    key: str,
    fingerprint: str,
    resource_id: UUID,
) -> tuple[bool, str, UUID]:
    """Insert the key or read the existing one: (claimed, stored fingerprint, stored resource).

    A concurrent request with the same key waits on the primary key until the first commits."""
    row = (
        await conn.execute(
            text(
                "INSERT INTO idempotency_keys (owner_id, scope, key, fingerprint, resource_id) "
                "VALUES (:owner, :scope, :key, :fingerprint, :resource) "
                "ON CONFLICT (owner_id, scope, key) DO NOTHING RETURNING fingerprint, resource_id"
            ),
            {
                "owner": owner_id,
                "scope": scope,
                "key": key,
                "fingerprint": fingerprint,
                "resource": resource_id,
            },
        )
    ).one_or_none()
    if row is not None:
        return True, row.fingerprint, row.resource_id
    existing = (
        await conn.execute(
            text(
                "SELECT fingerprint, resource_id FROM idempotency_keys "
                "WHERE owner_id = :owner AND scope = :scope AND key = :key"
            ),
            {"owner": owner_id, "scope": scope, "key": key},
        )
    ).one()
    return False, existing.fingerprint, existing.resource_id


# ---- quotes and holds ------------------------------------------------------------------------


async def insert_quote(
    conn: AsyncConnection,
    *,
    owner_id: UUID,
    project_id: UUID,
    kind: str,
    plan_version: int,
    pricing_version: str,
    lines: list[dict[str, Any]],
    retry_reserve: int,
    total: int,
    expires_at: datetime,
) -> QuoteRow:
    row = (
        await conn.execute(
            text(
                "INSERT INTO credit_quotes (owner_id, project_id, kind, plan_version, "
                "pricing_version, lines, retry_reserve, total, expires_at) VALUES (:owner, "
                ":project, :kind, :plan, :version, CAST(:lines AS jsonb), :reserve, :total, "
                ":expires) RETURNING id, owner_id, project_id, kind, plan_version, "
                "pricing_version, lines, retry_reserve, total, status, issued_at, expires_at, "
                "approved_at"
            ),
            {
                "owner": owner_id,
                "project": project_id,
                "kind": kind,
                "plan": plan_version,
                "version": pricing_version,
                "lines": json.dumps(lines, ensure_ascii=False),
                "reserve": retry_reserve,
                "total": total,
                "expires": expires_at,
            },
        )
    ).one()
    return QuoteRow(**row._mapping)


async def get_quote(conn: AsyncConnection, quote_id: UUID) -> QuoteRow | None:
    row = (
        await conn.execute(
            text(
                "SELECT id, owner_id, project_id, kind, plan_version, pricing_version, lines, "
                "retry_reserve, total, status, issued_at, expires_at, approved_at "
                "FROM credit_quotes WHERE id = :id"
            ),
            {"id": quote_id},
        )
    ).one_or_none()
    return QuoteRow(**row._mapping) if row is not None else None


async def get_quote_for_update(conn: AsyncConnection, quote_id: UUID) -> QuoteRow | None:
    row = (
        await conn.execute(
            text(
                "SELECT id, owner_id, project_id, kind, plan_version, pricing_version, lines, "
                "retry_reserve, total, status, issued_at, expires_at, approved_at "
                "FROM credit_quotes WHERE id = :id FOR UPDATE"
            ),
            {"id": quote_id},
        )
    ).one_or_none()
    return QuoteRow(**row._mapping) if row is not None else None


async def set_quote_status(
    conn: AsyncConnection, quote_id: UUID, status: str, *, approved_at: datetime | None
) -> None:
    await conn.execute(
        text("UPDATE credit_quotes SET status = :status, approved_at = :at WHERE id = :id"),
        {"id": quote_id, "status": status, "at": approved_at},
    )


async def insert_hold(
    conn: AsyncConnection,
    *,
    hold_id: UUID,
    owner_id: UUID,
    project_id: UUID,
    quote_id: UUID,
    amount: int,
) -> HoldRow:
    row = (
        await conn.execute(
            text(
                "INSERT INTO credit_holds (id, owner_id, project_id, quote_id, amount) VALUES "
                "(:id, :owner, :project, :quote, :amount) RETURNING id, owner_id, project_id, "
                "quote_id, amount, reserved, charged, released, status, created_at, closed_at"
            ),
            {
                "id": hold_id,
                "owner": owner_id,
                "project": project_id,
                "quote": quote_id,
                "amount": amount,
            },
        )
    ).one()
    return HoldRow(**row._mapping)


async def get_hold(
    conn: AsyncConnection, hold_id: UUID, *, for_update: bool = False
) -> HoldRow | None:
    if for_update:
        statement = text(
            "SELECT id, owner_id, project_id, quote_id, amount, reserved, charged, released, "
            "status, created_at, closed_at FROM credit_holds WHERE id = :id FOR UPDATE"
        )
    else:
        statement = text(
            "SELECT id, owner_id, project_id, quote_id, amount, reserved, charged, released, "
            "status, created_at, closed_at FROM credit_holds WHERE id = :id"
        )
    row = (await conn.execute(statement, {"id": hold_id})).one_or_none()
    return HoldRow(**row._mapping) if row is not None else None


async def get_hold_by_quote(conn: AsyncConnection, quote_id: UUID) -> HoldRow | None:
    row = (
        await conn.execute(
            text(
                "SELECT id, owner_id, project_id, quote_id, amount, reserved, charged, released, "
                "status, created_at, closed_at FROM credit_holds WHERE quote_id = :quote"
            ),
            {"quote": quote_id},
        )
    ).one_or_none()
    return HoldRow(**row._mapping) if row is not None else None


async def update_hold_amounts(
    conn: AsyncConnection, hold_id: UUID, *, reserved_delta: int, charged_delta: int
) -> None:
    await conn.execute(
        text(
            "UPDATE credit_holds SET reserved = reserved + :reserved, "
            "charged = charged + :charged WHERE id = :id"
        ),
        {"id": hold_id, "reserved": reserved_delta, "charged": charged_delta},
    )


async def close_hold(conn: AsyncConnection, hold_id: UUID, *, released: int) -> HoldRow:
    row = (
        await conn.execute(
            text(
                "UPDATE credit_holds SET released = :released, status = 'closed', "
                "closed_at = now() WHERE id = :id RETURNING id, owner_id, project_id, quote_id, "
                "amount, reserved, charged, released, status, created_at, closed_at"
            ),
            {"id": hold_id, "released": released},
        )
    ).one()
    return HoldRow(**row._mapping)


# ---- per-call reservations and usage -------------------------------------------------------


async def insert_reservation(
    conn: AsyncConnection,
    *,
    owner_id: UUID,
    hold_id: UUID,
    operation_id: UUID,
    call_key: str,
    provider: str,
    kind: str,
    max_credits: int,
    max_cost_micros: int,
    cost_day: date,
) -> ReservationRow | None:
    """None when this (operation, call) was already reserved: the caller reads it instead."""
    row = (
        await conn.execute(
            text(
                "INSERT INTO credit_reservations (owner_id, hold_id, operation_id, call_key, "
                "provider, kind, max_credits, max_cost_micros, cost_day) VALUES (:owner, :hold, "
                ":operation, :call_key, :provider, :kind, :max_credits, :max_cost, :day) "
                "ON CONFLICT (operation_id, call_key) DO NOTHING RETURNING id, owner_id, hold_id, "
                "operation_id, call_key, provider, kind, max_credits, max_cost_micros, cost_day, "
                "status, charged_credits, cost_micros, provider_ref"
            ),
            {
                "owner": owner_id,
                "hold": hold_id,
                "operation": operation_id,
                "call_key": call_key,
                "provider": provider,
                "kind": kind,
                "max_credits": max_credits,
                "max_cost": max_cost_micros,
                "day": cost_day,
            },
        )
    ).one_or_none()
    return ReservationRow(**row._mapping) if row is not None else None


async def get_reservation_by_call(
    conn: AsyncConnection, operation_id: UUID, call_key: str
) -> ReservationRow | None:
    row = (
        await conn.execute(
            text(
                "SELECT id, owner_id, hold_id, operation_id, call_key, provider, kind, "
                "max_credits, max_cost_micros, cost_day, status, charged_credits, cost_micros, "
                "provider_ref FROM credit_reservations "
                "WHERE operation_id = :operation AND call_key = :call_key"
            ),
            {"operation": operation_id, "call_key": call_key},
        )
    ).one_or_none()
    return ReservationRow(**row._mapping) if row is not None else None


async def get_reservation_for_update(
    conn: AsyncConnection, reservation_id: UUID
) -> ReservationRow | None:
    row = (
        await conn.execute(
            text(
                "SELECT id, owner_id, hold_id, operation_id, call_key, provider, kind, "
                "max_credits, max_cost_micros, cost_day, status, charged_credits, cost_micros, "
                "provider_ref FROM credit_reservations WHERE id = :id FOR UPDATE"
            ),
            {"id": reservation_id},
        )
    ).one_or_none()
    return ReservationRow(**row._mapping) if row is not None else None


async def set_reservation_outcome(
    conn: AsyncConnection,
    reservation_id: UUID,
    *,
    status: str,
    charged_credits: int | None,
    cost_micros: int | None,
    provider_ref: str | None,
) -> None:
    await conn.execute(
        text(
            "UPDATE credit_reservations SET status = :status, charged_credits = :credits, "
            "cost_micros = :cost, provider_ref = coalesce(:ref, provider_ref), "
            "updated_at = now() WHERE id = :id"
        ),
        {
            "id": reservation_id,
            "status": status,
            "credits": charged_credits,
            "cost": cost_micros,
            "ref": provider_ref,
        },
    )


async def count_open_reservations(conn: AsyncConnection, hold_id: UUID) -> int:
    value = await conn.scalar(
        text(
            "SELECT count(*) FROM credit_reservations WHERE hold_id = :hold "
            "AND status IN ('reserved', 'uncertain')"
        ),
        {"hold": hold_id},
    )
    return int(value or 0)


async def insert_usage(
    conn: AsyncConnection,
    *,
    owner_id: UUID,
    project_id: UUID,
    operation_id: UUID,
    reservation_id: UUID,
    provider: str,
    kind: str,
    units: int,
    customer_credits: int,
    cost_micros: int,
    provider_ref: str | None,
) -> None:
    await conn.execute(
        text(
            "INSERT INTO usage_records (owner_id, project_id, operation_id, reservation_id, "
            "provider, kind, units, customer_credits, cost_micros, provider_ref) VALUES (:owner, "
            ":project, :operation, :reservation, :provider, :kind, :units, :credits, :cost, :ref)"
        ),
        {
            "owner": owner_id,
            "project": project_id,
            "operation": operation_id,
            "reservation": reservation_id,
            "provider": provider,
            "kind": kind,
            "units": units,
            "credits": customer_credits,
            "cost": cost_micros,
            "ref": provider_ref,
        },
    )


# ---- company-wide daily provider cost (no RLS: service code only) --------------------------


async def reserve_company_cost(
    conn: AsyncConnection, *, day: date, micros: int, cap_micros: int
) -> bool:
    """Reserve provider cost against the day's company cap, atomically. False if over the cap."""
    if micros == 0:
        return True
    row = (
        await conn.execute(
            text(
                "INSERT INTO billing_daily_costs AS c (day, reserved_micros) "
                "SELECT :day, :micros WHERE :micros <= :cap "
                "ON CONFLICT (day) DO UPDATE SET reserved_micros = c.reserved_micros + :micros, "
                "updated_at = now() "
                "WHERE c.reserved_micros + c.spent_micros + :micros <= :cap RETURNING day"
            ),
            {"day": day, "micros": micros, "cap": cap_micros},
        )
    ).one_or_none()
    return row is not None


async def finish_company_cost(
    conn: AsyncConnection, *, day: date, reserved_micros: int, spent_micros: int
) -> None:
    """Turn a reservation into spend (spent may differ from what was reserved), or release it."""
    if reserved_micros == 0 and spent_micros == 0:
        return
    await conn.execute(
        text(
            "INSERT INTO billing_daily_costs AS c (day, spent_micros) VALUES (:day, :spent) "
            "ON CONFLICT (day) DO UPDATE SET "
            "reserved_micros = greatest(c.reserved_micros - :reserved, 0), "
            "spent_micros = c.spent_micros + :spent, updated_at = now()"
        ),
        {"day": day, "reserved": reserved_micros, "spent": spent_micros},
    )
