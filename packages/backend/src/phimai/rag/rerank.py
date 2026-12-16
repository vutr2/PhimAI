"""Reranking behind the provider call gate (zero-cost self-hosted reranker until P06)."""

from __future__ import annotations

from uuid import UUID

from phimai.providers.contracts import RerankProvider, RerankRequest
from phimai.rag.tokens import estimate_tokens
from phimai.security.gateway import CallKind, ProviderCall, ProviderCallGate


class RerankResponseError(Exception):
    """The reranker answered with a score count that does not match the documents."""


class ChunkReranker:
    def __init__(self, provider: RerankProvider, gate: ProviderCallGate, model: str) -> None:
        self._provider = provider
        self._gate = gate
        self.model = model

    async def score(
        self,
        *,
        owner_id: UUID,
        project_id: UUID,
        operation_id: UUID,
        query: str,
        documents: list[str],
    ) -> list[float]:
        if not documents:
            return []
        await self._gate.admit(
            ProviderCall(
                owner_id=owner_id,
                project_id=project_id,
                operation_id=operation_id,
                provider=self._provider.name,
                kind=CallKind.RERANK,
                units=estimate_tokens(query) * len(documents)
                + sum(estimate_tokens(d) for d in documents),
            )
        )
        response = await self._provider.rerank(
            RerankRequest(
                operation_id=str(operation_id),
                model=self.model,
                query=query,
                documents=tuple(documents),
            )
        )
        if len(response.scores) != len(documents):
            raise RerankResponseError("score count does not match the documents")
        return list(response.scores)
