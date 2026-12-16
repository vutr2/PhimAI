"""P05 on real PostgreSQL and the real cache Redis: scoped, pinned, token-bounded retrieval.

The deterministic mock embedder (meaningless vectors) is used here: these tests prove scope,
versioning, caching and races, not semantic quality (see tests marked ``model`` for that).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from uuid import UUID

import pytest
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from phimai.caching.client import create_cache_client
from phimai.caching.secure import CacheKeyFactory, SecureCache
from phimai.core.config import Settings
from phimai.core.errors import NotFoundError
from phimai.execution.jobs import JobQueue, OperationContext
from phimai.execution.task_names import MEMORY_INDEX_CONTEXT
from phimai.memory.indexer import ContextIndexer, IndexOutcome
from phimai.memory.reader import (
    CACHE_SCHEMA,
    QUERY_VECTOR_SCHEMA,
    ContextBundle,
    IndexVersionUnavailableError,
    MemoryReader,
    RetrievalQuery,
    _CachedQueryVector,
    _CachedRanking,
)
from phimai.memory.schemas import ContextWrite
from phimai.memory.writer import MemoryWriter
from phimai.persistence import memory as mem_repo
from phimai.persistence import operations as ops_repo
from phimai.persistence.rls import user_scope
from phimai.projects.service import ProjectService
from phimai.providers.contracts import (
    EmbeddingRequest,
    EmbeddingResponse,
    RerankRequest,
    RerankResponse,
)
from phimai.providers.local import EmbedderUnavailableError
from phimai.providers.mock import MockEmbeddingProvider, MockReranker
from phimai.rag.chunker import ChunkingPolicy
from phimai.rag.embedding import ChunkEmbedder, EmbeddingSpec
from phimai.rag.rerank import ChunkReranker
from phimai.security.gateway import ZeroCostGate
from phimai_worker.tasks.memory import memory_reader

pytestmark = pytest.mark.integration

SPEC = EmbeddingSpec("mock-embed-v1", 64)
SMALL = ChunkingPolicy(target_tokens=60, max_tokens=90, overlap_tokens=10)


def script(scenes: int, tag: str = "") -> str:
    return "\n\n".join(
        f"Cảnh {i}. NỘI - NHÀ MAI - ĐÊM\nMai kể chuyện số {i}{tag} bên ánh đèn dầu."
        for i in range(1, scenes + 1)
    )


@dataclass
class CountingEmbedder:
    name: str = "mock"
    inner: MockEmbeddingProvider = field(default_factory=MockEmbeddingProvider)
    calls: int = 0

    async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse:
        self.calls += 1
        return await self.inner.embed(request)


@dataclass
class World:
    runtime: AsyncEngine
    writer: MemoryWriter
    provider: CountingEmbedder

    @property
    def embedder(self) -> ChunkEmbedder:
        return ChunkEmbedder(self.provider, ZeroCostGate(), SPEC)

    def reader(
        self, cache: SecureCache | None = None, reranker: ChunkReranker | None = None
    ) -> MemoryReader:
        # Most tests measure the stages before rerank; the rerank tests pass one explicitly.
        return MemoryReader(self.runtime, embedder=self.embedder, reranker=reranker, cache=cache)

    async def project(self, user: UUID) -> UUID:
        return (await ProjectService(self.runtime, None).create_project(user, "Tìm kiếm")).id

    async def write(self, user: UUID, project: UUID, subject: str, body: str, **kw: object) -> UUID:
        data = {"kind": "user_prompt", "subject_key": subject, "body": body, **kw}
        return (await self.writer.write(user, project, ContextWrite.model_validate(data))).record_id

    async def index(self, user: UUID, record_id: UUID) -> IndexOutcome:
        async with user_scope(self.runtime, user) as conn:
            op = await ops_repo.get_active_operation(conn, MEMORY_INDEX_CONTEXT, record_id)
            if op is None:
                record = await mem_repo.get_context_record(conn, record_id)
                assert record is not None
                op_id = (
                    await JobQueue().enqueue(
                        conn,
                        owner_id=user,
                        task_type=MEMORY_INDEX_CONTEXT,
                        subject_id=record_id,
                        project_id=record.project_id,
                        admission=False,
                    )
                ).operation_id
            else:
                op_id = op.id
            claimed = await ops_repo.claim_operation(conn, op_id, 600)
        assert claimed is not None
        context = OperationContext(
            operation_id=claimed.id, owner_id=user, project_id=claimed.project_id,
            subject_id=record_id, task_type=claimed.task_type, attempt=claimed.attempts,
            max_attempts=claimed.max_attempts, fence=claimed.fence, expected_version=None,
        )  # fmt: skip
        outcome = await ContextIndexer(self.runtime, self.embedder, SMALL).index(context)
        async with user_scope(self.runtime, user) as conn:
            await ops_repo.finish_operation(conn, claimed.id, claimed.fence, "succeeded")
        return outcome

    async def indexed(
        self, user: UUID, project: UUID, subject: str, body: str, **kw: object
    ) -> UUID:
        record_id = await self.write(user, project, subject, body, **kw)
        assert await self.index(user, record_id) is IndexOutcome.PUBLISHED
        return record_id


@pytest.fixture
def world(runtime: AsyncEngine) -> World:
    return World(runtime, MemoryWriter(runtime), CountingEmbedder())


@pytest.fixture
async def redis(settings: Settings) -> AsyncIterator[Redis]:
    client = create_cache_client(settings)
    yield client
    await client.aclose()


@pytest.fixture
def cache(redis: Redis, settings: Settings) -> SecureCache:
    assert settings.cache_hmac_key is not None, "PHIMAI_CACHE_HMAC_KEY missing (make env)"
    return SecureCache(redis, CacheKeyFactory(settings.cache_hmac_key.get_secret_value()))


# ---- scope and versions -----------------------------------------------------------------------


async def test_scope_filters_apply_before_search_and_identical_queries_never_leak(
    world: World, cache: SecureCache, two_users: tuple[UUID, UUID]
) -> None:
    alice, bob = two_users
    alice_project, bob_project = await world.project(alice), await world.project(bob)
    await world.indexed(alice, alice_project, "prompt", script(4, " của Alice"))
    await world.indexed(bob, bob_project, "prompt", script(4, " của Bob"))
    query = RetrievalQuery(text="Mai kể chuyện bên ánh đèn dầu")
    reader = world.reader(cache)

    alice_bundle = await reader.retrieve(alice, alice_project, query)
    bob_bundle = await reader.retrieve(bob, bob_project, query)  # same text, after Alice's
    assert alice_bundle.items
    assert bob_bundle.items
    assert all("Alice" in item.text for item in alice_bundle.items)
    assert all("Bob" in item.text for item in bob_bundle.items)
    assert not bob_bundle.cache_hit  # Alice's cached ranking is never Bob's
    for user, project in ((bob, alice_project), (alice, bob_project)):
        with pytest.raises(NotFoundError):
            await reader.retrieve(user, project, query)


async def test_drafts_are_excluded_unless_asked_and_always_labelled(
    world: World, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    project = await world.project(alice)
    await world.indexed(alice, project, "plan", "Kế hoạch đã duyệt: Mai ở Hà Nội.",
                        kind="director_plan", approved_by="verifier")  # fmt: skip
    await world.indexed(alice, project, "plan:draft", "Bản nháp: Mai ở Sài Gòn.",
                        kind="director_plan")  # fmt: skip
    reader = world.reader()
    canon = await reader.retrieve(alice, project, RetrievalQuery(text="Mai ở đâu"))
    assert {item.approval for item in canon.items} == {"approved"}
    both = await reader.retrieve(
        alice, project, RetrievalQuery(text="Mai ở đâu", include_drafts=True)
    )
    assert {item.approval for item in both.items} == {"approved", "draft"}


async def test_pinned_versions_and_unavailable_versions(
    world: World, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    project = await world.project(alice)
    await world.indexed(alice, project, "prompt", "Phiên bản một: Mai trồng hoa hồng.")
    await world.indexed(alice, project, "prompt", "Phiên bản hai: Mai trồng hoa cúc.")
    reader = world.reader()
    old = await reader.retrieve(
        alice, project, RetrievalQuery(text="Mai trồng hoa", index_version=1)
    )
    new = await reader.retrieve(alice, project, RetrievalQuery(text="Mai trồng hoa"))
    assert (old.index_version, [i.text for i in old.items]) == (
        1,
        ["Phiên bản một: Mai trồng hoa hồng."],
    )
    assert (new.index_version, [i.text for i in new.items]) == (
        2,
        ["Phiên bản hai: Mai trồng hoa cúc."],
    )
    with pytest.raises(IndexVersionUnavailableError):
        await reader.retrieve(alice, project, RetrievalQuery(text="Mai", index_version=99))


async def test_token_budget_caps_the_context(world: World, two_users: tuple[UUID, UUID]) -> None:
    alice, _ = two_users
    project = await world.project(alice)
    await world.indexed(alice, project, "prompt", script(30))
    bundle = await world.reader().retrieve(
        alice, project, RetrievalQuery(text="Mai kể chuyện đèn dầu", token_budget=120)
    )
    assert 0 < bundle.token_count <= 120
    assert bundle.truncated
    assert sum(item.token_count for item in bundle.items) == bundle.token_count


async def test_structured_facts_come_first_exactly_and_before_indexing(
    world: World, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    project = await world.project(alice)
    await world.indexed(alice, project, "prompt", script(3))
    facts = [{"subject": "character:mai", "attribute": "hair", "value": "tóc ngắn"}]
    await world.writer.write(alice, project, ContextWrite.model_validate(
        {"kind": "verifier_facts", "subject_key": "character:mai", "facts": facts,
         "approved_by": "verifier"}))  # fmt: skip
    newer = [{"subject": "character:mai", "attribute": "hair", "value": "tóc dài"}]
    await world.writer.write(alice, project, ContextWrite.model_validate(
        {"kind": "verifier_facts", "subject_key": "character:mai", "facts": newer,
         "approved_by": "verifier"}))  # fmt: skip
    await world.writer.write(
        alice,
        project,
        ContextWrite.model_validate(
            {
                "kind": "verifier_facts",
                "subject_key": "character:mai",
                "facts": [{"subject": "character:mai", "attribute": "hair", "value": "tóc xanh"}],
            }
        ),
    )  # draft
    bundle = await world.reader().retrieve(
        alice, project, RetrievalQuery(text="Mai trông thế nào", subjects=("character:mai",))
    )
    first = bundle.items[0]
    assert (first.source, first.subject_key, first.approval) == (
        "fact",
        "character:mai",
        "approved",
    )
    assert first.text == "character:mai | hair: tóc dài"  # latest approved, not indexed, no draft
    assert bundle.methods[0] == "facts"


# ---- cache ------------------------------------------------------------------------------------


async def test_cache_hits_and_stale_or_poisoned_entries_are_rejected(
    world: World, cache: SecureCache, two_users: tuple[UUID, UUID]
) -> None:
    alice, bob = two_users
    project = await world.project(alice)
    other = await world.project(bob)
    await world.indexed(alice, project, "prompt", script(5))
    await world.indexed(bob, other, "prompt", script(5, " bí mật"))
    reader = world.reader(cache)
    query = RetrievalQuery(text="Mai kể chuyện đèn dầu")
    first = await reader.retrieve(alice, project, query)
    second = await reader.retrieve(alice, project, query)
    assert (first.cache_hit, second.cache_hit) == (False, True)
    assert [i.chunk_id for i in first.items] == [i.chunk_id for i in second.items]

    # A forged entry (Bob's chunk ids under Alice's key) is re-read through RLS and rejected.
    bob_chunks = await world.reader().retrieve(bob, other, query)
    key = reader._cache_key(cache, alice, project, 1, query)
    forged = _CachedRanking(
        schema_version=CACHE_SCHEMA, owner_id=alice, project_id=project, index_version=1,
        chunk_ids=tuple(i.chunk_id for i in bob_chunks.items if i.chunk_id),
        scores=tuple(1.0 for i in bob_chunks.items if i.chunk_id), methods=("vector",),
    )  # fmt: skip
    await cache.set(key, forged, 60)
    rejected = cache.stats.rejected
    third = await reader.retrieve(alice, project, query)
    assert not third.cache_hit
    assert cache.stats.rejected == rejected + 1
    assert all("bí mật" not in item.text for item in third.items)

    # Undecodable bytes are a miss, deleted, never a result.
    await cache.client.set(key, b"\x80not json", ex=60)  # type: ignore[union-attr]
    fourth = await reader.retrieve(alice, project, query)
    assert not fourth.cache_hit
    assert [i.chunk_id for i in fourth.items] == [i.chunk_id for i in first.items]

    # A new index version is a different key: the old ranking can never be served for it.
    await world.indexed(alice, project, "prompt:extra", "Cảnh 99. Mai đi chợ.")
    fifth = await reader.retrieve(alice, project, query)
    assert (fifth.cache_hit, fifth.index_version) == (False, 2)


async def test_query_embeddings_are_reused_across_versions_and_scoped_to_the_project(
    world: World, cache: SecureCache, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    project = await world.project(alice)
    other = await world.project(alice)
    await world.indexed(alice, project, "prompt", script(3))
    await world.indexed(alice, other, "prompt", script(3))
    reader = world.reader(cache)
    query = RetrievalQuery(text="Mai kể chuyện số 2")
    world.provider.calls = 0
    first = await reader.retrieve(alice, project, query)
    assert world.provider.calls == 1
    await world.indexed(alice, project, "prompt:extra", "Cảnh 9. Mai đi chợ.")
    world.provider.calls = 0
    second = await reader.retrieve(alice, project, query)
    assert (second.cache_hit, second.index_version) == (False, first.index_version + 1)
    assert world.provider.calls == 0  # re-ranked for the new version without re-embedding
    await reader.retrieve(alice, other, query)
    assert world.provider.calls == 1  # another project never shares the query's embedding


async def test_a_malformed_cached_query_embedding_is_rejected_and_recomputed(
    world: World, cache: SecureCache, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    project = await world.project(alice)
    await world.indexed(alice, project, "prompt", script(3))
    query = RetrievalQuery(text="Mai kể chuyện số 3")
    expected = await world.reader().retrieve(alice, project, query)  # uncached reference
    key = cache.keys.key(
        "query_embedding",
        {"owner": str(alice), "project": str(project)},
        {"schema": QUERY_VECTOR_SCHEMA, "model": SPEC.model, "dimensions": SPEC.dimensions,
         "text": query.text},
    )  # fmt: skip
    short = _CachedQueryVector(
        schema_version=QUERY_VECTOR_SCHEMA, owner_id=alice, project_id=project,
        model=SPEC.model, dimensions=SPEC.dimensions, vector=(1.0,) * (SPEC.dimensions - 1),
    )  # fmt: skip
    await cache.set(key, short, 60)
    rejected, world.provider.calls = cache.stats.rejected, 0
    bundle = await world.reader(cache).retrieve(alice, project, query)
    assert cache.stats.rejected == rejected + 1
    assert world.provider.calls == 1
    assert [i.chunk_id for i in bundle.items] == [i.chunk_id for i in expected.items]


async def test_single_flight_locks_expire_and_only_their_holder_releases_them(
    cache: SecureCache, redis: Redis, run_id: str
) -> None:
    key = cache.keys.key("test", {"run": run_id}, {"case": "lock"})
    lock_key = f"{key}:lock"
    first = await cache.lock(key, 30_000)
    assert first is not None
    assert await cache.lock(key, 30_000) is None  # held: no second holder
    assert 0 < await redis.pttl(lock_key) <= 30_000  # a lease always expires
    await redis.delete(lock_key)  # what expiry does
    second = await cache.lock(key, 30_000)
    assert second is not None
    await cache.unlock(key, first)  # the expired holder cannot release the new lease
    assert await redis.get(lock_key) == second.encode()
    await cache.unlock(key, second)
    assert await redis.get(lock_key) is None


async def test_a_lock_holder_rechecks_the_cache_before_computing(
    world: World,
    cache: SecureCache,
    two_users: tuple[UUID, UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    alice, _ = two_users
    project = await world.project(alice)
    await world.indexed(alice, project, "prompt", script(4))
    rival, late = world.reader(cache), world.reader(cache)
    query = RetrievalQuery(text="Mai kể chuyện số 1")
    real_lock, raced = cache.lock, False

    async def lock_after_a_rival_finished(key: str, ttl_ms: int) -> str | None:
        nonlocal raced
        if not raced:  # between our cache miss and our lock, a rival computes and stores it
            raced = True
            assert not (await rival.retrieve(alice, project, query)).cache_hit
        return await real_lock(key, ttl_ms)

    monkeypatch.setattr(cache, "lock", lock_after_a_rival_finished)
    bundle = await late.retrieve(alice, project, query)
    assert raced
    assert bundle.cache_hit


async def test_cache_outage_falls_back_to_uncached_search(
    world: World, settings: Settings, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    project = await world.project(alice)
    await world.indexed(alice, project, "prompt", script(3))
    dead = Redis(host="127.0.0.1", port=1, socket_connect_timeout=0.2, socket_timeout=0.2)
    assert settings.cache_hmac_key is not None
    cache = SecureCache(dead, CacheKeyFactory(settings.cache_hmac_key.get_secret_value()))
    try:
        bundle = await world.reader(cache).retrieve(alice, project, RetrievalQuery(text="Mai"))
    finally:
        await dead.aclose()
    assert bundle.items
    assert cache.stats.errors >= 2


async def test_concurrent_identical_queries_compute_once(
    world: World, cache: SecureCache, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    project = await world.project(alice)
    await world.indexed(alice, project, "prompt", script(4))
    world.provider.calls = 0
    reader = world.reader(cache)
    query = RetrievalQuery(text="Mai kể chuyện số 2")
    bundles = await asyncio.gather(*(reader.retrieve(alice, project, query) for _ in range(5)))
    assert world.provider.calls == 1  # one query embedding: the others waited for the cache
    assert sum(b.cache_hit for b in bundles) == 4
    assert len({tuple(i.chunk_id for i in b.items) for b in bundles}) == 1


async def test_tied_passages_rank_by_position_whatever_the_chunk_ids(
    world: World, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    body = "\n\n".join(
        f"Cảnh {i}. NGOẠI - BẾN SÔNG - NGÀY\nMai ngồi chờ chuyến đò cuối bên bến sông."
        for i in range(1, 6)
    )
    # Lexical only, no rerank: the five identical passages tie.
    reader = MemoryReader(world.runtime, embedder=None, reranker=None)
    query = RetrievalQuery(text="chuyến đò bến sông")
    for _ in range(3):  # every indexing run draws fresh random chunk ids
        project = await world.project(alice)
        await world.indexed(alice, project, "story", body)
        bundle = await reader.retrieve(alice, project, query)
        labels = [(item.scene_label or "").split(".")[0] for item in bundle.items]
        assert labels == [f"Cảnh {i}" for i in range(1, 6)]


async def test_the_worker_builds_a_cached_reader_from_settings(
    world: World, two_users: tuple[UUID, UUID], settings: Settings
) -> None:
    alice, _ = two_users
    project = await world.project(alice)
    await world.indexed(alice, project, "prompt", script(4))
    query = RetrievalQuery(text="Mai kể chuyện số 3")
    async with memory_reader(settings, world.runtime) as reader:
        first = await reader.retrieve(alice, project, query)
        second = await reader.retrieve(alice, project, query)
    assert first.items
    assert not first.cache_hit
    assert second.cache_hit  # the settings' HMAC key and the cache Redis are wired in
    assert [i.chunk_id for i in second.items] == [i.chunk_id for i in first.items]
    assert "vector" in first.methods  # so is the configured embedder
    assert first.methods[-1] == "rerank"  # and rerank, always (owner decision, ADR 0012)


class DownReranker:
    name = "mock"

    async def rerank(self, request: RerankRequest) -> RerankResponse:
        raise EmbedderUnavailableError("embedder request failed: ConnectError")


async def test_rerank_decides_the_final_order_and_its_failure_is_never_hidden(
    world: World, cache: SecureCache, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    project = await world.project(alice)
    await world.indexed(alice, project, "prompt", script(5))
    query = RetrievalQuery(text="chuyện số 4")
    reranked = world.reader(cache, ChunkReranker(MockReranker(), ZeroCostGate(), "mock-rerank-v1"))
    down = world.reader(cache, ChunkReranker(DownReranker(), ZeroCostGate(), "mock-rerank-v1"))

    # No silent fallback to an unreranked ranking, and nothing is cached from the failed attempt.
    with pytest.raises(EmbedderUnavailableError):
        await down.retrieve(alice, project, query)
    bundle = await reranked.retrieve(alice, project, query)
    assert not bundle.cache_hit
    assert bundle.methods == ("lexical", "vector", "rerank")
    assert (bundle.items[0].scene_label or "").startswith("Cảnh 4")  # the only full match
    scores = [item.score or 0.0 for item in bundle.items]
    assert scores == sorted(scores, reverse=True)


# ---- indexing races ---------------------------------------------------------------------------


async def test_retrieval_pinned_during_a_concurrent_publish_stays_consistent(
    world: World, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    project = await world.project(alice)
    await world.indexed(alice, project, "prompt", script(6, " cũ"))
    pending = await world.write(alice, project, "prompt", script(6, " mới"))
    reader = world.reader()
    pinned = RetrievalQuery(text="Mai kể chuyện", index_version=1)

    async def read_pinned() -> list[ContextBundle]:
        return list(
            await asyncio.gather(*(reader.retrieve(alice, project, pinned) for _ in range(5)))
        )

    bundles, outcome = await asyncio.gather(read_pinned(), world.index(alice, pending))
    for bundle in bundles:
        assert bundle.index_version == 1
        assert all(" cũ" in item.text for item in bundle.items)
    assert outcome is IndexOutcome.PUBLISHED
    latest = await reader.retrieve(alice, project, RetrievalQuery(text="Mai kể chuyện"))
    assert latest.index_version == 2
    assert all(" mới" in item.text for item in latest.items)


async def test_wait_for_indexed_gives_read_your_writes(
    world: World, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    project = await world.project(alice)
    record_id = await world.write(alice, project, "prompt", script(2))
    reader = world.reader()
    with pytest.raises(TimeoutError):
        await reader.wait_for_indexed(alice, record_id, timeout_seconds=0.3, poll_seconds=0.05)
    version, outcome = await asyncio.gather(
        reader.wait_for_indexed(alice, record_id, timeout_seconds=10, poll_seconds=0.05),
        world.index(alice, record_id),
    )
    assert (version, outcome) == (1, IndexOutcome.PUBLISHED)
    bundle = await reader.retrieve(
        alice, project, RetrievalQuery(text="Mai", index_version=version)
    )
    assert bundle.items
