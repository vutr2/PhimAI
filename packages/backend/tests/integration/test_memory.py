"""P04 on real PostgreSQL: canonical context writes, chunk index, embedding cache, atomic publish.

Indexing runs as the runtime role under a claimed operation (P03), exactly as in the worker. The
embedding provider is the deterministic mock behind a counter, so tests can prove when no
provider call happens.
"""

from __future__ import annotations

import hashlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from phimai.core.config import Settings
from phimai.core.errors import NotFoundError
from phimai.execution.contracts import TaskEnvelope
from phimai.execution.jobs import JobQueue, OperationContext, RunOutcome
from phimai.execution.task_names import MEMORY_INDEX_CONTEXT
from phimai.memory.indexer import ContextIndexer, IndexOutcome, MemoryPurger
from phimai.memory.schemas import ContextWrite
from phimai.memory.writer import InvalidContextError, MemoryWriter
from phimai.persistence import memory as mem_repo
from phimai.persistence import operations as ops_repo
from phimai.persistence import projects as projects_repo
from phimai.persistence.memory import ChunkRow, StagedChunk
from phimai.persistence.rls import user_scope
from phimai.projects.service import ProjectService
from phimai.providers.contracts import EmbeddingRequest, EmbeddingResponse
from phimai.providers.mock import MockEmbeddingProvider
from phimai.rag.chunker import ChunkingPolicy
from phimai.rag.embedding import ChunkEmbedder, EmbeddingSpec
from phimai.security.gateway import ZeroCostGate

pytestmark = pytest.mark.integration

SPEC = EmbeddingSpec("mock-embed-v1", 64)
SMALL = ChunkingPolicy(target_tokens=60, max_tokens=90, overlap_tokens=10)


def script(scenes: int, tag: str = "") -> str:
    return "\n\n".join(
        f"Cảnh {i}. NỘI - NHÀ MAI - ĐÊM\nMai nói câu thoại số {i}{tag}."
        for i in range(1, scenes + 1)
    )


@dataclass
class CountingProvider:
    name: str = "mock"
    inner: MockEmbeddingProvider = field(default_factory=MockEmbeddingProvider)
    texts: list[str] = field(default_factory=list)
    calls: int = 0
    fail_from_call: int | None = None
    before_call: Callable[[], Awaitable[None]] | None = None

    async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse:
        self.calls += 1
        if self.before_call is not None:
            await self.before_call()
        if self.fail_from_call is not None and self.calls > self.fail_from_call:
            raise ConnectionError("embedding provider down")
        self.texts.extend(request.texts)
        return await self.inner.embed(request)


@dataclass
class Memory:
    runtime: AsyncEngine
    owner: AsyncEngine
    writer: MemoryWriter
    provider: CountingProvider

    def indexer(self, provider: CountingProvider | None = None) -> ContextIndexer:
        embedder = ChunkEmbedder(provider or self.provider, ZeroCostGate(), SPEC)
        return ContextIndexer(self.runtime, embedder, SMALL)

    async def project(self, user: UUID, title: str = "Bộ nhớ") -> UUID:
        return (await ProjectService(self.runtime, None).create_project(user, title)).id

    async def write(
        self, user: UUID, project: UUID, kind: str, subject: str, body: str, **extra: object
    ) -> UUID:
        write = ContextWrite.model_validate(
            {"kind": kind, "subject_key": subject, "body": body, **extra}
        )
        return (await self.writer.write(user, project, write)).record_id

    async def claim(self, user: UUID, record_id: UUID) -> OperationContext:
        """Claim the record's indexing operation (queue a fresh one if the last one finished)."""
        async with user_scope(self.runtime, user) as conn:
            op = await ops_repo.get_active_operation(conn, MEMORY_INDEX_CONTEXT, record_id)
            if op is None:
                record = await mem_repo.get_context_record(conn, record_id)
                assert record is not None
                queued = await JobQueue().enqueue(
                    conn,
                    owner_id=user,
                    task_type=MEMORY_INDEX_CONTEXT,
                    subject_id=record_id,
                    project_id=record.project_id,
                    admission=False,
                )
                op_id = queued.operation_id
            else:
                op_id = op.id
            claimed = await ops_repo.claim_operation(conn, op_id, 600)
        assert claimed is not None
        return OperationContext(
            operation_id=claimed.id,
            owner_id=claimed.owner_id,
            project_id=claimed.project_id,
            subject_id=claimed.subject_id,
            task_type=claimed.task_type,
            attempt=claimed.attempts,
            max_attempts=claimed.max_attempts,
            fence=claimed.fence,
            expected_version=claimed.expected_version,
        )

    async def index(
        self, user: UUID, record_id: UUID, provider: CountingProvider | None = None
    ) -> IndexOutcome:
        context = await self.claim(user, record_id)
        outcome = await self.indexer(provider).index(context)
        async with user_scope(self.runtime, user) as conn:
            await ops_repo.finish_operation(conn, context.operation_id, context.fence, "succeeded")
        return outcome

    async def visible(
        self, user: UUID, project: UUID, version: int | None = None
    ) -> list[ChunkRow]:
        async with user_scope(self.runtime, user) as conn:
            pinned = (
                version if version is not None else await mem_repo.get_index_version(conn, project)
            )
            return await mem_repo.visible_chunks(conn, project, pinned)

    async def count(self, table: str, project: UUID) -> int:
        async with self.owner.connect() as conn:
            value = await conn.scalar(
                text(f"SELECT count(*) FROM {table} WHERE project_id = :p"),  # noqa: S608 - fixed
                {"p": project},
            )
        return int(value or 0)


