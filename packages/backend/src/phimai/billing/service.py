"""Credits, payments, quotes, holds and per-call reservations (P06, ADR 0013; skills S08).

Invariants (each is tested):

- A balance changes only with a ledger row, in one statement (``phimai_ledger_post``). Available
  credit is never negative, and concurrent holds cannot overspend: the account row is locked.
- A payment is credited once. The callback is verified before anything is stored. The order is
  locked, the provider transaction is unique, and the ledger event ``order:<id>:paid`` is
  unique. A redirect or a user's "I have paid" never credits anything.
- A wrong amount or currency, or a second payment for a paid order, is stored for review and
  credits nothing.
- Approval binds the quote id, total, pricing version and expiry, and holds credits atomically
  with the caller's other writes (P07 adds the production job in the same transaction).
- A paid provider call reserves its maximum (customer credits within the hold, provider cost
  within the company's daily cap) before it runs, and is settled exactly once. An uncertain
  outcome keeps both reservations until it is reconciled: a hold with uncertain costs cannot
  close, so nothing is silently released.
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from phimai.billing import catalog
from phimai.billing.payments import (
    Checkout,
    PaymentProvider,
    ProviderPaymentStatus,
    VerifiedPayment,
)
from phimai.core.config import Settings
from phimai.core.errors import (
    BudgetExhaustedError,
    ConflictError,
    CreditLimitReachedError,
    IdempotencyConflictError,
    InsufficientCreditError,
    InvalidStateError,
    NotFoundError,
    PaymentsUnavailableError,
    PromoUnavailableError,
    QuoteChangedError,
    QuoteExpiredError,
    RateLimitedError,
)
from phimai.persistence import billing as repo
from phimai.persistence.billing import (
    HoldRow,
    LedgerRow,
    OrderRow,
    PromoGrantResult,
    QuoteRow,
    ReservationRow,
)
from phimai.persistence.database import DatabaseEngine, DbConnection
from phimai.persistence.rls import user_scope

logger = logging.getLogger("phimai.billing")

ORDER_SCOPE = "payments.order"
ORDER_CODE_PREFIX = "PHIM"
# No 0/O or 1/I: the code is typed into a banking app's transfer note.
ORDER_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
OPEN_ORDER_STATUSES = frozenset({"pending", "confirming"})
# Open orders per user: each one is checked with the provider until it closes, so an unbounded
# number would let one user flood the reconciliation queue.
MAX_OPEN_ORDERS = 5


class PaymentOutcome(StrEnum):
    CREDITED = "credited"
    LATE_CREDITED = "late_credited"  # an exact payment that arrived after the order expired
    DUPLICATE = "duplicate"
    AMOUNT_MISMATCH = "amount_mismatch"
    CURRENCY_MISMATCH = "currency_mismatch"
    ORDER_NOT_PAYABLE = "order_not_payable"
    NOT_SUCCEEDED = "not_succeeded"
    UNMATCHED = "unmatched"


WELCOME_CAMPAIGN = "welcome"  # seeded by migration 0010: 800 credits, 90 days

CREDITING = frozenset({PaymentOutcome.CREDITED, PaymentOutcome.LATE_CREDITED})


@dataclass(frozen=True, slots=True)
class Balance:
    balance: int
    held: int
    promo: int = 0  # unspent gift credits included in balance; they are spent first
    promo_expires_at: datetime | None = None

    @property
    def available(self) -> int:
        return self.balance - self.held


@dataclass(frozen=True, slots=True)
class BillingPolicy:
    order_ttl: timedelta
    quote_ttl: timedelta
    user_daily_cap: int
    company_daily_cap_micros: int
    timezone: ZoneInfo

    @classmethod
    def from_settings(cls, settings: Settings) -> BillingPolicy:
        return cls(
            order_ttl=timedelta(seconds=settings.order_ttl_seconds),
            quote_ttl=timedelta(seconds=settings.quote_ttl_seconds),
            user_daily_cap=settings.user_daily_credit_cap,
            company_daily_cap_micros=settings.company_daily_cost_cap_micros,
            timezone=ZoneInfo(settings.billing_timezone),
        )

    def billing_day(self, now: datetime) -> date:
        return now.astimezone(self.timezone).date()

    def day_start(self, now: datetime) -> datetime:
        return datetime.combine(self.billing_day(now), time.min, tzinfo=self.timezone)

    def seconds_until_next_day(self, now: datetime) -> int:
        tomorrow = self.day_start(now) + timedelta(days=1)
        return max(1, int((tomorrow - now).total_seconds()))


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _fingerprint(payload: dict[str, object]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _order_code() -> str:
    return ORDER_CODE_PREFIX + "".join(secrets.choice(ORDER_CODE_ALPHABET) for _ in range(8))


class BillingService:
    def __init__(
        self,
        engine: DatabaseEngine,
        policy: BillingPolicy,
        provider: PaymentProvider | None,
        *,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._engine = engine
        self._policy = policy
        self._provider = provider  # None: payments disabled (orders answer 503)
        self._clock = clock

    @property
    def provider(self) -> PaymentProvider | None:
        return self._provider

    # ---- balance and history -----------------------------------------------------------------

    async def balance(self, owner_id: UUID) -> Balance:
        async with user_scope(self._engine, owner_id) as conn:
            balance, held = await repo.get_account(conn)
            promo = await repo.promo_summary(conn)
        return Balance(balance, held, min(promo.remaining, balance), promo.next_expiry)

    # ---- promotional credits (ADR 0015) -------------------------------------------------------

    async def claim_promo(
        self, owner_id: UUID, campaign: str = WELCOME_CAMPAIGN
    ) -> PromoGrantResult:
        """Grant a campaign's credits once per user. Claiming again returns the same grant."""
        async with user_scope(self._engine, owner_id) as conn:
            result = await repo.promo_grant(conn, campaign)
        if result.outcome == "unknown":
            raise NotFoundError("unknown promotion")
        if result.outcome in {"inactive", "budget_exhausted"}:
            raise PromoUnavailableError(result.outcome)
        return result

    async def expire_promos(self, owner_id: UUID) -> int:
        async with user_scope(self._engine, owner_id) as conn:
            return await repo.promo_expire_own(conn)

    async def ledger(self, owner_id: UUID, limit: int = 50) -> list[LedgerRow]:
        async with user_scope(self._engine, owner_id) as conn:
            return await repo.list_ledger(conn, limit)

    # ---- orders -----------------------------------------------------------------------------

    async def create_order(self, owner_id: UUID, package_id: str, idempotency_key: str) -> OrderRow:
        """Price an order from the server catalog. The same key and package return the same
        order; the same key with another package is a conflict (handouts §16)."""
        provider = self._require_provider()
        package = catalog.package(package_id)
        fingerprint = _fingerprint({"package_id": package_id})
        async with user_scope(self._engine, owner_id) as conn:
            order_id = uuid4()
            claimed, stored, resource = await repo.claim_idempotency_key(
                conn,
                owner_id=owner_id,
                scope=ORDER_SCOPE,
                key=idempotency_key,
                fingerprint=fingerprint,
                resource_id=order_id,
            )
            if not claimed:
                if stored != fingerprint:
                    raise IdempotencyConflictError("key reused with another payload")
                existing = await repo.get_order(conn, resource)
                if existing is None:
                    raise NotFoundError("order not visible")
                return existing
            if await repo.count_open_orders(conn) >= MAX_OPEN_ORDERS:
                raise RateLimitedError(
                    "too many open orders",
                    retry_after_seconds=int(self._policy.order_ttl.total_seconds()),
                )
            expires_at = self._clock() + self._policy.order_ttl
            for _ in range(5):  # a code collision is astronomically rare; retry a few times
                order = await repo.insert_order(
                    conn,
                    order_id=order_id,
                    owner_id=owner_id,
                    provider=provider.name,
                    code=_order_code(),
                    package_id=package.id,
                    pricing_version=catalog.PRICING_VERSION,
                    credits=package.credits,
                    amount_vnd=package.price_vnd,
                    expires_at=expires_at,
                )
                if order is not None:
                    logger.info(
                        "payment order created",
                        extra={"fields": {"order_id": str(order.id), "package": package.id}},
                    )
                    return order
        raise ConflictError("could not allocate an order code")

    async def get_order(self, owner_id: UUID, order_id: UUID) -> OrderRow:
        async with user_scope(self._engine, owner_id) as conn:
            order = await repo.get_order(conn, order_id)
        if order is None:
            raise NotFoundError("order not visible")
        return order

    async def list_orders(self, owner_id: UUID, limit: int = 20) -> list[OrderRow]:
        async with user_scope(self._engine, owner_id) as conn:
            return await repo.list_orders(conn, limit)

    def checkout(self, order: OrderRow) -> Checkout:
        return self._require_provider().checkout(code=order.code, amount_vnd=order.amount_vnd)

    # ---- provider callbacks and reconciliation -----------------------------------------------

    async def handle_callback(
        self, provider_name: str, headers: dict[str, str], body: bytes
    ) -> tuple[int, dict[str, object]]:
        provider = self._provider
        if provider is None or provider.name != provider_name:
            raise NotFoundError("no such payment provider")
        verified = provider.verify_callback(headers, body, now=self._clock())
        outcome = await self.apply_payment(verified)
        logger.info(
            "payment callback processed",
            extra={"fields": {"provider": provider.name, "outcome": outcome.value}},
        )
        return provider.acknowledge()

    async def apply_payment(self, payment: VerifiedPayment) -> PaymentOutcome:
        """Apply a verified provider payment exactly once (callback or reconciliation)."""
        async with self._engine.connect() as conn:
            owner_id = await repo.order_owner(conn, payment.provider, payment.order_code)
        if owner_id is None:
            async with self._engine.begin() as conn:
                stored = await self._record_unmatched(conn, payment)
            return PaymentOutcome.UNMATCHED if stored else PaymentOutcome.DUPLICATE
        now = self._clock()
        async with user_scope(self._engine, owner_id) as conn:
            order = await repo.get_order_by_code_for_update(
                conn, payment.provider, payment.order_code
            )
            if order is None:  # the order disappeared between lookup and lock (deleted user)
                stored = await self._record_unmatched(conn, payment)
                return PaymentOutcome.UNMATCHED if stored else PaymentOutcome.DUPLICATE
            if await repo.transaction_recorded(conn, payment.provider, payment.provider_txn_id):
                return PaymentOutcome.DUPLICATE
            outcome = _classify(order, payment)
            inserted = await repo.insert_transaction(
                conn,
                provider=payment.provider,
                provider_txn_id=payment.provider_txn_id,
                owner_id=owner_id,
                order_id=order.id,
                order_code=order.code,
                amount_vnd=payment.amount_vnd,
                currency=payment.currency,
                provider_status=payment.status.value,
                outcome=outcome.value,
                occurred_at=payment.occurred_at,
                evidence=payment.evidence,
            )
            if not inserted:
                return PaymentOutcome.DUPLICATE
            if outcome in CREDITING:
                posted = await repo.ledger_post(
                    conn,
                    kind="topup",
                    balance_delta=order.credits,
                    held_delta=0,
                    event_key=f"order:{order.id}:paid",
                    order_id=order.id,
                    note=f"Nạp {order.credits} credit ({order.code})",
                )
                if posted.outcome != "posted":  # the order was open, so this cannot happen
                    raise InvalidStateError(f"top-up not posted: {posted.outcome}")
                await repo.set_order_status(
                    conn, order.id, "paid", paid_at=payment.occurred_at or now
                )
            return outcome

    async def reconcile_order(self, owner_id: UUID, order_id: UUID) -> str:
        """Ask the provider about an open order; credit it if paid, expire it if overdue."""
        provider = self._provider
        if provider is None:
            return "payments_disabled"
        async with user_scope(self._engine, owner_id) as conn:
            order = await repo.get_order(conn, order_id)
        if order is None or order.status not in OPEN_ORDER_STATUSES:
            return "closed"
        found = await provider.query(order.code)
        if found is not None and found.status is ProviderPaymentStatus.SUCCEEDED:
            return (await self.apply_payment(found)).value
        if self._clock() < order.expires_at:
            return "open"
        async with user_scope(self._engine, owner_id) as conn:
            locked = await repo.get_order(conn, order_id, for_update=True)
            if locked is None or locked.status not in OPEN_ORDER_STATUSES:
                return "closed"
            await repo.set_order_status(conn, order_id, "expired", paid_at=None)
        return "expired"

    async def refund_order(self, owner_id: UUID, order_id: UUID) -> OrderRow:
        """A compensating entry for a refunded payment; the ledger history stays."""
        async with user_scope(self._engine, owner_id) as conn:
            order = await repo.get_order(conn, order_id, for_update=True)
            if order is None:
                raise NotFoundError("order not visible")
            if order.status != "paid":
                raise InvalidStateError("only a paid order can be refunded")
            posted = await repo.ledger_post(
                conn,
                kind="adjustment",
                balance_delta=-order.credits,
                held_delta=0,
                event_key=f"order:{order.id}:refund",
                order_id=order.id,
                note=f"Hoàn tiền đơn {order.code}",
            )
            if posted.outcome == "insufficient":
                raise InsufficientCreditError("the credits were already used: review manually")
            if posted.outcome != "posted":
                raise InvalidStateError(f"refund not posted: {posted.outcome}")
            await repo.set_order_status(conn, order.id, "refunded", paid_at=order.paid_at)
            refunded = await repo.get_order(conn, order.id)
        if refunded is None:
            raise NotFoundError("order not visible")
        return refunded

    # ---- quotes and holds -------------------------------------------------------------------

    async def issue_quote(
        self,
        owner_id: UUID,
        project_id: UUID,
        priced: catalog.PricedQuote,
        *,
        plan_version: int,
    ) -> QuoteRow:
        async with user_scope(self._engine, owner_id) as conn:
            return await self.issue_quote_in(
                conn, owner_id, project_id, priced, plan_version=plan_version
            )

    async def issue_quote_in(
        self,
        conn: DbConnection,
        owner_id: UUID,
        project_id: UUID,
        priced: catalog.PricedQuote,
        *,
        plan_version: int,
    ) -> QuoteRow:
        lines = [
            {"key": line.key, "label": line.label, "detail": line.detail, "credits": line.credits}
            for line in priced.lines
        ]
        return await repo.insert_quote(
            conn,
            owner_id=owner_id,
            project_id=project_id,
            kind=priced.kind,
            plan_version=plan_version,
            pricing_version=priced.pricing_version,
            lines=lines,
            retry_reserve=priced.retry_reserve,
            total=priced.total,
            expires_at=self._clock() + self._policy.quote_ttl,
        )

    async def quote(self, owner_id: UUID, quote_id: UUID) -> QuoteRow:
        async with user_scope(self._engine, owner_id) as conn:
            found = await repo.get_quote(conn, quote_id)
        if found is None:
            raise NotFoundError("quote not visible")
        return found

    async def hold(self, owner_id: UUID, hold_id: UUID) -> HoldRow:
        async with user_scope(self._engine, owner_id) as conn:
            found = await repo.get_hold(conn, hold_id)
        if found is None:
            raise NotFoundError("hold not visible")
        return found

    async def approve_quote(
        self,
        owner_id: UUID,
        quote_id: UUID,
        *,
        expected_total: int,
        expected_pricing_version: str,
    ) -> HoldRow:
        async with user_scope(self._engine, owner_id) as conn:
            return await self.approve_quote_in(
                conn,
                owner_id,
                quote_id,
                expected_total=expected_total,
                expected_pricing_version=expected_pricing_version,
            )

    async def approve_quote_in(
        self,
        conn: DbConnection,
        owner_id: UUID,
        quote_id: UUID,
        *,
        expected_total: int,
        expected_pricing_version: str,
    ) -> HoldRow:
        """Hold the quote's total in the caller's transaction. Approving twice returns the same
        hold; a changed, expired or repriced quote is refused and nothing is held."""
        quote = await repo.get_quote_for_update(conn, quote_id)
        if quote is None:
            raise NotFoundError("quote not visible")
        if quote.status == "approved":
            existing = await repo.get_hold_by_quote(conn, quote_id)
            if existing is None:
                raise InvalidStateError("approved quote without a hold")
            return existing
        if quote.status != "issued":
            raise InvalidStateError(f"quote is {quote.status}")
        now = self._clock()
        if now >= quote.expires_at:
            raise QuoteExpiredError("quote expired")
        if (
            quote.total != expected_total
            or quote.pricing_version != expected_pricing_version
            or quote.pricing_version != catalog.PRICING_VERSION
        ):
            raise QuoteChangedError("total or pricing version differs from what was approved")
        hold_id = uuid4()
        hold = await repo.insert_hold(
            conn,
            hold_id=hold_id,
            owner_id=owner_id,
            project_id=quote.project_id,
            quote_id=quote.id,
            amount=quote.total,
        )
        posted = await repo.ledger_post(
            conn,
            kind="hold",
            balance_delta=0,
            held_delta=quote.total,
            event_key=f"hold:{hold_id}",
            hold_id=hold_id,
            project_id=quote.project_id,
            note="Giữ credit cho báo giá đã duyệt",
            hold_cap=self._policy.user_daily_cap,
            cap_since=self._policy.day_start(now),
        )
        if posted.outcome == "insufficient":
            raise InsufficientCreditError("not enough available credit for this quote")
        if posted.outcome == "daily_cap":
            raise CreditLimitReachedError(
                "daily credit cap reached",
                retry_after_seconds=self._policy.seconds_until_next_day(now),
            )
        if posted.outcome != "posted":
            raise InvalidStateError(f"hold not posted: {posted.outcome}")
        await repo.set_quote_status(conn, quote.id, "approved", approved_at=now)
        return hold

    async def close_hold(self, owner_id: UUID, hold_id: UUID) -> HoldRow:
        """Release what was not charged. Refused while any call is reserved or uncertain."""
        async with user_scope(self._engine, owner_id) as conn:
            hold = await repo.get_hold(conn, hold_id, for_update=True)
            if hold is None:
                raise NotFoundError("hold not visible")
            if hold.status == "closed":
                return hold
            if await repo.count_open_reservations(conn, hold_id) > 0:
                raise InvalidStateError("reserved or uncertain costs must be reconciled first")
            remainder = hold.amount - hold.charged
            if remainder > 0:
                posted = await repo.ledger_post(
                    conn,
                    kind="release",
                    balance_delta=0,
                    held_delta=-remainder,
                    event_key=f"hold:{hold_id}:release",
                    hold_id=hold_id,
                    project_id=hold.project_id,
                    note="Trả lại credit chưa dùng",
                )
                if posted.outcome != "posted":
                    raise InvalidStateError(f"release not posted: {posted.outcome}")
            return await repo.close_hold(conn, hold_id, released=remainder)

    # ---- per-call reservations (BudgetGateway) ------------------------------------------------

    async def reserve(
        self,
        owner_id: UUID,
        *,
        hold_id: UUID,
        operation_id: UUID,
        call_key: str,
        provider: str,
        kind: str,
        max_credits: int,
        max_cost_micros: int,
    ) -> ReservationRow:
        """Reserve one call's maximum before it runs. The same (operation, call) returns the
        existing reservation, so a retried job never reserves twice."""
        if max_credits < 0 or max_cost_micros < 0:
            raise ValueError("maximums must be non-negative")
        now = self._clock()
        day = self._policy.billing_day(now)
        async with user_scope(self._engine, owner_id) as conn:
            hold = await repo.get_hold(conn, hold_id, for_update=True)
            if hold is None:
                raise NotFoundError("hold not visible")
            existing = await repo.get_reservation_by_call(conn, operation_id, call_key)
            if existing is not None:
                return existing
            if hold.status != "active":
                raise InvalidStateError("hold is closed")
            if hold.charged + hold.reserved + max_credits > hold.amount:
                raise InsufficientCreditError("the approved hold cannot cover this call")
            if not await repo.reserve_company_cost(
                conn,
                day=day,
                micros=max_cost_micros,
                cap_micros=self._policy.company_daily_cap_micros,
            ):
                raise BudgetExhaustedError(
                    "company daily provider budget reached",
                    retry_after_seconds=self._policy.seconds_until_next_day(now),
                )
            reservation = await repo.insert_reservation(
                conn,
                owner_id=owner_id,
                hold_id=hold_id,
                operation_id=operation_id,
                call_key=call_key,
                provider=provider,
                kind=kind,
                max_credits=max_credits,
                max_cost_micros=max_cost_micros,
                cost_day=day,
            )
            if reservation is None:  # reserved under another hold: undo this cost reservation
                await repo.finish_company_cost(
                    conn, day=day, reserved_micros=max_cost_micros, spent_micros=0
                )
                again = await repo.get_reservation_by_call(conn, operation_id, call_key)
                if again is None:
                    raise ConflictError("reservation changed concurrently")
                return again
            await repo.update_hold_amounts(
                conn, hold_id, reserved_delta=max_credits, charged_delta=0
            )
            return reservation

    async def settle(
        self,
        owner_id: UUID,
        reservation_id: UUID,
        *,
        credits: int,
        cost_micros: int,
        units: int,
        provider_ref: str | None,
    ) -> ReservationRow:
        """Charge a delivered result once. Settling again returns the settled reservation."""
        async with user_scope(self._engine, owner_id) as conn:
            reservation = await repo.get_reservation_for_update(conn, reservation_id)
            if reservation is None:
                raise NotFoundError("reservation not visible")
            if reservation.status == "settled":
                return reservation
            if reservation.status == "released":
                raise InvalidStateError("reservation was released")
            if not 0 <= credits <= reservation.max_credits:
                raise ValueError("charged credits must be within the reserved maximum")
            if cost_micros < 0 or units < 0:
                raise ValueError("cost and units must be non-negative")
            hold = await repo.get_hold(conn, reservation.hold_id, for_update=True)
            if hold is None:
                raise NotFoundError("hold not visible")
            if credits > 0:
                posted = await repo.ledger_post(
                    conn,
                    kind="charge",
                    balance_delta=-credits,
                    held_delta=-credits,
                    event_key=f"reservation:{reservation.id}:charge",
                    hold_id=hold.id,
                    reservation_id=reservation.id,
                    project_id=hold.project_id,
                    note=f"Trừ credit: {reservation.kind}",
                )
                if posted.outcome != "posted":
                    raise InvalidStateError(f"charge not posted: {posted.outcome}")
            await repo.update_hold_amounts(
                conn, hold.id, reserved_delta=-reservation.max_credits, charged_delta=credits
            )
            await repo.set_reservation_outcome(
                conn,
                reservation.id,
                status="settled",
                charged_credits=credits,
                cost_micros=cost_micros,
                provider_ref=provider_ref,
            )
            await repo.finish_company_cost(
                conn,
                day=reservation.cost_day,
                reserved_micros=reservation.max_cost_micros,
                spent_micros=cost_micros,
            )
            await repo.insert_usage(
                conn,
                owner_id=owner_id,
                project_id=hold.project_id,
                operation_id=reservation.operation_id,
                reservation_id=reservation.id,
                provider=reservation.provider,
                kind=reservation.kind,
                units=units,
                customer_credits=credits,
                cost_micros=cost_micros,
                provider_ref=provider_ref,
            )
            settled = await repo.get_reservation_for_update(conn, reservation.id)
        if settled is None:
            raise NotFoundError("reservation not visible")
        return settled

    async def release(self, owner_id: UUID, reservation_id: UUID) -> None:
        """The call definitely did not happen (or failed with no charge): free its capacity."""
        async with user_scope(self._engine, owner_id) as conn:
            reservation = await repo.get_reservation_for_update(conn, reservation_id)
            if reservation is None:
                raise NotFoundError("reservation not visible")
            if reservation.status == "released":
                return
            if reservation.status == "settled":
                raise InvalidStateError("reservation was settled")
            hold = await repo.get_hold(conn, reservation.hold_id, for_update=True)
            if hold is None:
                raise NotFoundError("hold not visible")
            await repo.update_hold_amounts(
                conn, hold.id, reserved_delta=-reservation.max_credits, charged_delta=0
            )
            await repo.set_reservation_outcome(
                conn,
                reservation.id,
                status="released",
                charged_credits=None,
                cost_micros=None,
                provider_ref=None,
            )
            await repo.finish_company_cost(
                conn,
                day=reservation.cost_day,
                reserved_micros=reservation.max_cost_micros,
                spent_micros=0,
            )

    async def mark_uncertain(
        self, owner_id: UUID, reservation_id: UUID, *, provider_ref: str | None
    ) -> None:
        """The provider may or may not have charged us: keep everything reserved."""
        async with user_scope(self._engine, owner_id) as conn:
            reservation = await repo.get_reservation_for_update(conn, reservation_id)
            if reservation is None:
                raise NotFoundError("reservation not visible")
            if reservation.status == "uncertain":
                return
            if reservation.status != "reserved":
                raise InvalidStateError(f"reservation is {reservation.status}")
            await repo.set_reservation_outcome(
                conn,
                reservation.id,
                status="uncertain",
                charged_credits=None,
                cost_micros=None,
                provider_ref=provider_ref,
            )

    # ---- helpers ------------------------------------------------------------------------------

    def _require_provider(self) -> PaymentProvider:
        if self._provider is None:
            raise PaymentsUnavailableError("payments are disabled")
        return self._provider

    async def _record_unmatched(self, conn: DbConnection, payment: VerifiedPayment) -> bool:
        stored = await repo.record_unmatched_payment(
            conn,
            provider=payment.provider,
            provider_txn_id=payment.provider_txn_id,
            order_code=payment.order_code,
            amount_vnd=payment.amount_vnd,
            currency=payment.currency,
            provider_status=payment.status.value,
            occurred_at=payment.occurred_at,
            evidence=payment.evidence,
        )
        if stored:
            logger.warning(
                "payment matches no order: kept for manual reconciliation",
                extra={"fields": {"provider": payment.provider}},
            )
        return stored


def _classify(order: OrderRow, payment: VerifiedPayment) -> PaymentOutcome:
    if payment.status is not ProviderPaymentStatus.SUCCEEDED:
        return PaymentOutcome.NOT_SUCCEEDED
    if payment.currency != order.currency:
        return PaymentOutcome.CURRENCY_MISMATCH
    if payment.amount_vnd != order.amount_vnd:
        return PaymentOutcome.AMOUNT_MISMATCH
    if order.status in OPEN_ORDER_STATUSES:
        return PaymentOutcome.CREDITED
    if order.status == "expired":
        return PaymentOutcome.LATE_CREDITED
    return PaymentOutcome.ORDER_NOT_PAYABLE
