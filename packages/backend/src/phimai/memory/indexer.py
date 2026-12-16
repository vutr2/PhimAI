"""ContextIndexer: chunk, embed (cache first), stage, then publish atomically (handouts §6).

Runs inside an operation (P03). Every write checks the operation's lease and fence, so a worker
that lost its lease can neither stage nor publish.

- Unchanged chunk text is never embedded twice: the project-scoped cache is keyed by model,
  dimensions and text hash.
- Chunks are staged invisibly in batches; the provider is called outside any transaction.
- Publishing is one transaction: lock the project (active) and its index version, re-check
  ordering, verify every staged chunk is present, make them visible at version v+1, retire
  what the record replaces, record the version.
- A failed or interrupted run leaves no visible change: staged rows are deleted on the next
  attempt or on failure.
- An older record never publishes over a newer one; deleted projects publish nothing.
"""

from __future__ import annotations

from enum import StrEnum
from uuid import UUID

from phimai.execution.jobs import OperationContext
from phimai.persistence import memory as repo
from phimai.persistence import operations as ops_repo
from phimai.persistence import projects as projects_repo
from phimai.persistence.database import DatabaseEngine
from phimai.persistence.memory import ContextRecordRow, StagedChunk
from phimai.persistence.rls import user_scope
from phimai.rag.chunker import CHUNKER_VERSION, ChunkingPolicy, TextChunk, chunk_text
from phimai.rag.embedding import EMBED_BATCH_SIZE, ChunkEmbedder


class IndexOutcome(StrEnum):
    PUBLISHED = "published"
    ALREADY_DONE = "already_done"
    SUPERSEDED = "superseded"
    PROJECT_DELETED = "project_deleted"
    MISSING = "missing"
    LEASE_LOST = "lease_lost"


class IndexIncompleteError(Exception):
    """Staged chunks do not match the chunk plan: never publish a partial index."""


