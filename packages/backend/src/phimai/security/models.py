"""Language-model calls through the permission and cost gateway (handouts §8; ADR 0001/0014).

Agents reach a provider only through here. The gate admits the call before it is made: a
zero-cost provider passes, and a paid one must reserve through the budget gateway (P06). Live
providers stay refused until approved adapters exist.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal
from uuid import UUID

from phimai.providers.contracts import ChatMessage, LLMProvider, LLMRequest
from phimai.security.gateway import CallKind, ProviderCall, ProviderCallGate

Role = Literal["user", "assistant"]


class GatedLanguageModel:
    def __init__(
        self,
        provider: LLMProvider,
        gate: ProviderCallGate,
        *,
        model: str,
        max_output_tokens: int = 4000,
    ) -> None:
        self._provider = provider
        self._gate = gate
        self._model = model
        self._max_output_tokens = max_output_tokens

    @property
    def provider_name(self) -> str:
        return self._provider.name

    async def complete(
        self,
        *,
        owner_id: UUID,
        project_id: UUID,
        operation_id: UUID,
        call_key: str,
        system_prompt: str,
        messages: Sequence[tuple[Role, str]],
    ) -> str:
        characters = len(system_prompt) + sum(len(content) for _, content in messages)
        await self._gate.admit(
            ProviderCall(
                owner_id=owner_id,
                project_id=project_id,
                operation_id=operation_id,
                provider=self._provider.name,
                kind=CallKind.LLM,
                units=characters // 4 + self._max_output_tokens,  # an upper bound in tokens
            )
        )
        response = await self._provider.complete(
            LLMRequest(
                operation_id=f"{operation_id}:{call_key}"[:100],
                model=self._model,
                system_prompt=system_prompt,
                messages=tuple(
                    ChatMessage(role=role, content=content) for role, content in messages
                ),
                max_output_tokens=self._max_output_tokens,
            )
        )
        return response.text
