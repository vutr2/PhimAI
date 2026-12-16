"""Model loading. Safetensors only, local files only, no remote code.

Each model directory is installed by ``scripts/prepare_models.py`` as
``<models>/<name>/<revision>/`` with a ``current`` link; the model id reported to clients is
``<name>@<revision[:8]>``, so a changed revision changes every cache key that depends on it.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

FORBIDDEN = (".bin", ".pt", ".pth", ".pkl", ".pickle", ".ckpt")


class EmbeddingBackend(Protocol):
    model_id: str
    dimensions: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class RerankBackend(Protocol):
    model_id: str

    def score(self, query: str, documents: list[str]) -> list[float]: ...


def resolve_model_dir(root: Path, name: str) -> tuple[Path, str]:
    """The installed revision directory and its client-facing model id."""
    current = (root / name / "current").resolve(strict=True)
    if current.parent != (root / name).resolve():
        raise RuntimeError(f"{name}: 'current' must point inside the model directory")
    pickles = [p.name for p in current.rglob("*") if p.suffix in FORBIDDEN]
    if pickles:
        raise RuntimeError(f"{name}: pickle files present, refusing to load: {pickles}")
    if not (current / "model.safetensors").is_file():
        raise RuntimeError(f"{name}: model.safetensors missing")
    return current, f"{name}@{current.name[:8]}"


def _offline() -> None:
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"


@dataclass
class SentenceTransformerEmbedder:
    """BGE-M3 dense embeddings: CLS pooling and L2 normalisation (from the model's config)."""

    model_id: str
    dimensions: int
    _model: Any
    _batch_size: int

    @classmethod
    def load(
        cls, root: Path, name: str, max_seq_length: int, batch_size: int
    ) -> SentenceTransformerEmbedder:
        _offline()
        from sentence_transformers import SentenceTransformer

        path, model_id = resolve_model_dir(root, name)
        model = SentenceTransformer(
            str(path),
            device="cpu",
            local_files_only=True,
            trust_remote_code=False,
            model_kwargs={"use_safetensors": True},
        )
        model.max_seq_length = max_seq_length
        dimensions = int(model.get_embedding_dimension() or 0)
        return cls(model_id, dimensions, model, batch_size)

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = self._model.encode(
            texts,
            batch_size=self._batch_size,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        return [[float(v) for v in row] for row in vectors]


@dataclass
class CrossEncoderReranker:
    model_id: str
    _model: Any
    _batch_size: int

    @classmethod
    def load(cls, root: Path, name: str, max_length: int, batch_size: int) -> CrossEncoderReranker:
        _offline()
        from sentence_transformers import CrossEncoder

        path, model_id = resolve_model_dir(root, name)
        model = CrossEncoder(
            str(path),
            device="cpu",
            max_length=max_length,
            local_files_only=True,
            trust_remote_code=False,
            model_kwargs={"use_safetensors": True},
        )
        return cls(model_id, model, batch_size)

    def score(self, query: str, documents: list[str]) -> list[float]:
        # sentence-transformers applies the model's activation (sigmoid for a one-label
        # reranker) itself: the scores are already relevance probabilities. Applying sigmoid
        # again squashed every score towards 0.5 (found in the P05 smoke test).
        scores = self._model.predict(
            [(query, doc) for doc in documents],
            batch_size=self._batch_size,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        values = [float(x) for x in scores]
        if not all(math.isfinite(v) and 0.0 <= v <= 1.0 for v in values):
            raise RuntimeError("reranker returned scores outside [0, 1]")
        return values
