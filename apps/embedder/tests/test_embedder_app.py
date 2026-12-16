"""Embedder HTTP contract with fake backends (the real models are exercised by `model` tests)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from phimai_embedder.app import create_app
from phimai_embedder.models import resolve_model_dir


@dataclass
class FakeEmbedder:
    model_id: str = "fake-embed@00000000"
    dimensions: int = 4
    seen: list[list[str]] = field(default_factory=list)

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.seen.append(texts)
        return [[1.0, 0.0, 0.0, 0.0] for _ in texts]


@dataclass
class FakeReranker:
    model_id: str = "fake-rerank@00000000"

    def score(self, query: str, documents: list[str]) -> list[float]:
        return [1.0 if query in d else 0.0 for d in documents]


@pytest.fixture
def client() -> Iterator[TestClient]:
    app = create_app(lambda: (FakeEmbedder(), FakeReranker()), concurrency=1)
    with TestClient(app) as test_client:
        yield test_client


def test_embed_contract(client: TestClient) -> None:
    response = client.post("/v1/embed", json={"texts": ["Cảnh 1", "Cảnh 2"]})
    assert response.status_code == 200
    assert response.json() == {
        "model": "fake-embed@00000000",
        "dimensions": 4,
        "vectors": [[1.0, 0.0, 0.0, 0.0], [1.0, 0.0, 0.0, 0.0]],
    }


def test_rerank_contract(client: TestClient) -> None:
    response = client.post("/v1/rerank", json={"query": "Mai", "documents": ["Mai cười", "Minh"]})
    assert response.json() == {"model": "fake-rerank@00000000", "scores": [1.0, 0.0]}


@pytest.mark.parametrize(
    "body",
    [
        {"texts": []},
        {"texts": ["x"] * 65},
        {"texts": ["   "]},
        {"texts": ["x" * 32_001]},
        {"texts": ["x"], "model": "other"},
    ],
)
def test_embed_limits(client: TestClient, body: dict[str, object]) -> None:
    response = client.post("/v1/embed", json=body)
    assert response.status_code == 422
    assert "x" * 50 not in response.text  # input is never echoed


def test_readiness_and_no_docs(client: TestClient) -> None:
    assert client.get("/readyz").json() == {"status": "ready"}
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_model_dir_refuses_pickle_and_escaping_links(tmp_path: Path) -> None:
    revision = tmp_path / "bge-m3" / "abcdef0123456789"
    revision.mkdir(parents=True)
    (revision / "model.safetensors").write_bytes(b"x")
    (tmp_path / "bge-m3" / "current").symlink_to("abcdef0123456789")
    path, model_id = resolve_model_dir(tmp_path, "bge-m3")
    assert (path, model_id) == (revision.resolve(), "bge-m3@abcdef01")

    (revision / "pytorch_model.bin").write_bytes(b"pickle")
    with pytest.raises(RuntimeError, match="pickle"):
        resolve_model_dir(tmp_path, "bge-m3")

    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (tmp_path / "bge-m3" / "current").unlink()
    (tmp_path / "bge-m3" / "current").symlink_to(outside)
    with pytest.raises(RuntimeError, match="inside"):
        resolve_model_dir(tmp_path, "bge-m3")
