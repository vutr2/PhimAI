"""Gift credits against real PostgreSQL (migration 0010, ADR 0015).

Owner decisions (2026-12-25): a gift is granted once per account, within its campaign's budget.
Gift credits expire after 90 days, are spent before purchased credits, and purchased credits
never expire. The balance always equals the ledger sum.

Tests use their own campaigns, so they never spend the seeded ``welcome`` budget.
"""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import AsyncIterator
from datetime import timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from phimai.billing import catalog
from phimai.billing.payments import MockPaymentProvider
from phimai.billing.service import WELCOME_CAMPAIGN, BillingPolicy, BillingService
from phimai.core.config import Settings
from phimai.core.errors import NotFoundError, PromoUnavailableError
from phimai.persistence import billing as repo
from phimai.persistence.database import create_system_db_engine
from phimai.persistence.rls import user_scope
from phimai.persistence.users import PostgresUserDirectory
from phimai.projects.service import ProjectService

pytestmark = pytest.mark.integration

SECRET = "p" * 48


@pytest.fixture
def billing(runtime: AsyncEngine) -> BillingService:
    policy = BillingPolicy(
        order_ttl=timedelta(minutes=15),
        quote_ttl=timedelta(minutes=15),
        user_daily_cap=7000,
        company_daily_cap_micros=0,
        timezone=ZoneInfo("Asia/Ho_Chi_Minh"),
    )
    return BillingService(runtime, policy, MockPaymentProvider(SECRET))


class Campaigns:
    def __init__(self, owner: AsyncEngine) -> None:
        self._owner = owner
        self.created: list[str] = []

    async def create(self, *, credits: int = 800, budget: int = 8_000, active: bool = True) -> str:
        campaign = f"t-{secrets.token_hex(6)}"
        async with self._owner.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO promo_campaigns "
                    "(id, credits_per_grant, valid_days, budget_credits, active) "
                    "VALUES (:id, :credits, 90, :budget, :active)"
                ),
                {"id": campaign, "credits": credits, "budget": budget, "active": active},
            )
        self.created.append(campaign)
        return campaign


@pytest.fixture
async def campaigns(owner: AsyncEngine, two_users: tuple[UUID, UUID]) -> AsyncIterator[Campaigns]:
    made = Campaigns(owner)
    yield made
    async with owner.begin() as conn:  # before the users' cleanup (fixture order)
        for campaign in made.created:
            await conn.execute(
                text("DELETE FROM promo_grants WHERE campaign_id = :c"), {"c": campaign}
            )
            await conn.execute(text("DELETE FROM promo_campaigns WHERE id = :c"), {"c": campaign})


async def ledger_matches_balance(owner: AsyncEngine, user: UUID) -> bool:
    async with owner.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT a.balance, (SELECT coalesce(sum(balance_delta), 0) FROM credit_ledger "
                    "WHERE owner_id = a.owner_id) AS total FROM credit_accounts a "
                    "WHERE a.owner_id = :u"
                ),
                {"u": user},
            )
        ).one()
    return bool(row.balance == row.total)


async def expire_now(owner: AsyncEngine, user: UUID) -> None:
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "UPDATE promo_grants SET expires_at = now() - interval '1 second' "
                "WHERE owner_id = :u"
            ),
            {"u": user},
        )


async def charge(billing: BillingService, runtime: AsyncEngine, user: UUID, credits: int) -> UUID:
    """Hold ``credits`` with an approved quote and charge them all (a delivered result)."""
    project = (await ProjectService(runtime, None).create_project(user, "Quà tặng")).id
    priced = catalog.PricedQuote(
        "preproduction",
        catalog.PRICING_VERSION,
        (catalog.QuoteLine("preproduction", "Tiền kỳ", "", credits),),
        0,
        credits,
    )
    quote = await billing.issue_quote(user, project, priced, plan_version=0)
    hold = await billing.approve_quote(
        user, quote.id, expected_total=quote.total, expected_pricing_version=quote.pricing_version
    )
    reservation = await billing.reserve(
        user,
        hold_id=hold.id,
        operation_id=uuid4(),
        call_key="gift-test",
        provider="phimai",
        kind="service",
        max_credits=credits,
        max_cost_micros=0,
    )
    await billing.settle(
        user, reservation.id, credits=credits, cost_micros=0, units=1, provider_ref=None
    )
    return hold.id


async def remaining(owner: AsyncEngine, user: UUID) -> int:
    async with owner.connect() as conn:
        value = await conn.scalar(
            text("SELECT coalesce(sum(remaining), 0) FROM promo_grants WHERE owner_id = :u"),
            {"u": user},
        )
    return int(value)


