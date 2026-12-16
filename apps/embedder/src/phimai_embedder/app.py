"""HTTP API of the embedder: internal network only, no authentication of its own (ADR 0012).

POST /v1/embed   {"texts": [...]}                     -> {"model", "dimensions", "vectors"}
POST /v1/rerank  {"query": ..., "documents": [...]}   -> {"model", "scores"}
GET  /healthz (process up), /readyz (models loaded)

Inference is CPU-bound and runs in a worker thread behind a semaphore, so the event loop stays
responsive and memory stays bounded. Request bodies are size-limited; input text is never logged
or echoed in errors.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from phimai_embedder.models import (
    CrossEncoderReranker,
    EmbeddingBackend,
    RerankBackend,
    SentenceTransformerEmbedder,
)

logger = logging.getLogger("phimai_embedder")

MAX_TEXTS = 64
MAX_TEXT_CHARS = 32_000
MAX_DOCUMENTS = 100


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EmbedRequest(_Strict):
    texts: list[str] = Field(min_length=1, max_length=MAX_TEXTS)

    def check(self) -> None:
        if any(not t.strip() or len(t) > MAX_TEXT_CHARS for t in self.texts):
            raise HTTPException(422, "each text must be non-empty and at most 32000 characters")


class EmbedResponse(_Strict):
    model: str
    dimensions: int
    vectors: list[list[float]]


class RerankRequest(_Strict):
    query: str = Field(min_length=1, max_length=4_000)
    documents: list[str] = Field(min_length=1, max_length=MAX_DOCUMENTS)

    def check(self) -> None:
        if any(not d.strip() or len(d) > MAX_TEXT_CHARS for d in self.documents):
            raise HTTPException(422, "each document must be non-empty and at most 32000 characters")


class RerankResponse(_Strict):
    model: str
    scores: list[float]


Loader = Callable[[], tuple[EmbeddingBackend, RerankBackend | None]]


def default_loader() -> tuple[EmbeddingBackend, RerankBackend | None]:
    root = Path(os.environ.get("EMBEDDER_MODEL_DIR", "/models"))
    batch = int(os.environ.get("EMBEDDER_BATCH_SIZE", "8"))
    embedder = SentenceTransformerEmbedder.load(
        root,
        os.environ.get("EMBEDDER_EMBED_MODEL", "bge-m3"),
        int(os.environ.get("EMBEDDER_MAX_SEQ_LENGTH", "2048")),
        batch,
    )
    rerank_name = os.environ.get("EMBEDDER_RERANK_MODEL", "bge-reranker-v2-m3")
    reranker = (
        CrossEncoderReranker.load(
            root, rerank_name, int(os.environ.get("EMBEDDER_RERANK_MAX_LENGTH", "1024")), batch
        )
        if rerank_name
        else None
    )
    return embedder, reranker


def create_app(loader: Loader = default_loader, concurrency: int | None = None) -> FastAPI:
    limit = concurrency or int(os.environ.get("EMBEDDER_CONCURRENCY", "1"))
    state: dict[str, object] = {}

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        embedder, reranker = await run_in_threadpool(loader)
        state["embedder"], state["reranker"] = embedder, reranker
        state["gate"] = asyncio.Semaphore(limit)
        logger.info(
            "models loaded: %s %s", embedder.model_id, reranker.model_id if reranker else "-"
        )
        yield

    app = FastAPI(
        title="PhimAI embedder", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan
    )

    @app.exception_handler(RequestValidationError)
    async def _invalid(_: object, exc: RequestValidationError) -> JSONResponse:
        fields = sorted({".".join(str(p) for p in e.get("loc", ())) for e in exc.errors()})
        return JSONResponse({"detail": "invalid request: " + ", ".join(fields)}, status_code=422)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz() -> JSONResponse:
        ready = "embedder" in state
        return JSONResponse({"status": "ready" if ready else "loading"}, 200 if ready else 503)

    @app.post("/v1/embed", response_model=EmbedResponse)
    async def embed(request: EmbedRequest) -> EmbedResponse:
        request.check()
        embedder: EmbeddingBackend = state["embedder"]  # type: ignore[assignment]
        async with state["gate"]:  # type: ignore[attr-defined]
            vectors = await run_in_threadpool(embedder.embed, request.texts)
        return EmbedResponse(
            model=embedder.model_id, dimensions=embedder.dimensions, vectors=vectors
        )

    @app.post("/v1/rerank", response_model=RerankResponse)
    async def rerank(request: RerankRequest) -> RerankResponse:
        request.check()
        reranker = state.get("reranker")
        if reranker is None:
            raise HTTPException(503, "reranker not loaded")
        async with state["gate"]:  # type: ignore[attr-defined]
            scores = await run_in_threadpool(reranker.score, request.query, request.documents)  # type: ignore[attr-defined]
        return RerankResponse(model=reranker.model_id, scores=scores)  # type: ignore[attr-defined]

    return app
