"""Domain error hierarchy with stable machine codes.

Each error carries a ``safe_message`` that may be shown to clients. Internal detail stays in the
exception message for (redacted) server logs and never reaches HTTP responses.
"""

from __future__ import annotations

from enum import StrEnum
from typing import ClassVar


class ErrorCode(StrEnum):
    INTERNAL = "internal_error"
    VALIDATION = "validation_error"
    NOT_FOUND = "not_found"
    METHOD_NOT_ALLOWED = "method_not_allowed"
    UNAUTHENTICATED = "unauthenticated"
    FORBIDDEN = "forbidden"
    CONFLICT = "conflict"
    RATE_LIMITED = "rate_limited"
    OVERLOADED = "overloaded"
    DEPENDENCY_UNAVAILABLE = "dependency_unavailable"
    CONFIGURATION = "configuration_error"
    PROVIDER_NOT_ENABLED = "provider_not_enabled"
    # Billing (P06): stable codes the web maps to Vietnamese messages.
    INSUFFICIENT_CREDIT = "insufficient_credit"
    CREDIT_LIMIT_REACHED = "credit_limit_reached"
    BUDGET_EXHAUSTED = "budget_exhausted"
    QUOTE_EXPIRED = "quote_expired"
    QUOTE_CHANGED = "quote_changed"
    INVALID_STATE = "invalid_state"
    IDEMPOTENCY_CONFLICT = "idempotency_conflict"
    PAYMENTS_UNAVAILABLE = "payments_unavailable"
    INVALID_SIGNATURE = "invalid_signature"
    PROMO_UNAVAILABLE = "promo_unavailable"


class PhimAIError(Exception):
    code: ClassVar[ErrorCode] = ErrorCode.INTERNAL
    http_status: ClassVar[int] = 500
    safe_message: ClassVar[str] = "Internal error."

    def __init__(self, detail: str | None = None) -> None:
        super().__init__(detail or self.safe_message)
        self.detail = detail or self.safe_message


class ConfigurationError(PhimAIError):
    code = ErrorCode.CONFIGURATION
    http_status = 500
    safe_message = "Service misconfigured."


class NotFoundError(PhimAIError):
    code = ErrorCode.NOT_FOUND
    http_status = 404
    safe_message = "Resource not found."


class ConflictError(PhimAIError):
    code = ErrorCode.CONFLICT
    http_status = 409
    safe_message = "Request conflicts with current state."


class DependencyUnavailableError(PhimAIError):
    code = ErrorCode.DEPENDENCY_UNAVAILABLE
    http_status = 503
    safe_message = "A required dependency is unavailable."


class ProviderNotEnabledError(PhimAIError):
    """Raised when live providers are requested before approval and verified adapters exist."""

    code = ErrorCode.PROVIDER_NOT_ENABLED
    http_status = 503
    safe_message = "Provider is not enabled."


class UnauthenticatedError(PhimAIError):
    """Missing, malformed, expired or untrusted credentials. Detail is never sent to clients."""

    code = ErrorCode.UNAUTHENTICATED
    http_status = 401
    safe_message = "Authentication required."


class ForbiddenError(PhimAIError):
    code = ErrorCode.FORBIDDEN
    http_status = 403
    safe_message = "Forbidden."


class AuthenticationUnavailableError(DependencyUnavailableError):
    """Identity cannot be verified right now (not configured, or signing keys unreachable).

    Fails closed with 503 instead of 401 so clients do not discard a session that may be valid.
    """

    safe_message = "Authentication is temporarily unavailable."


class RetryableError(PhimAIError):
    """Base for refusals the client should retry later; ``retry_after_seconds`` becomes the
    ``Retry-After`` header (handouts §12: admission control with retry guidance)."""

    def __init__(self, detail: str | None = None, *, retry_after_seconds: int = 30) -> None:
        super().__init__(detail)
        self.retry_after_seconds = max(1, int(retry_after_seconds))


class RateLimitedError(RetryableError):
    """This user already has too much queued or running work."""

    code = ErrorCode.RATE_LIMITED
    http_status = 429
    safe_message = "Too many requests in progress. Please retry later."


class OverloadedError(RetryableError):
    """The whole service is at its admission limit; nothing was created or reserved."""

    code = ErrorCode.OVERLOADED
    http_status = 503
    safe_message = "The service is busy. Please retry later."


# ---- billing (P06) ----------------------------------------------------------------------------


class InsufficientCreditError(PhimAIError):
    code = ErrorCode.INSUFFICIENT_CREDIT
    http_status = 402
    safe_message = "Not enough credits."


class CreditLimitReachedError(RetryableError):
    """The user's daily credit cap (owner decision: 2,000 credits a day) would be exceeded."""

    code = ErrorCode.CREDIT_LIMIT_REACHED
    http_status = 429
    safe_message = "Daily credit limit reached. Please try again tomorrow."


class BudgetExhaustedError(RetryableError):
    """The company's daily provider-cost cap would be exceeded: no paid call is made."""

    code = ErrorCode.BUDGET_EXHAUSTED
    http_status = 503
    safe_message = "Generation is paused for today. Please try again later."


class QuoteExpiredError(ConflictError):
    code = ErrorCode.QUOTE_EXPIRED
    safe_message = "The quote has expired. Please request a new one."


class QuoteChangedError(ConflictError):
    code = ErrorCode.QUOTE_CHANGED
    safe_message = "The quote changed. Please review the new total."


class InvalidStateError(ConflictError):
    code = ErrorCode.INVALID_STATE
    safe_message = "This action is not allowed in the current state."


class PromoUnavailableError(ConflictError):
    """The promotion is closed or its budget is spent (ADR 0015)."""

    code = ErrorCode.PROMO_UNAVAILABLE
    safe_message = "This promotion is no longer available."


class IdempotencyConflictError(ConflictError):
    code = ErrorCode.IDEMPOTENCY_CONFLICT
    safe_message = "This idempotency key was used for a different request."


class PaymentsUnavailableError(DependencyUnavailableError):
    code = ErrorCode.PAYMENTS_UNAVAILABLE
    safe_message = "Payments are not available right now."


class InvalidSignatureError(PhimAIError):
    """A payment callback failed verification. Nothing is stored or changed."""

    code = ErrorCode.INVALID_SIGNATURE
    http_status = 401
    safe_message = "Invalid callback signature."
