"""Embedding calls: admitted by the provider gate, batched, and validated before use.

Cache lookups and storage belong to the memory lifecycle (``memory.indexer``); this module only
turns texts into vectors for cache misses.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from uuid import UUID

from phimai.providers.contracts import EmbeddingProvider, EmbeddingRequest
from phimai.rag.tokens import estimate_tokens
from phimai.security.gateway import CallKind, ProviderCall, ProviderCallGate

EMBED_BATCH_SIZE = 64


@dataclass(frozen=True, slots=True)
class EmbeddingSpec:
    model: str
    dimensions: int


class EmbeddingResponseError(Exception):
    """The provider answered, but not with one finite vector of the right size per text."""


async def embed_texts(
    provider: EmbeddingProvider,
    gate: ProviderCallGate,
    *,
    owner_id: UUID,
    project_id: UUID,
    operation_id: UUID,
    batch_index: int,
    spec: EmbeddingSpec,
    texts: list[str],
) -> list[tuple[float, ...]]:
    if not texts:
        return []
    if len(texts) > EMBED_BATCH_SIZE:
        raise ValueError("batch too large")
    await gate.admit(
        ProviderCall(
            owner_id=owner_id,
            project_id=project_id,
            operation_id=operation_id,
            provider=provider.name,
            kind=CallKind.EMBEDDING,
            units=sum(estimate_tokens(t) for t in texts),
        )
    )
    response = await provider.embed(
        EmbeddingRequest(
            # Per-batch idempotency key for providers that support one.
            operation_id=f"{operation_id}:{batch_index}",
            model=spec.model,
            texts=tuple(texts),
            dimensions=spec.dimensions,
        )
    )
    vectors = list(response.vectors)
    if response.model != spec.model or len(vectors) != len(texts):
        raise EmbeddingResponseError("unexpected model or vector count")
    for vector in vectors:
        if len(vector) != spec.dimensions or not all(math.isfinite(v) for v in vector):
            raise EmbeddingResponseError("unexpected vector size or non-finite value")
    return vectors


class ChunkEmbedder:
    """Provider, gate and model bound together: what memory uses to embed cache misses.

    Memory never sees the provider itself (ADR 0001: memory -> rag -> providers/security).
    """

    def __init__(
        self, provider: EmbeddingProvider, gate: ProviderCallGate, spec: EmbeddingSpec
    ) -> None:
        self._provider = provider
        self._gate = gate
        self.spec = spec

    async def embed(
        self,
        *,
        owner_id: UUID,
        project_id: UUID,
        operation_id: UUID,
        batch_index: int,
        texts: list[str],
    ) -> list[tuple[float, ...]]:
        return await embed_texts(
            self._provider,
            self._gate,
            owner_id=owner_id,
            project_id=project_id,
            operation_id=operation_id,
            batch_index=batch_index,
            spec=self.spec,
            texts=texts,
        )
