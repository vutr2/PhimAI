"""Permission and budget gateway for provider calls (handouts §8 and §9; P06, ADR 0013).

Every model call passes a gate before it runs:

- ``admit`` (``ProviderCallGate``): calls that neither cost money nor charge the customer, such
  as embeddings and reranking on the mock or the self-hosted models. Anything else is refused
  here: a metered call must reserve.
- ``reserve`` → the call → ``settle`` (delivered), ``release`` (definitely not made), or
  ``mark_uncertain`` (the provider may have charged us). The reservation is keyed by the durable
  operation and a call key, so a retried job never reserves twice. Customer credits come out of
  an approved hold. Provider cost counts against the company's daily cap.

Agents never call this with amounts of their own: graph code supplies the maxima from the
price catalog and the provider adapter (P07/P08).
"""

from __future__ import annotations

import re
from uuid import UUID

from phimai.billing.service import BillingService
from phimai.core.errors import ProviderNotEnabledError
from phimai.persistence.billing import ReservationRow
from phimai.security.gateway import ZERO_COST_PROVIDERS, ProviderCall

_CALL_KEY = re.compile(r"^[a-z0-9:_-]{1,100}$")


class BudgetGateway:
    def __init__(self, billing: BillingService) -> None:
        self._billing = billing

    async def admit(self, call: ProviderCall) -> None:
        if call.units < 0:
            raise ValueError("units must be non-negative")
        if call.provider not in ZERO_COST_PROVIDERS:
            raise ProviderNotEnabledError("a metered call must reserve through the budget gateway")

    async def reserve(
        self,
        call: ProviderCall,
        *,
        hold_id: UUID,
        call_key: str,
        max_credits: int,
        max_cost_micros: int,
    ) -> ReservationRow:
        if call.project_id is None:
            raise ValueError("a metered call belongs to a project")
        if not _CALL_KEY.fullmatch(call_key):
            raise ValueError("invalid call key")
        if call.units < 0 or max_credits < 0 or max_cost_micros < 0:
            raise ValueError("units and maxima must be non-negative")
        if call.provider in ZERO_COST_PROVIDERS and max_cost_micros != 0:
            raise ValueError("a zero-cost provider cannot reserve provider cost")
        return await self._billing.reserve(
            call.owner_id,
            hold_id=hold_id,
            operation_id=call.operation_id,
            call_key=call_key,
            provider=call.provider,
            kind=call.kind.value,
            max_credits=max_credits,
            max_cost_micros=max_cost_micros,
        )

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
        return await self._billing.settle(
            owner_id,
            reservation_id,
            credits=credits,
            cost_micros=cost_micros,
            units=units,
            provider_ref=provider_ref,
        )

    async def release(self, owner_id: UUID, reservation_id: UUID) -> None:
        await self._billing.release(owner_id, reservation_id)

    async def mark_uncertain(
        self, owner_id: UUID, reservation_id: UUID, *, provider_ref: str | None
    ) -> None:
        await self._billing.mark_uncertain(owner_id, reservation_id, provider_ref=provider_ref)
