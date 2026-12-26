"""Billing units without a database (P06, ADR 0013)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from pydantic import SecretStr, ValidationError

from phimai.billing import catalog
from phimai.billing.factory import build_payment_provider
from phimai.billing.payments import MAX_CALLBACK_BYTES, MockPaymentProvider, ProviderPaymentStatus
from phimai.billing.service import (
    ORDER_CODE_ALPHABET,
    BillingPolicy,
    PaymentOutcome,
    _classify,
    _order_code,
)
from phimai.core.config import Environment, PaymentMode, Settings
from phimai.core.errors import InvalidSignatureError, NotFoundError, ProviderNotEnabledError
from phimai.persistence.billing import OrderRow
from phimai.security.budget import BudgetGateway
from phimai.security.gateway import CallKind, ProviderCall

SECRET = "s" * 48
NOW = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
BASE: dict[str, Any] = {
    "env": Environment.TEST,
    "database_url": SecretStr("postgresql+psycopg://t:t@127.0.0.1:5432/t"),
    "redis_cache_url": SecretStr("redis://127.0.0.1:6379/0"),
    "redis_broker_url": SecretStr("redis://:brokerpw@127.0.0.1:6380/0"),
}


# ---- catalog (owner decisions 2026-12-20 and 2026-12-25, ADR 0015) ---------------------------


def test_packages_are_the_owner_decided_ones_at_100_vnd_per_credit() -> None:
    assert [(p.id, p.price_vnd, p.credits, p.bonus_credits) for p in catalog.PACKAGES] == [
        ("goi-50k", 50_000, 500, 0),
        ("goi-100k", 100_000, 1_100, 100),
        ("goi-200k", 200_000, 2_400, 400),
        ("goi-500k", 500_000, 6_500, 1_500),
    ]
    for p in catalog.PACKAGES:  # the paid part is exactly 100 VND a credit
        assert p.price_vnd == (p.credits - p.bonus_credits) * catalog.VND_PER_CREDIT
    assert [p.id for p in catalog.PACKAGES if p.highlight] == ["goi-200k"]
    assert catalog.package("goi-500k").credits == 6_500
    with pytest.raises(NotFoundError):
        catalog.package("goi-1-dong")


def test_production_is_priced_per_second_of_film() -> None:
    pre = catalog.price_preproduction()
    assert (pre.kind, pre.total, pre.retry_reserve) == ("preproduction", 40, 0)
    voiced = catalog.price_production(seconds=60, scenes=6, voice=True)
    assert sum(line.credits for line in voiced.lines) == 60 * 50  # at most 50 credits a second
    assert voiced.retry_reserve == 300  # held for bounded retries, released when unused
    assert voiced.total == 3_300
    assert voiced.pricing_version == catalog.PRICING_VERSION
    silent = catalog.price_production(seconds=30, scenes=3, voice=False)
    assert "voice" not in {line.key for line in silent.lines}
    assert sum(line.credits for line in silent.lines) == 30 * 47
    with pytest.raises(ValueError, match="seconds"):
        catalog.price_production(seconds=0, scenes=1, voice=True)
    with pytest.raises(ValueError, match="seconds"):
        catalog.price_production(seconds=30, scenes=0, voice=True)
    with pytest.raises(NotFoundError):
        catalog.price_production(seconds=30, scenes=3, voice=True, version="1999.01")


def test_a_60_second_film_fits_the_largest_package_and_the_daily_cap() -> None:
    hold = catalog.price_production(seconds=60, scenes=6, voice=True).total
    assert hold + catalog.price_preproduction().total <= catalog.package("goi-500k").credits
    assert hold <= Settings(**BASE).user_daily_credit_cap


@pytest.mark.parametrize(("subtotal", "reserve"), [(0, 0), (99, 0), (100, 10), (759, 70)])
def test_retry_reserve_rounds_down_to_tens(subtotal: int, reserve: int) -> None:
    assert catalog.retry_reserve_for(subtotal) == reserve


def test_order_codes_are_typable_and_unambiguous() -> None:
    codes = {_order_code() for _ in range(200)}
    assert len(codes) == 200
    for code in codes:
        assert code.startswith("PHIM")
        assert len(code) == 12
        assert set(code[4:]) <= set(ORDER_CODE_ALPHABET)
    assert not set("01OI") & set(ORDER_CODE_ALPHABET)


# ---- mock provider signatures ----------------------------------------------------------------


def test_a_signed_callback_verifies() -> None:
    provider = MockPaymentProvider(SECRET)
    headers, body = provider.simulate(code="PHIMABCDEFGH", amount_vnd=50_000, now=NOW)
    payment = provider.verify_callback(headers, body, now=NOW + timedelta(seconds=30))
    assert (payment.order_code, payment.amount_vnd, payment.status) == (
        "PHIMABCDEFGH",
        50_000,
        ProviderPaymentStatus.SUCCEEDED,
    )
    assert "signature" not in json.dumps(payment.evidence)


@pytest.mark.parametrize("case", ["tampered", "wrong_secret", "replayed", "no_headers", "big"])
def test_bad_callbacks_are_refused_before_anything_is_read(case: str) -> None:
    provider = MockPaymentProvider(SECRET)
    headers, body = provider.simulate(code="PHIMABCDEFGH", amount_vnd=50_000, now=NOW)
    now = NOW
    if case == "tampered":
        body = body.replace(b"50000", b"5000000")
    elif case == "wrong_secret":
        headers, body = MockPaymentProvider("x" * 48).simulate(
            code="PHIMABCDEFGH", amount_vnd=50_000, now=NOW
        )
    elif case == "replayed":
        now = NOW + timedelta(minutes=6)
    elif case == "no_headers":
        headers = {}
    else:
        body = b" " * (MAX_CALLBACK_BYTES + 1)
    with pytest.raises(InvalidSignatureError):
        provider.verify_callback(headers, body, now=now)


def test_a_signed_but_malformed_body_is_refused() -> None:
    provider = MockPaymentProvider(SECRET)
    body = b'{"order_code": "PHIMABCDEFGH"}'
    timestamp = int(NOW.timestamp())
    headers = {
        provider.signature_header: provider.sign(body, timestamp),
        provider.timestamp_header: str(timestamp),
    }
    with pytest.raises(InvalidSignatureError):
        provider.verify_callback(headers, body, now=NOW)


def test_mock_secret_must_be_long() -> None:
    with pytest.raises(ValueError, match="32"):
        MockPaymentProvider("short")


# ---- payment classification ------------------------------------------------------------------


def _order(status: str = "pending", amount: int = 50_000) -> OrderRow:
    return OrderRow(
        id=uuid4(),
        owner_id=uuid4(),
        provider="mock",
        code="PHIMABCDEFGH",
        package_id="goi-50k",
        pricing_version=catalog.PRICING_VERSION,
        credits=500,
        amount_vnd=amount,
        currency="VND",
        status=status,
        created_at=NOW,
        expires_at=NOW + timedelta(minutes=15),
        paid_at=None,
    )


@pytest.mark.parametrize(
    ("order_status", "amount", "currency", "status", "expected"),
    [
        ("pending", 50_000, "VND", "succeeded", PaymentOutcome.CREDITED),
        ("confirming", 50_000, "VND", "succeeded", PaymentOutcome.CREDITED),
        ("expired", 50_000, "VND", "succeeded", PaymentOutcome.LATE_CREDITED),
        ("pending", 49_999, "VND", "succeeded", PaymentOutcome.AMOUNT_MISMATCH),
        ("pending", 50_000, "USD", "succeeded", PaymentOutcome.CURRENCY_MISMATCH),
        ("paid", 50_000, "VND", "succeeded", PaymentOutcome.ORDER_NOT_PAYABLE),
        ("failed", 50_000, "VND", "succeeded", PaymentOutcome.ORDER_NOT_PAYABLE),
        ("pending", 50_000, "VND", "failed", PaymentOutcome.NOT_SUCCEEDED),
    ],
)
def test_payment_outcomes(
    order_status: str, amount: int, currency: str, status: str, expected: PaymentOutcome
) -> None:
    provider = MockPaymentProvider(SECRET)
    headers, body = provider.simulate(
        code="PHIMABCDEFGH",
        amount_vnd=amount,
        now=NOW,
        status=ProviderPaymentStatus(status),
    )
    payment = provider.verify_callback(headers, body, now=NOW)
    payment = payment.model_copy(update={"currency": currency})
    assert _classify(_order(order_status), payment) is expected


# ---- policy: the billing day is Vietnam's day ---------------------------------------------


def test_billing_day_follows_vietnam_time() -> None:
    policy = BillingPolicy(
        order_ttl=timedelta(minutes=15),
        quote_ttl=timedelta(minutes=15),
        user_daily_cap=2000,
        company_daily_cap_micros=0,
        timezone=ZoneInfo("Asia/Ho_Chi_Minh"),
    )
    late_utc = datetime(2026, 12, 20, 17, 30, tzinfo=UTC)  # 00:30 on the 21st in Vietnam
    assert policy.billing_day(late_utc).isoformat() == "2026-12-21"
    assert policy.day_start(late_utc) == datetime(2026, 12, 21, tzinfo=ZoneInfo("Asia/Ho_Chi_Minh"))
    assert policy.seconds_until_next_day(late_utc) == 23 * 3600 + 30 * 60


# ---- settings ----------------------------------------------------------------------------


def test_payment_settings_fail_closed() -> None:
    assert Settings(**BASE).payment_mode is PaymentMode.MOCK
    assert build_payment_provider(Settings(**BASE)) is None  # mock without a secret: off
    on = Settings(**BASE, payment_mock_secret=SecretStr(SECRET))
    assert isinstance(build_payment_provider(on), MockPaymentProvider)
    assert build_payment_provider(Settings(**BASE, payment_mode="disabled")) is None
    with pytest.raises(ValidationError, match="not implemented"):
        Settings(**BASE, payment_mode="sepay")
    with pytest.raises(ValidationError, match="at least 32"):
        Settings(**BASE, payment_mock_secret=SecretStr("short"))
    with pytest.raises(ValidationError, match="IANA"):
        Settings(**BASE, billing_timezone="Mars/Olympus")
    assert Settings(**BASE).user_daily_credit_cap == 7000
    assert Settings(**BASE).company_daily_cost_cap_micros == 0  # no paid spend by default


# ---- budget gateway --------------------------------------------------------------------------


class _RecordingBilling:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def reserve(self, owner_id: Any, **kw: Any) -> str:
        self.calls.append(kw)
        return "reserved"


def _call(provider: str, *, project: bool = True, units: int = 10) -> ProviderCall:
    return ProviderCall(
        owner_id=uuid4(),
        project_id=uuid4() if project else None,
        operation_id=uuid4(),
        provider=provider,
        kind=CallKind.VIDEO,
        units=units,
    )


async def test_gateway_admits_only_zero_cost_calls_without_a_reservation() -> None:
    gateway = BudgetGateway(cast(Any, _RecordingBilling()))
    await gateway.admit(_call("mock"))
    await gateway.admit(_call("local"))
    with pytest.raises(ProviderNotEnabledError):
        await gateway.admit(_call("kling"))
    with pytest.raises(ValueError, match="non-negative"):
        await gateway.admit(_call("mock", units=-1))


@pytest.mark.parametrize(
    ("call", "call_key", "max_cost", "message"),
    [
        (_call("kling", project=False), "scene-1", 10, "project"),
        (_call("kling"), "Bad Key!", 10, "call key"),
        (_call("kling"), "scene-1", -1, "non-negative"),
        (_call("mock"), "scene-1", 5, "zero-cost"),
    ],
)
async def test_gateway_validates_reservations(
    call: ProviderCall, call_key: str, max_cost: int, message: str
) -> None:
    billing = _RecordingBilling()
    gateway = BudgetGateway(cast(Any, billing))
    with pytest.raises(ValueError, match=message):
        await gateway.reserve(
            call, hold_id=uuid4(), call_key=call_key, max_credits=60, max_cost_micros=max_cost
        )
    assert billing.calls == []
    reserved = await gateway.reserve(
        _call("kling"), hold_id=uuid4(), call_key="scene-1", max_credits=60, max_cost_micros=9
    )
    assert cast(object, reserved) == "reserved"
    assert billing.calls[0]["kind"] == "video"
