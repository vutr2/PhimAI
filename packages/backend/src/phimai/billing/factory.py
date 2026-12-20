"""Payment provider selection, shared by the API and the worker (P06, ADR 0013)."""

from __future__ import annotations

from phimai.billing.payments import MockPaymentProvider, PaymentProvider
from phimai.billing.service import BillingPolicy, BillingService
from phimai.core.config import PaymentMode, Settings
from phimai.persistence.database import DatabaseEngine


def build_payment_provider(settings: Settings) -> PaymentProvider | None:
    """None means payments are off: orders answer 503. Never a mock without its secret.

    SePay is refused by Settings until P11; production allows only ``disabled`` until then."""
    if settings.payment_mode is PaymentMode.MOCK and settings.payment_mock_secret is not None:
        return MockPaymentProvider(settings.payment_mock_secret.get_secret_value())
    return None


def build_billing_service(settings: Settings, engine: DatabaseEngine) -> BillingService:
    return BillingService(
        engine, BillingPolicy.from_settings(settings), build_payment_provider(settings)
    )
