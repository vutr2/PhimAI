"""Provider call gate: every model call is admitted here before it is made (handouts §5, §8).

``ZeroCostGate`` admits only zero-cost providers: the deterministic mock and the self-hosted
models (ADR 0012). Everything else is refused, so no paid call can happen without budget
admission. Metered calls (P07/P08) go through ``security.budget.BudgetGateway``, which reserves
customer credits and provider cost before the call and settles it once (P06, ADR 0013).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from phimai.core.errors import ProviderNotEnabledError

MOCK_PROVIDER = "mock"
LOCAL_PROVIDER = "local"  # self-hosted on our own servers: no per-call charge
ZERO_COST_PROVIDERS = frozenset({MOCK_PROVIDER, LOCAL_PROVIDER})


class CallKind(StrEnum):
    EMBEDDING = "embedding"
    RERANK = "rerank"
    LLM = "llm"
    IMAGE = "image"
    VIDEO = "video"
    SPEECH = "speech"
    SOUND = "sound"


@dataclass(frozen=True, slots=True)
class ProviderCall:
    owner_id: UUID
    project_id: UUID | None
    operation_id: UUID
    provider: str
    kind: CallKind
    units: int  # tokens, seconds or items, per kind; an upper bound before the call


class ProviderCallGate(Protocol):
    async def admit(self, call: ProviderCall) -> None:
        """Return to allow the call; raise to refuse it. Never trust the caller's estimate alone."""
        ...


class ZeroCostGate:
    async def admit(self, call: ProviderCall) -> None:
        if call.provider not in ZERO_COST_PROVIDERS:
            raise ProviderNotEnabledError(
                "paid provider calls need the budget gateway (P06) and owner approval"
            )
        if call.units < 0:
            raise ValueError("units must be non-negative")
