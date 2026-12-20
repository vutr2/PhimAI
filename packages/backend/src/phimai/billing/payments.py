"""Payment provider port and the local mock provider (P06, ADR 0013).

A provider turns an order into checkout instructions, verifies its callbacks before anything is
stored or changed, acknowledges them, and answers status queries for reconciliation. SePay
(handouts §1) is implemented in P11, from its official documentation and with merchant approval;
nothing here guesses its API.

The mock is our own protocol. A callback is JSON signed with HMAC-SHA256 over
``"<unix timestamp>." + body``, under ``PHIMAI_PAYMENT_MOCK_SECRET``. The timestamp must be within
five minutes, so a captured callback cannot be replayed later. A replay inside the window is
still harmless: the transaction ID is unique and credits are posted once.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol

from pydantic import Field, ValidationError

from phimai.core.contracts import StrictModel
from phimai.core.errors import InvalidSignatureError

MAX_CALLBACK_BYTES = 16 * 1024


class ProviderPaymentStatus(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    PENDING = "pending"


class VerifiedPayment(StrictModel):
    """A provider payment whose callback or query answer has been verified."""

    provider: str = Field(pattern=r"^[a-z0-9_-]{1,40}$")
    provider_txn_id: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,100}$")
    order_code: str = Field(min_length=1, max_length=40)
    amount_vnd: int = Field(ge=0, le=10**12)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    status: ProviderPaymentStatus
    occurred_at: datetime | None = None
    # Minimal evidence kept with the transaction: identifiers and amounts, never card or account
    # data, never the signature.
    evidence: dict[str, str] = Field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Checkout:
    """How the user pays. Bank transfer with the order code as the transfer note (SePay-style)."""

    method: str
    bank_name: str
    account_number: str
    account_name: str
    amount_vnd: int
    transfer_note: str


class PaymentProvider(Protocol):
    name: str

    def checkout(self, *, code: str, amount_vnd: int) -> Checkout: ...

    def verify_callback(
        self, headers: Mapping[str, str], body: bytes, *, now: datetime
    ) -> VerifiedPayment:
        """Verify before anything else; raise InvalidSignatureError on any doubt."""
        ...

    def acknowledge(self) -> tuple[int, dict[str, object]]:
        """The provider-specific answer for a verified callback, whether new or a duplicate."""
        ...

    async def query(self, code: str) -> VerifiedPayment | None:
        """The provider's view of a payment for this order code, for reconciliation."""
        ...


class _MockCallback(StrictModel):
    transaction_id: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,100}$")
    order_code: str = Field(min_length=1, max_length=40)
    amount_vnd: int = Field(ge=0, le=10**12)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    status: ProviderPaymentStatus
    occurred_at: datetime


class MockPaymentProvider:
    name = "mock"
    signature_header = "x-phimai-signature"
    timestamp_header = "x-phimai-timestamp"
    tolerance_seconds = 300

    def __init__(self, secret: str) -> None:
        if len(secret) < 32:
            raise ValueError("mock payment secret must be at least 32 characters")
        self._secret = secret.encode("utf-8")

    def checkout(self, *, code: str, amount_vnd: int) -> Checkout:
        return Checkout(
            method="bank_transfer",
            bank_name="PhimAI Mock Bank",
            account_number="0000000000",
            account_name="PHIMAI MOCK",
            amount_vnd=amount_vnd,
            transfer_note=code,
        )

    def sign(self, body: bytes, timestamp: int) -> str:
        digest = hmac.new(self._secret, f"{timestamp}.".encode() + body, hashlib.sha256)
        return "sha256=" + digest.hexdigest()

    def verify_callback(
        self, headers: Mapping[str, str], body: bytes, *, now: datetime
    ) -> VerifiedPayment:
        lowered = {k.lower(): v for k, v in headers.items()}
        signature = lowered.get(self.signature_header, "")
        raw_timestamp = lowered.get(self.timestamp_header, "")
        if len(body) > MAX_CALLBACK_BYTES or not signature or not raw_timestamp.isdigit():
            raise InvalidSignatureError("missing or malformed signature headers")
        timestamp = int(raw_timestamp)
        if abs(now.timestamp() - timestamp) > self.tolerance_seconds:
            raise InvalidSignatureError("callback timestamp outside the tolerance window")
        if not hmac.compare_digest(self.sign(body, timestamp), signature):
            raise InvalidSignatureError("signature mismatch")
        try:
            callback = _MockCallback.model_validate_json(body)
        except ValidationError:
            raise InvalidSignatureError("signed body is not a valid callback") from None
        return VerifiedPayment(
            provider=self.name,
            provider_txn_id=callback.transaction_id,
            order_code=callback.order_code,
            amount_vnd=callback.amount_vnd,
            currency=callback.currency,
            status=callback.status,
            occurred_at=callback.occurred_at,
            evidence={
                "transaction_id": callback.transaction_id,
                "order_code": callback.order_code,
                "amount_vnd": str(callback.amount_vnd),
                "status": callback.status.value,
            },
        )

    def acknowledge(self) -> tuple[int, dict[str, object]]:
        return 200, {"success": True}

    async def query(self, code: str) -> VerifiedPayment | None:
        return None  # the mock bank keeps no records: an unpaid order simply expires

    def simulate(
        self,
        *,
        code: str,
        amount_vnd: int,
        now: datetime,
        transaction_id: str | None = None,
        status: ProviderPaymentStatus = ProviderPaymentStatus.SUCCEEDED,
    ) -> tuple[dict[str, str], bytes]:
        """A signed callback as the mock bank would send it (local and test only)."""
        body = json.dumps(
            {
                "transaction_id": transaction_id or f"MOCK-{secrets.token_hex(8).upper()}",
                "order_code": code,
                "amount_vnd": amount_vnd,
                "currency": "VND",
                "status": status.value,
                "occurred_at": now.astimezone(UTC).isoformat(),
            },
            separators=(",", ":"),
        ).encode()
        timestamp = int(now.timestamp())
        return {
            self.signature_header: self.sign(body, timestamp),
            self.timestamp_header: str(timestamp),
        }, body