# ---- granting ---------------------------------------------------------------------------------


async def test_a_gift_is_granted_once_and_shown_in_the_balance(
    billing: BillingService, campaigns: Campaigns, two_users: tuple[UUID, UUID], owner: AsyncEngine
) -> None:
    alice, bob = two_users
    campaign = await campaigns.create()
    first = await billing.claim_promo(alice, campaign)
    assert (first.outcome, first.credits) == ("granted", 800)
    again = await billing.claim_promo(alice, campaign)
    assert (again.outcome, again.grant_id) == ("duplicate", first.grant_id)
    balance = await billing.balance(alice)
    assert (balance.balance, balance.held, balance.promo) == (800, 0, 800)
    assert balance.promo_expires_at == first.expires_at
    assert [row.kind for row in await billing.ledger(alice)] == ["promo"]
    assert (await billing.balance(bob)).balance == 0  # granted to Alice only
    assert await ledger_matches_balance(owner, alice)


async def test_concurrent_claims_grant_once(
    billing: BillingService, campaigns: Campaigns, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    campaign = await campaigns.create()
    results = await asyncio.gather(*(billing.claim_promo(alice, campaign) for _ in range(8)))
    assert sorted(r.outcome for r in results) == ["duplicate"] * 7 + ["granted"]
    assert len({r.grant_id for r in results}) == 1
    assert (await billing.balance(alice)).balance == 800


async def test_the_campaign_budget_cannot_be_overspent(
    billing: BillingService,
    campaigns: Campaigns,
    runtime: AsyncEngine,
    run_id: str,
    owner: AsyncEngine,
) -> None:
    campaign = await campaigns.create(budget=1_600)  # room for two gifts
    directory = PostgresUserDirectory(runtime)
    users = [await directory.resolve("test", f"{run_id}-u{n}") for n in range(5)]
    assert all(user is not None for user in users)

    async def claim(user: UUID) -> str:
        try:
            return (await billing.claim_promo(user, campaign)).outcome
        except PromoUnavailableError:
            return "budget_exhausted"

    outcomes = await asyncio.gather(*(claim(user) for user in users if user is not None))
    assert sorted(outcomes) == ["budget_exhausted"] * 3 + ["granted"] * 2
    async with owner.connect() as conn:
        granted = await conn.scalar(
            text("SELECT granted_credits FROM promo_campaigns WHERE id = :c"), {"c": campaign}
        )
    assert granted == 1_600


async def test_closed_and_unknown_campaigns_grant_nothing(
    billing: BillingService, campaigns: Campaigns, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    closed = await campaigns.create(active=False)
    with pytest.raises(PromoUnavailableError):
        await billing.claim_promo(alice, closed)
    with pytest.raises(NotFoundError):
        await billing.claim_promo(alice, "no-such-campaign")
    assert (await billing.balance(alice)).balance == 0


async def test_the_welcome_campaign_is_seeded_with_the_owner_decided_values(
    owner: AsyncEngine,
) -> None:
    async with owner.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT credits_per_grant, valid_days, budget_credits FROM promo_campaigns "
                    "WHERE id = :c"
                ),
                {"c": WELCOME_CAMPAIGN},
            )
        ).one()
    assert (row.credits_per_grant, row.valid_days, row.budget_credits) == (800, 90, 590_000)


async def test_the_application_role_cannot_change_gifts_or_budgets(
    billing: BillingService,
    campaigns: Campaigns,
    two_users: tuple[UUID, UUID],
    runtime: AsyncEngine,
) -> None:
    alice, _ = two_users
    campaign = await campaigns.create()
    await billing.claim_promo(alice, campaign)
    for statement in (
        "SELECT * FROM promo_campaigns",
        "UPDATE promo_campaigns SET budget_credits = 10000000",
        "UPDATE promo_grants SET remaining = credits, expires_at = now() + interval '9 years'",
        "INSERT INTO promo_grants (owner_id, campaign_id, credits, remaining, expires_at) "
        "VALUES (phimai_current_user_id(), 'welcome', 9000, 9000, now())",
        "DELETE FROM promo_grants",
    ):
        with pytest.raises(DBAPIError):
            async with user_scope(runtime, alice) as conn:
                await conn.execute(text(statement))


# ---- spending and expiry ----------------------------------------------------------------------


