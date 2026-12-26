"""Credit balance, history and the welcome gift (ADR 0013, ADR 0015).

Credits change only through payments, approved holds, settled usage and server-defined gifts,
never through an API call that names an amount. Claiming the welcome gift grants the
campaign's credits once per account (amount, validity and budget live in the database).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query

from phimai.core.contracts import StrictModel
from phimai_api.auth import CurrentPrincipal
from phimai_api.routes.payments import Billing

router = APIRouter(tags=["credits"])

LedgerKind = Literal[
    "topup", "hold", "release", "charge", "refund", "adjustment", "promo", "promo_expire"
]


class BalanceOut(StrictModel):
    balance: int
    held: int
    available: int
    promo: int  # gift credits inside balance, spent first
    promo_expires_at: datetime | None


class GiftOut(StrictModel):
    credits: int
    expires_at: datetime
    already_claimed: bool


class LedgerEntryOut(StrictModel):
    id: int
    kind: LedgerKind
    balance_delta: int
    held_delta: int
    available_delta: int
    balance_after: int
    held_after: int
    available_after: int
    order_id: UUID | None
    project_id: UUID | None
    note: str
    created_at: datetime


class LedgerList(StrictModel):
    items: list[LedgerEntryOut]


@router.get("/credits/balance", response_model=BalanceOut)
async def get_balance(principal: CurrentPrincipal, billing: Billing) -> BalanceOut:
    balance = await billing.balance(principal.user_id)
    return BalanceOut(
        balance=balance.balance,
        held=balance.held,
        available=balance.available,
        promo=balance.promo,
        promo_expires_at=balance.promo_expires_at,
    )


@router.post("/credits/welcome", response_model=GiftOut)
async def claim_welcome(principal: CurrentPrincipal, billing: Billing) -> GiftOut:
    """Claim the welcome gift. Idempotent: claiming again returns the same gift."""
    result = await billing.claim_promo(principal.user_id)
    if result.expires_at is None:  # granted and duplicate always carry the grant
        raise RuntimeError("gift without expiry")
    return GiftOut(
        credits=result.credits,
        expires_at=result.expires_at,
        already_claimed=result.outcome == "duplicate",
    )


@router.get("/credits/ledger", response_model=LedgerList)
async def get_ledger(
    principal: CurrentPrincipal,
    billing: Billing,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> LedgerList:
    rows = await billing.ledger(principal.user_id, limit)
    return LedgerList(
        items=[
            LedgerEntryOut(
                id=row.id,
                kind=row.kind,  # constrained by the credit_ledger CHECK
                balance_delta=row.balance_delta,
                held_delta=row.held_delta,
                available_delta=row.balance_delta - row.held_delta,
                balance_after=row.balance_after,
                held_after=row.held_after,
                available_after=row.balance_after - row.held_after,
                order_id=row.order_id,
                project_id=row.project_id,
                note=row.note,
                created_at=row.created_at,
            )
            for row in rows
        ]
    )
