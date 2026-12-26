"""Billing against real PostgreSQL (P06, ADR 0013; handouts §17 acceptance).

Concurrent holds cannot overspend; a duplicate callback credits once; uncertain costs stay held.
"""

from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from phimai.billing import catalog
from phimai.billing.payments import MockPaymentProvider, ProviderPaymentStatus, VerifiedPayment
from phimai.billing.service import BillingPolicy, BillingService, PaymentOutcome
from phimai.core.config import Settings
from phimai.core.errors import (
    BudgetExhaustedError,
    CreditLimitReachedError,
    IdempotencyConflictError,
    InsufficientCreditError,
    InvalidSignatureError,
    InvalidStateError,
    NotFoundError,
    QuoteChangedError,
    QuoteExpiredError,
    RateLimitedError,
)
from phimai.persistence import billing as repo
from phimai.persistence.billing import HoldRow, OrderRow, QuoteRow
from phimai.persistence.database import create_system_db_engine
from phimai.persistence.rls import user_scope
from phimai.projects.service import ProjectService

pytestmark = pytest.mark.integration

SECRET = "t" * 48
VN = ZoneInfo("Asia/Ho_Chi_Minh")


@dataclass
class Clock:
    now: datetime

    def __call__(self) -> datetime:
        return self.now


def policy(**overrides: object) -> BillingPolicy:
    values: dict[str, object] = {
        "order_ttl": timedelta(minutes=15),
        "quote_ttl": timedelta(minutes=15),
        "user_daily_cap": 2000,
        "company_daily_cap_micros": 1_000_000,
        "timezone": VN,
    }
    values.update(overrides)
    return BillingPolicy(**values)  # type: ignore[arg-type]


@pytest.fixture
def clock() -> Clock:
    return Clock(datetime.now(UTC))


@pytest.fixture
def provider() -> MockPaymentProvider:
    return MockPaymentProvider(SECRET)


@pytest.fixture
def billing(runtime: AsyncEngine, provider: MockPaymentProvider, clock: Clock) -> BillingService:
    return BillingService(runtime, policy(), provider, clock=clock)


async def topup(
    billing: BillingService,
    provider: MockPaymentProvider,
    clock: Clock,
    user: UUID,
    package: str = "goi-100k",
) -> OrderRow:
    order = await billing.create_order(user, package, f"key-{uuid4().hex}")
    headers, body = provider.simulate(code=order.code, amount_vnd=order.amount_vnd, now=clock())
    await billing.handle_callback("mock", headers, body)
    return await billing.get_order(user, order.id)


async def new_project(runtime: AsyncEngine, user: UUID) -> UUID:
    return (await ProjectService(runtime, None).create_project(user, "Phim thử")).id


async def quote(billing: BillingService, user: UUID, project: UUID) -> QuoteRow:
    priced = catalog.price_production(seconds=8, scenes=2, voice=True)  # 400 + 40 = 440
    return await billing.issue_quote(user, project, priced, plan_version=1)


async def approve(billing: BillingService, user: UUID, q: QuoteRow) -> HoldRow:
    return await billing.approve_quote(
        user, q.id, expected_total=q.total, expected_pricing_version=q.pricing_version
    )


async def outcomes(owner: AsyncEngine, order_id: UUID) -> list[str]:
    async with owner.connect() as conn:
        rows = await conn.execute(
            text("SELECT outcome FROM payment_transactions WHERE order_id = :o ORDER BY outcome"),
            {"o": order_id},
        )
        return [row.outcome for row in rows]


async def assert_balance_matches_ledger(runtime: AsyncEngine, user: UUID) -> None:
    async with user_scope(runtime, user) as conn:
        assert await repo.ledger_totals(conn) == await repo.get_account(conn)


# ---- orders and callbacks ----------------------------------------------------------------------