async def test_charges_spend_gift_credits_first(
    billing: BillingService,
    campaigns: Campaigns,
    two_users: tuple[UUID, UUID],
    runtime: AsyncEngine,
    owner: AsyncEngine,
) -> None:
    alice, _ = two_users
    await billing.claim_promo(alice, await campaigns.create(credits=300))
    await billing.claim_promo(alice, await campaigns.create(credits=500))
    await charge(billing, runtime, alice, 600)  # 300 + 300 of the 500, soonest expiry first
    assert await remaining(owner, alice) == 200
    balance = await billing.balance(alice)
    assert (balance.balance, balance.promo) == (200, 200)
    assert await ledger_matches_balance(owner, alice)


async def test_expired_gift_credits_are_removed_but_held_ones_wait(
    billing: BillingService,
    campaigns: Campaigns,
    two_users: tuple[UUID, UUID],
    runtime: AsyncEngine,
    owner: AsyncEngine,
) -> None:
    alice, _ = two_users
    await billing.claim_promo(alice, await campaigns.create(credits=800))
    project = (await ProjectService(runtime, None).create_project(alice, "Giữ chỗ")).id
    priced = catalog.PricedQuote(
        "preproduction", catalog.PRICING_VERSION,
        (catalog.QuoteLine("preproduction", "Tiền kỳ", "", 300),), 0, 300,
    )  # fmt: skip
    quote = await billing.issue_quote(alice, project, priced, plan_version=0)
    hold = await billing.approve_quote(
        alice, quote.id, expected_total=300, expected_pricing_version=quote.pricing_version
    )
    await expire_now(owner, alice)
    assert (await billing.balance(alice)).promo == 0  # expired gifts are no longer shown
    assert await billing.expire_promos(alice) == 500  # the 300 held for the quote stay
    assert ((await billing.balance(alice)).balance, await remaining(owner, alice)) == (300, 300)
    assert await billing.expire_promos(alice) == 0  # nothing free to remove: a no-op
    await billing.close_hold(alice, hold.id)  # the hold ends unused
    assert await billing.expire_promos(alice) == 300
    balance = await billing.balance(alice)
    assert (balance.balance, balance.held, await remaining(owner, alice)) == (0, 0, 0)
    kinds = [row.kind for row in await billing.ledger(alice)]
    assert kinds.count("promo_expire") == 2
    assert await ledger_matches_balance(owner, alice)


async def test_purchased_credits_never_expire(
    billing: BillingService,
    campaigns: Campaigns,
    two_users: tuple[UUID, UUID],
    owner: AsyncEngine,
) -> None:
    alice, _ = two_users
    order = await billing.create_order(alice, "goi-50k", "key-gift-0001")
    provider = billing.provider
    assert isinstance(provider, MockPaymentProvider)
    headers, body = provider.simulate(
        code=order.code, amount_vnd=order.amount_vnd, now=order.created_at
    )
    await billing.handle_callback("mock", headers, body)
    await billing.claim_promo(alice, await campaigns.create(credits=800))
    await expire_now(owner, alice)
    assert await billing.expire_promos(alice) == 800
    balance = await billing.balance(alice)
    assert (balance.balance, balance.promo) == (500, 0)  # the purchased 500 remain
    assert await ledger_matches_balance(owner, alice)


async def test_the_relay_queues_one_expiry_per_user(
    billing: BillingService,
    campaigns: Campaigns,
    two_users: tuple[UUID, UUID],
    owner: AsyncEngine,
    runtime: AsyncEngine,
    settings: Settings,
) -> None:
    alice, bob = two_users
    await billing.claim_promo(alice, await campaigns.create(credits=300))
    await billing.claim_promo(alice, await campaigns.create(credits=500))
    await billing.claim_promo(bob, await campaigns.create(credits=300))  # not expired
    await expire_now(owner, alice)
    assert settings.relay_database_url is not None
    relay = create_system_db_engine(settings.relay_database_url)
    try:
        for _ in range(2):  # the second pass finds Alice already checked
            async with relay.begin() as conn:
                await repo.schedule_promo_expiry(conn, after_seconds=3600, limit=500)
    finally:
        await relay.dispose()
    async with owner.connect() as conn:
        queued = await conn.execute(
            text(
                "SELECT o.owner_id FROM operations o JOIN outbox_events e ON e.operation_id = o.id "
                "WHERE o.task_type = 'phimai.billing.expire_promos' AND o.owner_id IN (:a, :b)"
            ),
            {"a": alice, "b": bob},
        )
        owners = [row.owner_id for row in queued]
    assert owners == [alice]
    with pytest.raises(DBAPIError):  # the application role cannot schedule for other users
        async with user_scope(runtime, alice) as conn:
            await repo.schedule_promo_expiry(conn, after_seconds=0, limit=1)
