"""Credits and mock payments through the running stack (P06, ADR 0013)."""

from __future__ import annotations

import os
import secrets
from collections.abc import Iterator

import httpx
import pytest

from phimai.core.config import Settings, get_settings

pytestmark = pytest.mark.e2e

API_URL = os.environ.get("PHIMAI_E2E_API_URL", "http://127.0.0.1:8000")


@pytest.fixture(scope="module")
def settings() -> Iterator[Settings]:
    get_settings.cache_clear()
    yield get_settings()
    get_settings.cache_clear()


def _auth(subject: str) -> dict[str, str]:
    return {"Authorization": f"Bearer test.e2e-billing-{subject}"}


@pytest.fixture
def users(settings: Settings) -> tuple[dict[str, str], dict[str, str]]:
    if settings.auth_mode.value != "test":
        pytest.skip("stack runs Descope mode; billing is covered by integration tests")
    suffix = secrets.token_hex(4)
    return _auth(f"alice-{suffix}"), _auth(f"bob-{suffix}")


def test_a_mock_top_up_end_to_end(users: tuple[dict[str, str], dict[str, str]]) -> None:
    alice, bob = users
    with httpx.Client(base_url=API_URL, timeout=10) as client:
        packages = client.get("/v1/payments/packages", headers=alice).json()
        assert [(p["id"], p["price_vnd"], p["credits"]) for p in packages["items"]] == [
            ("goi-50k", 50_000, 500),
            ("goi-100k", 100_000, 1_100),
            ("goi-200k", 200_000, 2_400),
            ("goi-500k", 500_000, 6_500),
        ]
        body = {"package_id": "goi-50k"}
        assert client.post("/v1/payments/orders", json=body, headers=alice).status_code == 422
        key = {"Idempotency-Key": f"e2e-{secrets.token_hex(8)}"}
        created = client.post("/v1/payments/orders", json=body, headers=alice | key)
        assert created.status_code == 201
        order = created.json()
        assert (order["amount_vnd"], order["credits"], order["status"]) == (50_000, 500, "pending")
        assert order["checkout"]["transfer_note"] == order["code"] == order["transfer_note"]
        replay = client.post("/v1/payments/orders", json=body, headers=alice | key)
        assert replay.json()["id"] == order["id"]
        reused = client.post(
            "/v1/payments/orders", json={"package_id": "goi-200k"}, headers=alice | key
        )
        assert (reused.status_code, reused.json()["error"]["code"]) == (409, "idempotency_conflict")

        # Another user cannot see, or pay, this order.
        assert client.get(f"/v1/payments/orders/{order['id']}", headers=bob).status_code == 404
        assert (
            client.post(f"/v1/payments/mock/orders/{order['id']}/pay", headers=bob).status_code
            == 404
        )

        paid = client.post(f"/v1/payments/mock/orders/{order['id']}/pay", headers=alice)
        assert paid.status_code == 200
        assert paid.json()["status"] == "paid"
        assert paid.json()["checkout"] is None
        balance = client.get("/v1/credits/balance", headers=alice).json()
        assert balance == {
            "balance": 500,
            "held": 0,
            "available": 500,
            "promo": 0,
            "promo_expires_at": None,
        }
        ledger = client.get("/v1/credits/ledger", headers=alice).json()["items"]
        assert [(e["kind"], e["available_delta"]) for e in ledger] == [("topup", 500)]
        assert client.get("/v1/credits/balance", headers=bob).json()["balance"] == 0
        orders = client.get("/v1/payments/orders", headers=alice).json()["items"]
        assert [o["id"] for o in orders if o["id"] == order["id"]] == [order["id"]]


def test_payment_callbacks_must_be_signed() -> None:
    with httpx.Client(base_url=API_URL, timeout=10) as client:
        unsigned = client.post("/v1/payments/ipn/mock", content=b'{"order_code": "PHIMXXXXXXXX"}')
        assert (unsigned.status_code, unsigned.json()["error"]["code"]) == (
            401,
            "invalid_signature",
        )
        assert client.post("/v1/payments/ipn/sepay", content=b"{}").status_code == 404
        assert client.get("/v1/credits/balance").status_code == 401
