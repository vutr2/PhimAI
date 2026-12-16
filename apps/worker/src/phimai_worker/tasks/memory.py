"""Memory ingestion and indexing (memory_ingestion queue, P04).

- ``phimai.memory.ingest_document``: an uploaded script was stored; register it as canonical
  context (``MemoryWriter.record_document``), which queues its indexing.
- ``phimai.memory.index_context``: chunk, embed (cache first) and publish one context record.

Both run through ``OperationRunner``: claimed and fenced in PostgreSQL, durable retries.
Embeddings use the configured backend (mock, or self-hosted BGE-M3: ADR 0012) behind
``ZeroCostGate``, which refuses any paid provider until the budget gateway exists (P06).

``memory_reader`` is the one place a configured ``MemoryReader`` is built (P05), for the graph
nodes of P07.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from celery import shared_task

from phimai.caching.client import create_cache_client
from phimai.caching.secure import CacheKeyFactory, SecureCache
from phimai.core.config import Settings, get_settings
from phimai.core.errors import ProviderNotEnabledError
from phimai.execution.contracts import TaskEnvelope
from phimai.execution.jobs import (
    OperationContext,
    OperationRunner,
    PermanentFailure,
    RunOutcome,
)
from phimai.execution.task_names import MEMORY_INDEX_CONTEXT, MEMORY_INGEST_DOCUMENT
from phimai.memory.indexer import ContextIndexer
from phimai.memory.reader import MemoryReader
from phimai.memory.writer import MemoryWriter
from phimai.persistence.database import DatabaseEngine, create_task_db_engine
from phimai.providers.factory import build_embedding_provider, build_reranker
from phimai.rag.chunker import ChunkingPolicy
from phimai.rag.embedding import ChunkEmbedder, EmbeddingSpec
from phimai.rag.rerank import ChunkReranker
from phimai.security.gateway import ZeroCostGate

logger = logging.getLogger("phimai_worker.memory")


def _envelope(raw: Any, task_type: str) -> TaskEnvelope:
    envelope = TaskEnvelope.model_validate(raw)
    if envelope.task_type != task_type or envelope.project_id is None:
        raise ValueError("envelope does not match task")
    return envelope


def chunking_policy(settings: Settings) -> ChunkingPolicy:
    return ChunkingPolicy(
        target_tokens=settings.chunk_target_tokens,
        max_tokens=settings.chunk_max_tokens,
        overlap_tokens=settings.chunk_overlap_tokens,
    )


def embedder(settings: Settings) -> ChunkEmbedder:
    spec = EmbeddingSpec(settings.embedding_model, settings.embedding_dimensions)
    return ChunkEmbedder(build_embedding_provider(settings), ZeroCostGate(), spec)


def reranker(settings: Settings) -> ChunkReranker:
    return ChunkReranker(build_reranker(settings), ZeroCostGate(), settings.rerank_model)


@asynccontextmanager
async def memory_reader(settings: Settings, engine: DatabaseEngine) -> AsyncIterator[MemoryReader]:
    """A reader wired from settings, for one task run (its cache client is closed on exit).

    Without ``cache_hmac_key`` there is no retrieval cache at all: never an unkeyed one.
    """
    key = settings.cache_hmac_key
    client = create_cache_client(settings) if key is not None else None
    try:
        cache = (
            SecureCache(client=client, keys=CacheKeyFactory(key.get_secret_value()))
            if key is not None
            else None
        )
        yield MemoryReader(
            engine,
            embedder=embedder(settings),
            reranker=reranker(settings),
            cache=cache,
            candidates=settings.retrieval_candidates,
            default_budget=settings.retrieval_token_budget,
            cache_ttl_seconds=settings.retrieval_cache_ttl_seconds,
        )
    finally:
        if client is not None:
            await client.aclose()


async def _ingest(settings: Settings, envelope: TaskEnvelope) -> RunOutcome:
    engine = create_task_db_engine(settings)

    async def handle(context: OperationContext) -> None:
        if context.project_id is None:
            raise PermanentFailure("missing_project")
        written = await MemoryWriter(engine).record_document(
            context.owner_id, context.project_id, context.subject_id
        )
        logger.info(
            "document ingested",
            extra={
                "fields": {
                    "document_id": str(context.subject_id),
                    "record_id": str(written.record_id) if written else None,
                }
            },
        )

    try:
        return await OperationRunner(engine).run(envelope, handle)
    finally:
        await engine.dispose()


async def _index(settings: Settings, envelope: TaskEnvelope) -> RunOutcome:
    engine = create_task_db_engine(settings)

    async def handle(context: OperationContext) -> None:
        try:
            indexer = ContextIndexer(engine, embedder(settings), chunking_policy(settings))
        except ProviderNotEnabledError:
            raise PermanentFailure("provider_not_enabled") from None
        try:
            outcome = await indexer.index(context)
        except ProviderNotEnabledError:
            await indexer.mark_failed(context.owner_id, context.subject_id)
            raise PermanentFailure("provider_not_enabled") from None
        except Exception:
            # Retried by the runner with backoff; on the last attempt the record is marked
            # failed (still readable as canonical context) before the error is recorded.
            if context.attempt >= context.max_attempts:
                await indexer.mark_failed(context.owner_id, context.subject_id)
            raise
        logger.info(
            "context indexed",
            extra={"fields": {"record_id": str(context.subject_id), "outcome": outcome.value}},
        )

    try:
        return await OperationRunner(engine).run(envelope, handle)
    finally:
        await engine.dispose()


@shared_task(name=MEMORY_INGEST_DOCUMENT)
def ingest_document(envelope: dict[str, Any]) -> str:
    parsed = _envelope(envelope, MEMORY_INGEST_DOCUMENT)
    return asyncio.run(_ingest(get_settings(), parsed)).value


@shared_task(name=MEMORY_INDEX_CONTEXT)
def index_context(envelope: dict[str, Any]) -> str:
    parsed = _envelope(envelope, MEMORY_INDEX_CONTEXT)
    return asyncio.run(_index(get_settings(), parsed)).value