class ContextIndexer:
    def __init__(
        self,
        engine: DatabaseEngine,
        embedder: ChunkEmbedder,
        chunking: ChunkingPolicy | None = None,
    ) -> None:
        self._engine = engine
        self._embedder = embedder
        self._chunking = chunking or ChunkingPolicy()

    async def index(self, ctx: OperationContext) -> IndexOutcome:
        owner_id, record_id = ctx.owner_id, ctx.subject_id
        async with user_scope(self._engine, owner_id) as conn:
            if not await ops_repo.lease_held(conn, ctx.operation_id, ctx.fence):
                return IndexOutcome.LEASE_LOST
            record = await repo.get_context_record(conn, record_id, lock=True)
            if record is None:
                return IndexOutcome.MISSING
            if record.index_status in ("indexed", "superseded"):
                return IndexOutcome.ALREADY_DONE
            if await projects_repo.get_project(conn, record.project_id) is None:
                return IndexOutcome.PROJECT_DELETED
            await repo.set_record_status(
                conn, record.id, "indexing", ("pending", "indexing", "failed")
            )
            await repo.delete_staged_chunks(conn, record.id)  # leftovers of a crashed attempt
            body = record.body
            if body is None and record.document_id is not None:
                body = await repo.get_document_body(conn, record.document_id)
        if body is None:
            return IndexOutcome.MISSING

        chunks = chunk_text(body, self._chunking)
        for batch_index, start in enumerate(range(0, len(chunks), EMBED_BATCH_SIZE)):
            outcome = await self._stage(
                ctx, record, chunks[start : start + EMBED_BATCH_SIZE], batch_index
            )
            if outcome is not None:
                return outcome
        return await self._publish(ctx, record, len(chunks))

    async def _stage(
        self,
        ctx: OperationContext,
        record: ContextRecordRow,
        batch: list[TextChunk],
        batch_index: int,
    ) -> IndexOutcome | None:
        spec = self._embedder.spec
        unique = list({c.content_sha256: c for c in batch}.values())
        async with user_scope(self._engine, record.owner_id) as conn:
            cached = await repo.lookup_embeddings(
                conn,
                record.project_id,
                spec.model,
                spec.dimensions,
                [c.content_sha256 for c in unique],
            )
        missing = [c for c in unique if c.content_sha256 not in cached]
        vectors = await self._embedder.embed(
            owner_id=record.owner_id,
            project_id=record.project_id,
            operation_id=ctx.operation_id,
            batch_index=batch_index,
            texts=[c.text for c in missing],
        )
        async with user_scope(self._engine, record.owner_id) as conn:
            if not await ops_repo.lease_held(conn, ctx.operation_id, ctx.fence):
                return IndexOutcome.LEASE_LOST
            # Holding the project row lock: a concurrent delete waits for this transaction.
            if await projects_repo.get_project(conn, record.project_id, lock=True) is None:
                return IndexOutcome.PROJECT_DELETED
            for chunk, vector in zip(missing, vectors, strict=True):
                await repo.insert_embedding(
                    conn,
                    owner_id=record.owner_id,
                    project_id=record.project_id,
                    model=spec.model,
                    dimensions=spec.dimensions,
                    content_sha256=chunk.content_sha256,
                    vector=vector,
                    token_count=chunk.token_count,
                )
            ids = await repo.lookup_embeddings(
                conn,
                record.project_id,
                spec.model,
                spec.dimensions,
                [c.content_sha256 for c in unique],
            )
            await repo.insert_staged_chunks(
                conn,
                owner_id=record.owner_id,
                project_id=record.project_id,
                record=record,
                chunker_version=CHUNKER_VERSION,
                chunks=[
                    StagedChunk(
                        ordinal=c.ordinal,
                        body=c.text,
                        char_start=c.char_start,
                        char_end=c.char_end,
                        token_count=c.token_count,
                        scene_label=c.scene_label,
                        content_sha256=c.content_sha256,
                        embedding_id=ids[c.content_sha256],
                    )
                    for c in batch
                ],
            )
        return None

    async def _publish(
        self, ctx: OperationContext, record: ContextRecordRow, expected_chunks: int
    ) -> IndexOutcome:
        async with user_scope(self._engine, record.owner_id) as conn:
            if not await ops_repo.lease_held(conn, ctx.operation_id, ctx.fence):
                return IndexOutcome.LEASE_LOST
            if await projects_repo.get_project(conn, record.project_id, lock=True) is None:
                return IndexOutcome.PROJECT_DELETED
            await repo.ensure_memory_state(conn, record.owner_id, record.project_id)
            current = await repo.lock_index_version(conn, record.project_id)
            locked = await repo.get_context_record(conn, record.id, lock=True)
            if current is None or locked is None or locked.index_status != "indexing":
                return IndexOutcome.ALREADY_DONE
            if await repo.newer_record_blocks(
                conn, record.project_id, record.subject_key, record.version, record.approval
            ):
                await repo.delete_staged_chunks(conn, record.id)
                await repo.set_record_status(conn, record.id, "superseded", ("indexing",))
                return IndexOutcome.SUPERSEDED
            if await repo.count_staged_chunks(conn, record.id) != expected_chunks:
                raise IndexIncompleteError("staged chunks do not match the chunk plan")
            version = current + 1
            published = await repo.publish_staged_chunks(conn, record.id, version)
            replaced = await repo.records_superseded_by(
                conn, record.project_id, record.subject_key, record.version, record.approval
            )
            if replaced:
                await repo.retire_chunks(conn, replaced, version)
                for old in replaced:
                    await repo.set_record_status(conn, old, "superseded", ("indexed",))
            await repo.set_record_status(
                conn, record.id, "indexed", ("indexing",), indexed_version=version
            )
            await repo.insert_index_version(
                conn,
                owner_id=record.owner_id,
                project_id=record.project_id,
                version=version,
                record_id=record.id,
                chunk_count=published,
                model=self._embedder.spec.model,
            )
            await repo.set_index_version(conn, record.project_id, version)
            await projects_repo.audit(
                conn,
                record.owner_id,
                "memory.indexed",
                {"record_id": str(record.id), "index_version": version, "chunks": published},
            )
        return IndexOutcome.PUBLISHED

    async def mark_failed(self, owner_id: UUID, record_id: UUID) -> None:
        """Final failure: drop staged rows; the record stays readable as canonical context."""
        async with user_scope(self._engine, owner_id) as conn:
            await repo.delete_staged_chunks(conn, record_id)
            await repo.set_record_status(conn, record_id, "failed", ("pending", "indexing"))


class MemoryPurger:
    """Removes all memory of a deleted project (RLS only allows it after the tombstone)."""

    def __init__(self, engine: DatabaseEngine) -> None:
        self._engine = engine

    async def purge(self, owner_id: UUID, project_id: UUID) -> int:
        async with user_scope(self._engine, owner_id) as conn:
            if not await projects_repo.deleted_project_exists(conn, project_id):
                return 0
            chunks = await repo.purge_project_memory(conn, project_id)
            await projects_repo.audit(
                conn,
                owner_id,
                "memory.purged",
                {"project_id": str(project_id), "chunks": chunks},
            )
        return chunks