async def test_orders_are_priced_by_the_server_and_idempotent(
    billing: BillingService, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    first = await billing.create_order(alice, "goi-50k", "key-0001-abc")
    assert (first.amount_vnd, first.credits, first.status) == (50_000, 500, "pending")
    assert (await billing.create_order(alice, "goi-50k", "key-0001-abc")).id == first.id
    with pytest.raises(IdempotencyConflictError):
        await billing.create_order(alice, "goi-200k", "key-0001-abc")
    other = await billing.create_order(alice, "goi-50k", "key-0002-abc")
    assert other.id != first.id
    assert other.code != first.code
    raced = await asyncio.gather(
        *(billing.create_order(alice, "goi-100k", "key-race-0001") for _ in range(6))
    )
    assert len({order.id for order in raced}) == 1


async def test_open_orders_per_user_are_capped(
    billing: BillingService, two_users: tuple[UUID, UUID]
) -> None:
    alice, bob = two_users
    for n in range(5):
        await billing.create_order(alice, "goi-50k", f"key-open-{n:04d}")
    with pytest.raises(RateLimitedError):
        await billing.create_order(alice, "goi-50k", "key-open-9999")
    assert (await billing.create_order(alice, "goi-50k", "key-open-0000")).status == "pending"
    await billing.create_order(bob, "goi-50k", "key-open-0000")  # per user, not global


async def test_concurrent_duplicate_callbacks_credit_once(
    billing: BillingService,
    provider: MockPaymentProvider,
    clock: Clock,
    two_users: tuple[UUID, UUID],
    owner: AsyncEngine,
    runtime: AsyncEngine,
) -> None:
    alice, _ = two_users
    order = await billing.create_order(alice, "goi-100k", "key-dup-0001")
    headers, body = provider.simulate(code=order.code, amount_vnd=order.amount_vnd, now=clock())
    acks = await asyncio.gather(*(billing.handle_callback("mock", headers, body) for _ in range(8)))
    assert all(ack == (200, {"success": True}) for ack in acks)  # every duplicate acknowledged
    paid = await billing.get_order(alice, order.id)
    assert paid.status == "paid"
    assert paid.paid_at is not None
    assert (await billing.balance(alice)).balance == 1100  # goi-100k: 1,000 + 100 bonus
    assert [entry.kind for entry in await billing.ledger(alice)] == ["topup"]
    assert await outcomes(owner, order.id) == ["credited"]
    await assert_balance_matches_ledger(runtime, alice)


async def test_a_second_payment_for_a_paid_order_is_kept_for_review(
    billing: BillingService,
    provider: MockPaymentProvider,
    clock: Clock,
    two_users: tuple[UUID, UUID],
    owner: AsyncEngine,
) -> None:
    alice, _ = two_users
    order = await topup(billing, provider, clock, alice)
    headers, body = provider.simulate(
        code=order.code,
        amount_vnd=order.amount_vnd,
        now=clock(),
        transaction_id=f"MOCK-SECOND-{uuid4().hex[:10]}",
    )
    await billing.handle_callback("mock", headers, body)
    assert (await billing.balance(alice)).balance == 1100  # goi-100k: 1,000 + 100 bonus
    assert await outcomes(owner, order.id) == ["credited", "order_not_payable"]


async def test_bad_signature_wrong_amount_or_failed_status_credit_nothing(
    billing: BillingService,
    provider: MockPaymentProvider,
    clock: Clock,
    two_users: tuple[UUID, UUID],
    owner: AsyncEngine,
) -> None:
    alice, _ = two_users
    order = await billing.create_order(alice, "goi-50k", "key-bad-0001")
    headers, body = provider.simulate(code=order.code, amount_vnd=order.amount_vnd, now=clock())
    with pytest.raises(InvalidSignatureError):
        await billing.handle_callback("mock", headers, body.replace(b"50000", b"5000000"))
    with pytest.raises(NotFoundError):
        await billing.handle_callback("sepay", headers, body)
    assert await outcomes(owner, order.id) == []  # nothing stored before verification
    for amount, status in ((49_000, "succeeded"), (50_000, "failed")):
        headers, body = provider.simulate(
            code=order.code, amount_vnd=amount, now=clock(), status=ProviderPaymentStatus(status)
        )
        await billing.handle_callback("mock", headers, body)
    assert (await billing.balance(alice)).balance == 0
    assert (await billing.get_order(alice, order.id)).status == "pending"
    assert await outcomes(owner, order.id) == ["amount_mismatch", "not_succeeded"]


async def test_unmatched_payments_are_recorded_once_without_credit(
    billing: BillingService, provider: MockPaymentProvider, clock: Clock, owner: AsyncEngine
) -> None:
    txn = f"MOCK-UNMATCHED-{uuid4().hex[:12].upper()}"
    headers, body = provider.simulate(
        code="PHIM00000000", amount_vnd=12_345, now=clock(), transaction_id=txn
    )
    payment = provider.verify_callback(headers, body, now=clock())
    try:
        assert await billing.apply_payment(payment) is PaymentOutcome.UNMATCHED
        assert await billing.apply_payment(payment) is PaymentOutcome.DUPLICATE
    finally:
        async with owner.begin() as conn:
            await conn.execute(text("SELECT set_config('phimai.ledger_purge', 'allow', true)"))
            await conn.execute(
                text("DELETE FROM payment_transactions WHERE provider_txn_id = :t"), {"t": txn}
            )


async def test_unpaid_orders_expire_and_a_late_exact_payment_still_credits(
    billing: BillingService,
    provider: MockPaymentProvider,
    clock: Clock,
    two_users: tuple[UUID, UUID],
    owner: AsyncEngine,
) -> None:
    alice, _ = two_users
    order = await billing.create_order(alice, "goi-50k", "key-late-0001")
    assert await billing.reconcile_order(alice, order.id) == "open"
    clock.now += timedelta(minutes=16)
    assert await billing.reconcile_order(alice, order.id) == "expired"
    assert (await billing.get_order(alice, order.id)).status == "expired"
    headers, body = provider.simulate(code=order.code, amount_vnd=order.amount_vnd, now=clock())
    await billing.handle_callback("mock", headers, body)  # the money arrived: credit it
    assert (await billing.get_order(alice, order.id)).status == "paid"
    assert (await billing.balance(alice)).balance == 500
    assert await outcomes(owner, order.id) == ["late_credited"]


class QueryingProvider(MockPaymentProvider):
    """The provider knows about a payment whose callback never arrived."""

    def __init__(self, secret: str) -> None:
        super().__init__(secret)
        self.paid: dict[str, VerifiedPayment] = {}

    async def query(self, code: str) -> VerifiedPayment | None:
        return self.paid.get(code)


async def test_reconciliation_credits_a_payment_whose_callback_was_lost(
    runtime: AsyncEngine, clock: Clock, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    provider = QueryingProvider(SECRET)
    billing = BillingService(runtime, policy(), provider, clock=clock)
    order = await billing.create_order(alice, "goi-200k", "key-lost-0001")
    provider.paid[order.code] = VerifiedPayment(
        provider="mock",
        provider_txn_id=f"MOCK-LOST-{uuid4().hex[:10]}",
        order_code=order.code,
        amount_vnd=order.amount_vnd,
        currency="VND",
        status=ProviderPaymentStatus.SUCCEEDED,
        occurred_at=clock(),
    )
    assert await billing.reconcile_order(alice, order.id) == "credited"
    assert await billing.reconcile_order(alice, order.id) == "closed"
    assert (await billing.balance(alice)).balance == 2400  # goi-200k: 2,000 + 400 bonus


async def test_billing_is_isolated_per_user(
    billing: BillingService,
    provider: MockPaymentProvider,
    clock: Clock,
    two_users: tuple[UUID, UUID],
) -> None:
    alice, bob = two_users
    order = await topup(billing, provider, clock, alice)
    with pytest.raises(NotFoundError):
        await billing.get_order(bob, order.id)
    assert await billing.list_orders(bob) == []
    assert (await billing.balance(bob)).balance == 0
    assert await billing.ledger(bob) == []


async def test_ledger_is_append_only_and_matches_the_balance(
    billing: BillingService,
    provider: MockPaymentProvider,
    clock: Clock,
    two_users: tuple[UUID, UUID],
    runtime: AsyncEngine,
    owner: AsyncEngine,
) -> None:
    alice, _ = two_users
    await topup(billing, provider, clock, alice)
    await assert_balance_matches_ledger(runtime, alice)
    for statement in (
        "UPDATE credit_ledger SET note = 'x'",
        "DELETE FROM credit_ledger",
        "UPDATE credit_accounts SET balance = 1000000000",
        "INSERT INTO credit_ledger (owner_id, kind, balance_delta, held_delta, balance_after, "
        "held_after, event_key) SELECT phimai_current_user_id(), 'topup', 9, 0, 9, 0, 'x:y'",
        "UPDATE payment_transactions SET amount_vnd = 1",
    ):
        with pytest.raises(DBAPIError):
            async with user_scope(runtime, alice) as conn:
                await conn.execute(text(statement))
    with pytest.raises(DBAPIError, match="append-only"):  # not even the owner role
        async with owner.begin() as conn:
            await conn.execute(
                text("UPDATE credit_ledger SET note = 'x' WHERE owner_id = :u"), {"u": alice}
            )
    assert (await billing.balance(alice)).balance == 1100  # goi-100k: 1,000 + 100 bonus


# ---- quotes and holds ------------------------------------------------------------------------


async def test_concurrent_approvals_cannot_overspend(
    billing: BillingService,
    provider: MockPaymentProvider,
    clock: Clock,
    two_users: tuple[UUID, UUID],
    runtime: AsyncEngine,
) -> None:
    alice, _ = two_users
    await topup(billing, provider, clock, alice)  # 1,000 credits
    project = await new_project(runtime, alice)
    quotes = [await quote(billing, alice, project) for _ in range(5)]  # 440 each
    results = await asyncio.gather(
        *(approve(billing, alice, q) for q in quotes), return_exceptions=True
    )
    approved = [r for r in results if isinstance(r, HoldRow)]
    refused = [r for r in results if isinstance(r, InsufficientCreditError)]
    assert (len(approved), len(refused)) == (2, 3)
    balance = await billing.balance(alice)
    assert (balance.balance, balance.held, balance.available) == (1100, 880, 220)
    await assert_balance_matches_ledger(runtime, alice)


async def test_the_daily_cap_limits_approvals(
    runtime: AsyncEngine,
    provider: MockPaymentProvider,
    clock: Clock,
    two_users: tuple[UUID, UUID],
) -> None:
    alice, _ = two_users
    billing = BillingService(runtime, policy(user_daily_cap=500), provider, clock=clock)
    await topup(billing, provider, clock, alice)
    project = await new_project(runtime, alice)
    await approve(billing, alice, await quote(billing, alice, project))
    with pytest.raises(CreditLimitReachedError) as refused:
        await approve(billing, alice, await quote(billing, alice, project))
    assert refused.value.retry_after_seconds > 0
    assert (await billing.balance(alice)).held == 440


async def test_approval_binds_total_pricing_version_and_expiry(
    billing: BillingService,
    provider: MockPaymentProvider,
    clock: Clock,
    two_users: tuple[UUID, UUID],
    runtime: AsyncEngine,
) -> None:
    alice, _ = two_users
    await topup(billing, provider, clock, alice)
    project = await new_project(runtime, alice)
    q = await quote(billing, alice, project)
    with pytest.raises(QuoteChangedError):
        await billing.approve_quote(
            alice, q.id, expected_total=q.total - 1, expected_pricing_version=q.pricing_version
        )
    with pytest.raises(QuoteChangedError):
        await billing.approve_quote(
            alice, q.id, expected_total=q.total, expected_pricing_version="2026.11-v0"
        )
    clock.now += timedelta(minutes=16)
    with pytest.raises(QuoteExpiredError):
        await approve(billing, alice, q)
    assert (await billing.balance(alice)).held == 0
    fresh = await quote(billing, alice, project)
    first, again = await approve(billing, alice, fresh), await approve(billing, alice, fresh)
    assert first.id == again.id  # approving twice holds once
    assert (await billing.balance(alice)).held == fresh.total


async def test_approval_rolls_back_with_the_callers_transaction(
    billing: BillingService,
    provider: MockPaymentProvider,
    clock: Clock,
    two_users: tuple[UUID, UUID],
    runtime: AsyncEngine,
) -> None:
    alice, _ = two_users
    await topup(billing, provider, clock, alice)
    q = await quote(billing, alice, await new_project(runtime, alice))

    class JobNotQueuedError(Exception):
        pass

    async def approve_then_fail_to_queue() -> None:
        async with user_scope(runtime, alice) as conn:
            await billing.approve_quote_in(
                conn,
                alice,
                q.id,
                expected_total=q.total,
                expected_pricing_version=q.pricing_version,
            )
            raise JobNotQueuedError  # e.g. queuing the production job failed (P07)

    with pytest.raises(JobNotQueuedError):
        await approve_then_fail_to_queue()
    assert (await billing.balance(alice)).held == 0
    assert (await approve(billing, alice, q)).amount == q.total


# ---- per-call reservations -------------------------------------------------------------------


async def held_project(
    billing: BillingService,
    provider: MockPaymentProvider,
    clock: Clock,
    runtime: AsyncEngine,
    user: UUID,
) -> HoldRow:
    await topup(billing, provider, clock, user)
    return await approve(
        billing, user, await quote(billing, user, await new_project(runtime, user))
    )


async def test_calls_settle_once_and_the_unused_hold_is_released(
    billing: BillingService,
    provider: MockPaymentProvider,
    clock: Clock,
    two_users: tuple[UUID, UUID],
    runtime: AsyncEngine,
    owner: AsyncEngine,
) -> None:
    alice, _ = two_users
    hold = await held_project(billing, provider, clock, runtime, alice)
    operation = uuid4()

    async def reserve(call_key: str, max_credits: int) -> UUID:
        row = await billing.reserve(
            alice,
            hold_id=hold.id,
            operation_id=operation,
            call_key=call_key,
            provider="mock",
            kind="video",
            max_credits=max_credits,
            max_cost_micros=0,
        )
        return row.id

    first = await reserve("scene-1:video", 100)
    assert await reserve("scene-1:video", 100) == first  # a retried job reserves once
    settled = await billing.settle(
        alice, first, credits=80, cost_micros=0, units=5, provider_ref="job-1"
    )
    again = await billing.settle(
        alice, first, credits=10, cost_micros=0, units=1, provider_ref=None
    )
    assert (settled.charged_credits, again.charged_credits) == (80, 80)  # charged exactly once
    await billing.release(alice, await reserve("scene-2:video", 100))
    with pytest.raises(InsufficientCreditError):
        await reserve("scene-3:video", 400)  # 440 - 80 charged leaves 360
    closed = await billing.close_hold(alice, hold.id)
    assert (closed.status, closed.charged, closed.released) == ("closed", 80, 360)
    balance = await billing.balance(alice)
    assert (balance.balance, balance.held) == (1020, 0)  # 1,100 - 80 charged
    assert [e.kind for e in await billing.ledger(alice)] == ["release", "charge", "hold", "topup"]
    async with owner.connect() as conn:
        usage = await conn.scalar(
            text("SELECT count(*) FROM usage_records WHERE operation_id = :o"), {"o": operation}
        )
    assert usage == 1
    await assert_balance_matches_ledger(runtime, alice)


async def test_uncertain_costs_keep_the_hold_until_reconciled(
    billing: BillingService,
    provider: MockPaymentProvider,
    clock: Clock,
    two_users: tuple[UUID, UUID],
    runtime: AsyncEngine,
) -> None:
    alice, _ = two_users
    hold = await held_project(billing, provider, clock, runtime, alice)
    reservation = await billing.reserve(
        alice,
        hold_id=hold.id,
        operation_id=uuid4(),
        call_key="scene-1:video",
        provider="mock",
        kind="video",
        max_credits=100,
        max_cost_micros=0,
    )
    await billing.mark_uncertain(alice, reservation.id, provider_ref="job-unknown")
    with pytest.raises(InvalidStateError):
        await billing.close_hold(alice, hold.id)  # no silent release
    assert (await billing.balance(alice)).held == 440
    await billing.settle(
        alice, reservation.id, credits=50, cost_micros=0, units=3, provider_ref="job-unknown"
    )
    closed = await billing.close_hold(alice, hold.id)
    assert (closed.charged, closed.released) == (50, 390)


@pytest.fixture
def far_day() -> datetime:
    """A billing day of its own: the company cost table is shared by every user."""
    return datetime(2090 + random.randint(0, 9), random.randint(1, 12), 5, 3, tzinfo=UTC)


async def test_the_company_daily_cost_cap_refuses_calls(
    runtime: AsyncEngine,
    provider: MockPaymentProvider,
    far_day: datetime,
    two_users: tuple[UUID, UUID],
    owner: AsyncEngine,
) -> None:
    alice, _ = two_users
    clock = Clock(far_day)
    billing = BillingService(runtime, policy(company_daily_cap_micros=1_000), provider, clock=clock)
    hold = await held_project(billing, provider, clock, runtime, alice)
    operation = uuid4()

    async def reserve(call_key: str, cost: int) -> UUID:
        row = await billing.reserve(
            alice,
            hold_id=hold.id,
            operation_id=operation,
            call_key=call_key,
            provider="kling",
            kind="video",
            max_credits=50,
            max_cost_micros=cost,
        )
        return row.id

    try:
        first = await reserve("a", 600)
        with pytest.raises(BudgetExhaustedError):
            await reserve("b", 600)
        await billing.settle(alice, first, credits=50, cost_micros=100, units=1, provider_ref=None)
        await reserve("c", 600)  # 100 spent + 600 reserved fits under 1,000
    finally:
        async with owner.begin() as conn:
            await conn.execute(
                text("DELETE FROM billing_daily_costs WHERE day = :d"),
                {"d": far_day.astimezone(VN).date()},
            )


async def test_a_refund_is_a_compensating_entry(
    billing: BillingService,
    provider: MockPaymentProvider,
    clock: Clock,
    two_users: tuple[UUID, UUID],
    runtime: AsyncEngine,
) -> None:
    alice, _ = two_users
    order = await topup(billing, provider, clock, alice, "goi-50k")
    refunded = await billing.refund_order(alice, order.id)
    assert refunded.status == "refunded"
    assert (await billing.balance(alice)).balance == 0
    assert [e.kind for e in await billing.ledger(alice)] == ["adjustment", "topup"]
    with pytest.raises(InvalidStateError):
        await billing.refund_order(alice, order.id)
    spent = await topup(billing, provider, clock, alice)  # 1,000
    await approve(billing, alice, await quote(billing, alice, await new_project(runtime, alice)))
    with pytest.raises(InsufficientCreditError):  # 440 already held: cannot take 1,000 back
        await billing.refund_order(alice, spent.id)
    await assert_balance_matches_ledger(runtime, alice)


# ---- reconciliation scheduling (relay) -----------------------------------------------------


async def test_the_relay_queues_one_reconciliation_per_due_order(
    billing: BillingService,
    two_users: tuple[UUID, UUID],
    owner: AsyncEngine,
    runtime: AsyncEngine,
    settings: Settings,
) -> None:
    alice, _ = two_users
    order = await billing.create_order(alice, "goi-50k", "key-sched-0001")
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "UPDATE payment_orders SET created_at = now() - interval '10 minutes' WHERE id = :o"
            ),
            {"o": order.id},
        )
    assert settings.relay_database_url is not None
    relay = create_system_db_engine(settings.relay_database_url)
    try:
        for _ in range(2):  # the second pass finds it already checked
            async with relay.begin() as conn:
                await repo.schedule_payment_reconciliation(conn, after_seconds=120, limit=500)
    finally:
        await relay.dispose()
    async with owner.connect() as conn:
        queued = await conn.scalar(
            text(
                "SELECT count(*) FROM operations o JOIN outbox_events e ON e.operation_id = o.id "
                "WHERE o.task_type = 'phimai.billing.reconcile_order' AND o.subject_id = :o"
            ),
            {"o": order.id},
        )
    assert queued == 1
    with pytest.raises(DBAPIError):  # the application role cannot schedule for other users
        async with user_scope(runtime, alice) as conn:
            await repo.schedule_payment_reconciliation(conn, after_seconds=0, limit=1)
