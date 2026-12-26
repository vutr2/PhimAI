"""Credit top-ups (P06, ADR 0013): packages, orders and provider callbacks.

Prices come only from the server catalog: the client names a package, never an amount. Creating
an order requires an ``Idempotency-Key``. Repeating it with the same package returns the same
order; reusing it for another package is a 409. Orders are looked up through RLS, so another
user's order behaves exactly like a missing one (404).

The callback route has no session. Its provider adapter verifies the signature before anything
is read or stored. Credits are posted only there, or by reconciliation; the page the user
returns to after paying never grants anything.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Path, Request, status
from fastapi.responses import JSONResponse
from pydantic import Field

from phimai.billing import catalog
from phimai.billing.payments import MAX_CALLBACK_BYTES, MockPaymentProvider
from phimai.billing.service import OPEN_ORDER_STATUSES, BillingService
from phimai.core.contracts import StrictModel
from phimai.core.errors import DependencyUnavailableError, InvalidSignatureError, NotFoundError
from phimai.persistence.billing import OrderRow
from phimai_api.auth import CurrentPrincipal
from phimai_api.dependencies import AppContainer, get_container

router = APIRouter(tags=["payments"])
# Local and test only, never in production: pays one of your own mock orders (see main.py).
mock_router = APIRouter(tags=["payments-mock"])


def get_billing_service(
    container: Annotated[AppContainer, Depends(get_container)],
) -> BillingService:
    if container.billing is None:
        raise DependencyUnavailableError("billing service not wired")
    return container.billing


Billing = Annotated[BillingService, Depends(get_billing_service)]
IdempotencyKey = Annotated[
    str,
    Header(alias="Idempotency-Key", min_length=8, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$"),
]


class PackageOut(StrictModel):
    id: str
    credits: int  # bonus included
    bonus_credits: int
    price_vnd: int
    highlight: bool


class PackageList(StrictModel):
    pricing_version: str
    vnd_per_credit: int
    items: list[PackageOut]


class OrderCreate(StrictModel):
    package_id: str = Field(pattern=r"^[a-z0-9-]{1,32}$")


class CheckoutOut(StrictModel):
    method: str
    bank_name: str
    account_number: str
    account_name: str
    amount_vnd: int
    transfer_note: str


class OrderOut(StrictModel):
    id: UUID
    code: str
    package_id: str
    credits: int
    amount_vnd: int
    currency: str
    status: str
    created_at: datetime
    expires_at: datetime
    paid_at: datetime | None
    transfer_note: str
    checkout: CheckoutOut | None = Field(description="How to pay; only while the order is open.")


class OrderList(StrictModel):
    items: list[OrderOut]


def _order_out(billing: BillingService, order: OrderRow) -> OrderOut:
    checkout = None
    if order.status in OPEN_ORDER_STATUSES and billing.provider is not None:
        c = billing.checkout(order)
        checkout = CheckoutOut(
            method=c.method,
            bank_name=c.bank_name,
            account_number=c.account_number,
            account_name=c.account_name,
            amount_vnd=c.amount_vnd,
            transfer_note=c.transfer_note,
        )
    return OrderOut(
        id=order.id,
        code=order.code,
        package_id=order.package_id,
        credits=order.credits,
        amount_vnd=order.amount_vnd,
        currency=order.currency,
        status=order.status,
        created_at=order.created_at,
        expires_at=order.expires_at,
        paid_at=order.paid_at,
        transfer_note=order.code,
        checkout=checkout,
    )


@router.get("/payments/packages", response_model=PackageList)
async def list_packages(principal: CurrentPrincipal) -> PackageList:
    return PackageList(
        pricing_version=catalog.PRICING_VERSION,
        vnd_per_credit=catalog.VND_PER_CREDIT,
        items=[
            PackageOut(
                id=p.id,
                credits=p.credits,
                bonus_credits=p.bonus_credits,
                price_vnd=p.price_vnd,
                highlight=p.highlight,
            )
            for p in catalog.PACKAGES
        ],
    )


@router.post("/payments/orders", response_model=OrderOut, status_code=status.HTTP_201_CREATED)
async def create_order(
    body: OrderCreate,
    principal: CurrentPrincipal,
    billing: Billing,
    idempotency_key: IdempotencyKey,
) -> OrderOut:
    order = await billing.create_order(principal.user_id, body.package_id, idempotency_key)
    return _order_out(billing, order)


@router.get("/payments/orders", response_model=OrderList)
async def list_orders(principal: CurrentPrincipal, billing: Billing) -> OrderList:
    orders = await billing.list_orders(principal.user_id)
    return OrderList(items=[_order_out(billing, order) for order in orders])


@router.get("/payments/orders/{order_id}", response_model=OrderOut)
async def get_order(order_id: UUID, principal: CurrentPrincipal, billing: Billing) -> OrderOut:
    return _order_out(billing, await billing.get_order(principal.user_id, order_id))


@router.post("/payments/ipn/{provider}", include_in_schema=False)
async def provider_callback(
    request: Request,
    billing: Billing,
    provider: Annotated[str, Path(pattern=r"^[a-z0-9_-]{1,40}$")],
) -> JSONResponse:
    body = await _read_bounded(request, MAX_CALLBACK_BYTES)
    code, payload = await billing.handle_callback(provider, dict(request.headers), body)
    return JSONResponse(status_code=code, content=payload)


async def _read_bounded(request: Request, limit: int) -> bytes:
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise InvalidSignatureError("callback body too large")
        chunks.append(chunk)
    return b"".join(chunks)


@mock_router.post(
    "/payments/mock/orders/{order_id}/pay", response_model=OrderOut, include_in_schema=False
)
async def mock_pay(order_id: UUID, principal: CurrentPrincipal, billing: Billing) -> OrderOut:
    """Simulate the bank paying one of your own open mock orders: a signed callback, verified
    and applied by exactly the production path."""
    provider = billing.provider
    if not isinstance(provider, MockPaymentProvider):
        raise NotFoundError("mock payments are off")
    order = await billing.get_order(principal.user_id, order_id)
    headers, body = provider.simulate(
        code=order.code, amount_vnd=order.amount_vnd, now=datetime.now(UTC)
    )
    await billing.handle_callback(provider.name, headers, body)
    return _order_out(billing, await billing.get_order(principal.user_id, order_id))