@pytest.fixture
def memory(runtime: AsyncEngine, owner: AsyncEngine) -> Memory:
    return Memory(runtime, owner, MemoryWriter(runtime), CountingProvider())


# ---- writes: canonical context first ----------------------------------------------------------


async def test_every_write_path_persists_before_indexing(
    memory: Memory, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    project = await memory.project(alice)
    cases = [
        ("user_prompt", "prompt", None, "approved"),
        ("user_revision", "revision:1", None, "approved"),
        ("user_preference", "preference:style", None, "approved"),
        ("director_plan", "plan", "verifier", "approved"),
        ("director_plan", "plan:draft", None, "draft"),
        ("producer_scene_summary", "scene:1", None, "draft"),
        ("producer_asset_metadata", "asset:keyframe-1", "verifier", "approved"),
        ("verifier_facts", "character:mai", "verifier", "approved"),
        ("verifier_repair_note", "repair:1", None, "draft"),
    ]
    for kind, subject, approver, approval in cases:
        record_id = await memory.write(
            alice, project, kind, subject, f"Nội dung {kind}", approved_by=approver
        )
        record = await memory.writer.get_record(alice, record_id)  # read-your-writes
        assert record.body == f"Nội dung {kind}"
        assert record.index_status == "pending"
        assert record.approval == approval
        assert record.trust == ("user" if kind.startswith("user_") else "agent")
        async with user_scope(memory.runtime, alice) as conn:
            op = await ops_repo.get_active_operation(conn, MEMORY_INDEX_CONTEXT, record_id)
        assert op is not None
        assert op.status == "queued"  # indexing is queued with the write, atomically
    assert await memory.visible(alice, project) == []  # nothing chunked yet
    assert await memory.writer.index_version(alice, project) == 0
    assert memory.provider.calls == 0


async def test_writes_to_missing_deleted_or_foreign_projects_are_refused(
    memory: Memory, two_users: tuple[UUID, UUID]
) -> None:
    alice, bob = two_users
    project = await memory.project(alice)
    for user, target in ((alice, uuid4()), (bob, project)):
        with pytest.raises(NotFoundError):
            await memory.write(user, target, "user_prompt", "prompt", "Ý tưởng")
    with pytest.raises(InvalidContextError):
        await memory.write(alice, project, "user_prompt", "prompt", "token: Bearer abc.def")
    await ProjectService(memory.runtime, None).delete_project(alice, project)
    with pytest.raises(NotFoundError):
        await memory.write(alice, project, "user_prompt", "prompt", "Ý tưởng")


# ---- indexing ---------------------------------------------------------------------------------


async def test_indexing_publishes_the_whole_record_atomically(
    memory: Memory, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    project = await memory.project(alice)
    body = script(5)
    record_id = await memory.write(alice, project, "user_prompt", "prompt", body)
    assert await memory.index(alice, record_id) is IndexOutcome.PUBLISHED
    assert await memory.writer.index_version(alice, project) == 1
    chunks = await memory.visible(alice, project)
    assert [c.scene_label for c in chunks] == [
        f"Cảnh {i}. NỘI - NHÀ MAI - ĐÊM" for i in range(1, 6)
    ]
    for chunk in chunks:
        assert body[chunk.char_start : chunk.char_end] == chunk.body  # exact provenance
        assert (chunk.kind, chunk.trust, chunk.approval) == ("user_prompt", "user", "approved")
        assert chunk.valid_from == 1
    assert await memory.visible(alice, project, version=0) == []
    record = await memory.writer.get_record(alice, record_id)
    assert (record.index_status, record.indexed_version) == ("indexed", 1)
    assert len(memory.provider.texts) == 5


async def test_only_changed_chunks_are_embedded_and_old_versions_stay_pinned(
    memory: Memory, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    project = await memory.project(alice)
    original = script(6)
    first = await memory.write(alice, project, "user_prompt", "prompt", original)
    await memory.index(alice, first)
    assert len(memory.provider.texts) == 6
    memory.provider.texts.clear()

    revised = original.replace("câu thoại số 3.", "câu thoại số 3 (đã sửa).")
    second = await memory.write(alice, project, "user_prompt", "prompt", revised)
    assert await memory.index(alice, second) is IndexOutcome.PUBLISHED
    assert len(memory.provider.texts) == 1  # five unchanged chunks reused from the cache
    assert "đã sửa" in memory.provider.texts[0]

    at_v1 = await memory.visible(alice, project, version=1)
    at_v2 = await memory.visible(alice, project, version=2)
    assert len(at_v1) == len(at_v2) == 6
    assert {c.context_record_id for c in at_v1} == {first}
    assert {c.context_record_id for c in at_v2} == {second}
    assert any("đã sửa" in c.body for c in at_v2)
    assert (await memory.writer.get_record(alice, first)).index_status == "superseded"


async def test_repeated_work_makes_no_provider_call(
    memory: Memory, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    project = await memory.project(alice)
    body = script(3)
    record_id = await memory.write(alice, project, "user_prompt", "prompt", body)
    await memory.index(alice, record_id)
    calls = memory.provider.calls
    # The same write again is the same record: no new version and no new indexing.
    assert await memory.write(alice, project, "user_prompt", "prompt", body) == record_id
    # A duplicate indexing job does nothing.
    assert await memory.index(alice, record_id) is IndexOutcome.ALREADY_DONE
    assert memory.provider.calls == calls
    assert await memory.writer.index_version(alice, project) == 1


async def test_partial_embedding_failure_never_publishes_and_retry_reuses_the_cache(
    memory: Memory, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    project = await memory.project(alice)
    record_id = await memory.write(alice, project, "user_prompt", "prompt", script(100))
    context = await memory.claim(alice, record_id)  # 100 chunks: batches of 64 and 36
    failing = CountingProvider(fail_from_call=1)  # the second batch fails
    with pytest.raises(ConnectionError):
        await memory.indexer(failing).index(context)
    assert await memory.visible(alice, project) == []
    assert await memory.writer.index_version(alice, project) == 0
    assert (await memory.writer.get_record(alice, record_id)).index_status == "indexing"

    retry = CountingProvider()
    assert await memory.indexer(retry).index(context) is IndexOutcome.PUBLISHED
    assert len(retry.texts) == 36  # the first batch came from the cache
    assert len(await memory.visible(alice, project)) == 100


async def test_an_older_version_cannot_publish_over_a_newer_one(
    memory: Memory, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    project = await memory.project(alice)
    old = await memory.write(
        alice, project, "director_plan", "plan", "Kế hoạch cũ", approved_by="verifier"
    )
    new = await memory.write(
        alice, project, "director_plan", "plan", "Kế hoạch mới", approved_by="verifier"
    )
    old_context, new_context = await memory.claim(alice, old), await memory.claim(alice, new)
    assert await memory.indexer().index(new_context) is IndexOutcome.PUBLISHED
    assert await memory.indexer().index(old_context) is IndexOutcome.SUPERSEDED  # late, older
    assert [c.body for c in await memory.visible(alice, project)] == ["Kế hoạch mới"]
    assert await memory.writer.index_version(alice, project) == 1
    assert (await memory.writer.get_record(alice, old)).index_status == "superseded"


async def test_a_draft_never_replaces_approved_canon(
    memory: Memory, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    project = await memory.project(alice)
    approved = await memory.write(
        alice, project, "director_plan", "plan", "Bản đã duyệt", approved_by="verifier"
    )
    await memory.index(alice, approved)
    draft = await memory.write(alice, project, "director_plan", "plan", "Bản nháp")
    await memory.index(alice, draft)
    visible = {(c.body, c.approval) for c in await memory.visible(alice, project)}
    assert visible == {("Bản đã duyệt", "approved"), ("Bản nháp", "draft")}  # both, labelled

    newer = await memory.write(
        alice, project, "director_plan", "plan", "Bản duyệt mới", approved_by="owner"
    )
    await memory.index(alice, newer)
    assert [c.body for c in await memory.visible(alice, project)] == ["Bản duyệt mới"]
    for old in (approved, draft):
        assert (await memory.writer.get_record(alice, old)).index_status == "superseded"


async def test_stale_worker_cannot_stage_or_publish(
    memory: Memory, owner: AsyncEngine, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    project = await memory.project(alice)
    record_id = await memory.write(alice, project, "user_prompt", "prompt", script(2))
    context = await memory.claim(alice, record_id)
    async with owner.begin() as conn:  # another worker re-claimed it: the fence moved on
        await conn.execute(
            text("UPDATE operations SET fence = fence + 1 WHERE id = :id"),
            {"id": context.operation_id},
        )
    assert await memory.indexer().index(context) is IndexOutcome.LEASE_LOST
    assert await memory.visible(alice, project) == []


# ---- deletion ---------------------------------------------------------------------------------


async def test_deletion_during_indexing_publishes_nothing_and_purge_removes_memory(
    memory: Memory, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    project = await memory.project(alice)
    kept = await memory.write(alice, project, "user_prompt", "prompt", script(2))
    await memory.index(alice, kept)
    record_id = await memory.write(alice, project, "director_plan", "plan", script(3))
    context = await memory.claim(alice, record_id)

    async def delete_project() -> None:  # the owner deletes while the provider is working
        await ProjectService(memory.runtime, None).delete_project(alice, project)

    deleting = CountingProvider(before_call=delete_project)
    assert await memory.indexer(deleting).index(context) is IndexOutcome.PROJECT_DELETED
    async with memory.owner.connect() as conn:
        published = await conn.scalar(
            text(
                "SELECT count(*) FROM document_chunks WHERE context_record_id = :r "
                "AND status = 'published'"
            ),
            {"r": record_id},
        )
    assert published == 0

    await MemoryPurger(memory.runtime).purge(alice, project)
    for table in ("context_records", "document_chunks", "chunk_embeddings", "index_versions"):
        assert await memory.count(table, project) == 0, table


async def test_purge_refuses_an_active_project(
    memory: Memory, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    project = await memory.project(alice)
    record_id = await memory.write(alice, project, "user_prompt", "prompt", script(2))
    await memory.index(alice, record_id)
    assert await MemoryPurger(memory.runtime).purge(alice, project) == 0
    assert len(await memory.visible(alice, project)) == 2


# ---- isolation --------------------------------------------------------------------------------


async def test_memory_and_embedding_cache_are_isolated_per_user(
    memory: Memory, two_users: tuple[UUID, UUID]
) -> None:
    alice, bob = two_users
    alice_project = await memory.project(alice)
    body = script(4)
    record_id = await memory.write(alice, alice_project, "user_prompt", "prompt", body)
    await memory.index(alice, record_id)

    with pytest.raises(NotFoundError):
        await memory.writer.get_record(bob, record_id)
    async with user_scope(memory.runtime, bob) as conn:
        assert await mem_repo.visible_chunks(conn, alice_project, 1) == []
        assert await mem_repo.get_index_version(conn, alice_project) == 0
        hashes = [hashlib.sha256(b"x").hexdigest()]
        assert await mem_repo.lookup_embeddings(conn, alice_project, SPEC.model, 64, hashes) == {}

    record = await memory.writer.get_record(alice, record_id)
    with pytest.raises(DBAPIError):  # Bob cannot add rows to Alice's project
        async with user_scope(memory.runtime, bob) as conn:
            await mem_repo.insert_staged_chunks(
                conn,
                owner_id=bob,
                project_id=alice_project,
                record=record,
                chunker_version="x",
                chunks=[StagedChunk(0, "x", 0, 1, 1, None, "0" * 64, uuid4())],
            )

    # Identical text in Bob's own project is embedded for Bob: no cross-user cache hit.
    bob_project = await memory.project(bob)
    bob_record = await memory.write(bob, bob_project, "user_prompt", "prompt", body)
    memory.provider.texts.clear()
    await memory.index(bob, bob_record)
    assert len(memory.provider.texts) == 4


# ---- uploaded scripts and the worker composition ----------------------------------------------


async def test_uploaded_script_becomes_canonical_context_and_is_indexed(
    memory: Memory, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    project = await memory.project(alice)
    body = script(4)
    async with user_scope(memory.runtime, alice) as conn:  # what P02 promotion stores
        asset = await projects_repo.insert_asset(
            conn,
            owner_id=alice,
            project_id=project,
            kind="script_source",
            object_key=f"assets/{uuid4()}",
            filename="kich-ban.txt",
            content_type="text/plain",
            size_bytes=len(body.encode()),
            sha256=hashlib.sha256(body.encode()).hexdigest(),
            width=None,
            height=None,
        )
        document_id = await projects_repo.insert_document(
            conn,
            owner_id=alice,
            project_id=project,
            asset_id=asset.id,
            body=body,
            page_count=None,
            sha256=hashlib.sha256(body.encode()).hexdigest(),
        )
        version = await projects_repo.add_version(conn, alice, project, 1, document_id)
    written = await memory.writer.record_document(alice, project, document_id)
    assert written is not None
    assert (written.created, written.version) == (True, version)
    again = await memory.writer.record_document(alice, project, document_id)
    assert again is not None
    assert (again.record_id, again.created) == (written.record_id, False)  # idempotent

    record = await memory.writer.get_record(alice, written.record_id)
    assert (record.kind, record.subject_key, record.document_id) == (
        "user_upload",
        "script",
        document_id,
    )
    assert record.body is None  # referenced, not copied
    assert await memory.index(alice, written.record_id) is IndexOutcome.PUBLISHED
    chunks = await memory.visible(alice, project)
    assert [c.scene_label for c in chunks] == [
        f"Cảnh {i}. NỘI - NHÀ MAI - ĐÊM" for i in range(1, 5)
    ]
    assert all(body[c.char_start : c.char_end] == c.body for c in chunks)


async def test_worker_task_indexes_through_its_operation(
    memory: Memory, settings: Settings, two_users: tuple[UUID, UUID]
) -> None:
    from phimai_worker.tasks.memory import _index

    alice, _ = two_users
    project = await memory.project(alice)
    record_id = await memory.write(alice, project, "user_prompt", "prompt", script(3))
    async with user_scope(memory.runtime, alice) as conn:
        op = await ops_repo.get_active_operation(conn, MEMORY_INDEX_CONTEXT, record_id)
    assert op is not None
    envelope = TaskEnvelope(
        task_type=MEMORY_INDEX_CONTEXT,
        operation_id=op.id,
        job_id=record_id,
        tenant_id=alice,
        project_id=project,
    )
    assert await _index(settings, envelope) is RunOutcome.SUCCEEDED
    assert (await memory.writer.get_record(alice, record_id)).index_status == "indexed"
    assert await _index(settings, envelope) is RunOutcome.SKIPPED  # duplicate delivery
    assert len(await memory.visible(alice, project)) == 3
