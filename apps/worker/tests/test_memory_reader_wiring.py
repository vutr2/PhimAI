"""The worker builds MemoryReader from settings in one place (P05, ADR 0012)."""

from __future__ import annotations

from typing import Any, cast

import pytest
from pydantic import SecretStr

from phimai.caching.secure import SecureCache
from phimai.core.config import EmbeddingBackend, Environment, RerankBackend, Settings
from phimai.providers.local import LocalReranker
from phimai.providers.mock import MockReranker
from phimai.rag.embedding import EmbeddingSpec
from phimai_worker.tasks import memory as memory_tasks

BASE: dict[str, Any] = {
    "env": Environment.TEST,
    "database_url": SecretStr("postgresql+psycopg://t:t@127.0.0.1:5432/t"),
    "redis_cache_url": SecretStr("redis://127.0.0.1:6379/0"),
    "redis_broker_url": SecretStr("redis://:brokerpw@127.0.0.1:6380/0"),
}
LOCAL_MODELS: dict[str, Any] = {
    "embedding_backend": EmbeddingBackend.LOCAL,
    "embedder_url": "http://embedder:8080",
    "embedding_model": "bge-m3@9a0624b8",
    "embedding_dimensions": 1024,
    "rerank_backend": RerankBackend.LOCAL,
    "rerank_model": "bge-reranker-v2-m3@953dc6f6",
}
ENGINE = cast(Any, None)  # the reader touches the database only when it retrieves


class FakeCacheClient:
    def __init__(self) -> None:
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True


@pytest.fixture
def clients(monkeypatch: pytest.MonkeyPatch) -> list[FakeCacheClient]:
    created: list[FakeCacheClient] = []

    def create(_: Settings) -> FakeCacheClient:
        created.append(FakeCacheClient())
        return created[-1]

    monkeypatch.setattr(memory_tasks, "create_cache_client", create)
    return created


async def test_settings_drive_the_reader_rerank_is_on_and_no_key_means_no_cache(
    clients: list[FakeCacheClient],
) -> None:
    settings = Settings(
        **BASE,
        retrieval_candidates=12,
        retrieval_token_budget=900,
        retrieval_cache_ttl_seconds=60,
    )
    async with memory_tasks.memory_reader(settings, ENGINE) as reader:
        assert reader._cache is None  # never an unkeyed cache
        assert reader._reranker is not None  # rerank is always on (owner decision, ADR 0012)
        assert reader._reranker.model == "mock-rerank-v1"
        assert isinstance(reader._reranker._provider, MockReranker)
        assert reader._embedder is not None
        assert reader._embedder.spec == EmbeddingSpec("mock-embed-v1", 256)
        assert (reader._candidates, reader._default_budget, reader._cache_ttl) == (12, 900, 60)
    assert clients == []


async def test_local_models_and_a_keyed_cache_are_wired_and_the_client_closed(
    clients: list[FakeCacheClient],
) -> None:
    settings = Settings(**BASE, **LOCAL_MODELS, cache_hmac_key=SecretStr("k" * 40))
    async with memory_tasks.memory_reader(settings, ENGINE) as reader:
        assert isinstance(reader._cache, SecureCache)
        assert cast(object, reader._cache.client) is clients[0]
        assert reader._embedder is not None
        assert reader._embedder.spec == EmbeddingSpec("bge-m3@9a0624b8", 1024)
        assert reader._reranker is not None
        assert reader._reranker.model == "bge-reranker-v2-m3@953dc6f6"
        assert isinstance(reader._reranker._provider, LocalReranker)
        assert not clients[0].closed
    assert clients[0].closed


async def test_the_cache_client_is_closed_when_the_task_fails(
    clients: list[FakeCacheClient],
) -> None:
    settings = Settings(**BASE, cache_hmac_key=SecretStr("k" * 40))
    with pytest.raises(RuntimeError, match="task failed"):
        async with memory_tasks.memory_reader(settings, ENGINE):
            raise RuntimeError("task failed")
    assert len(clients) == 1
    assert clients[0].closed
