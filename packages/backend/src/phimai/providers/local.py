"""Client for the self-hosted embedder service (ADR 0012): BGE-M3 vectors and reranking.

Stateless I/O: the base URL comes from validated settings (an internal service name), never
from a request. Every response is checked against the configured model id and dimensions, so a
swapped or misconfigured model cannot write incompatible vectors into the index.
"""

from __future__ import annotations

import math
from typing import Any

import httpx

from phimai.core.errors import DependencyUnavailableError
from phimai.providers.contracts import (
    EmbeddingRequest,
    EmbeddingResponse,
    RerankRequest,
    RerankResponse,
)

LOCAL_PROVIDER = "local"
# Texts per HTTP call to the CPU embedder. A 64-chunk indexing batch in one call took about a
# minute (over the timeout) and held the service's single slot, so queries and reranks queued
# behind it. Calls of 8 (the service's own batch) take about 8 s with long chunks; retrieval
# requests interleave between them.
MAX_TEXTS_PER_CALL = 8


class EmbedderUnavailableError(DependencyUnavailableError):
    """The embedder did not answer, or answered with an error status."""


class EmbedderResponseError(Exception):
    """The embedder answered with something that does not match the configured model."""


async def _post(
    base_url: str,
    path: str,
    payload: dict[str, Any],
    timeout_seconds: float,
    transport: httpx.AsyncBaseTransport | None,
) -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(
            base_url=base_url, timeout=timeout_seconds, transport=transport, follow_redirects=False
        ) as client:
            response = await client.post(path, json=payload)
    except httpx.HTTPError as exc:
        raise EmbedderUnavailableError(f"embedder request failed: {type(exc).__name__}") from None
    if response.status_code != 200:
        raise EmbedderUnavailableError(f"embedder answered {response.status_code}")
    data = response.json()
    if not isinstance(data, dict):
        raise EmbedderResponseError("embedder response is not an object")
    return data


class LocalEmbeddingProvider:
    name = LOCAL_PROVIDER

    def __init__(
        self,
        base_url: str,
        model: str,
        dimensions: int,
        timeout: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
        max_texts_per_call: int = MAX_TEXTS_PER_CALL,
    ) -> None:
        if max_texts_per_call < 1:
            raise ValueError("max_texts_per_call must be positive")
        self._base_url = base_url
        self._model = model
        self._dimensions = dimensions
        self._timeout = timeout
        self._transport = transport
        self._per_call = max_texts_per_call

    async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse:
        if (request.model, request.dimensions) != (self._model, self._dimensions):
            raise EmbedderResponseError("request does not match the configured embedding model")
        checked: list[tuple[float, ...]] = []
        texts = list(request.texts)
        for start in range(0, len(texts), self._per_call):  # sequential, in order
            checked.extend(await self._embed_call(texts[start : start + self._per_call]))
        return EmbeddingResponse(
            provider=self.name,
            model=self._model,
            dimensions=self._dimensions,
            vectors=tuple(checked),
            input_tokens=0,  # not reported by the service; self-hosted, so nothing is billed
        )

    async def _embed_call(self, texts: list[str]) -> list[tuple[float, ...]]:
        data = await _post(
            self._base_url, "/v1/embed", {"texts": texts}, self._timeout, self._transport
        )
        vectors = data.get("vectors")
        if data.get("model") != self._model or data.get("dimensions") != self._dimensions:
            raise EmbedderResponseError("embedder serves a different model or dimension")
        if not isinstance(vectors, list) or len(vectors) != len(texts):
            raise EmbedderResponseError("embedder returned the wrong number of vectors")
        checked: list[tuple[float, ...]] = []
        for vector in vectors:
            if not isinstance(vector, list) or len(vector) != self._dimensions:
                raise EmbedderResponseError("embedder returned a vector of the wrong size")
            values = tuple(float(v) for v in vector)
            if not all(math.isfinite(v) for v in values):
                raise EmbedderResponseError("embedder returned a non-finite value")
            checked.append(values)
        return checked


class LocalReranker:
    name = LOCAL_PROVIDER

    def __init__(
        self,
        base_url: str,
        model: str,
        timeout: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url
        self._model = model
        self._timeout = timeout
        self._transport = transport

    async def rerank(self, request: RerankRequest) -> RerankResponse:
        if request.model != self._model:
            raise EmbedderResponseError("request does not match the configured rerank model")
        data = await _post(
            self._base_url,
            "/v1/rerank",
            {"query": request.query, "documents": list(request.documents)},
            self._timeout,
            self._transport,
        )
        scores = data.get("scores")
        if data.get("model") != self._model:
            raise EmbedderResponseError("embedder serves a different rerank model")
        if not isinstance(scores, list) or len(scores) != len(request.documents):
            raise EmbedderResponseError("reranker returned the wrong number of scores")
        values = tuple(float(s) for s in scores)
        if not all(math.isfinite(v) for v in values):
            raise EmbedderResponseError("reranker returned a non-finite score")
        return RerankResponse(provider=self.name, model=self._model, scores=values)
