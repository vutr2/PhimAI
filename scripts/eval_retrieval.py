"""Smoke evaluation of Vietnamese retrieval with the self-hosted models (P05, ADR 0012).

    set -a; . ./.env; set +a
    uv run python scripts/eval_retrieval.py

Needs the compose Postgres and the embedder (COMPOSE_PROFILES=embedder) on PHIMAI_EMBEDDER_URL.
Creates a throwaway user and project, indexes a 16-scene Vietnamese story through the real
pipeline (MemoryWriter, ContextIndexer, BGE-M3), asks 16 questions and reports, per method,
hit@1, hit@3 and MRR of the expected scene, plus latencies. Deletes its data at the end.

This is a small hand-written set: a smoke test that catches gross failures, not a benchmark.
Most questions are paraphrases sharing few words with their scene; a few name people or places.
"""

from __future__ import annotations

import asyncio
import os
import secrets
import statistics
import sys
import time
from collections.abc import Awaitable, Callable
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from phimai.core.config import get_settings
from phimai.execution.jobs import JobQueue, OperationContext
from phimai.execution.task_names import MEMORY_INDEX_CONTEXT
from phimai.memory.indexer import ContextIndexer
from phimai.memory.reader import MemoryReader, RetrievalQuery
from phimai.memory.schemas import ContextWrite
from phimai.memory.writer import MemoryWriter
from phimai.persistence import memory as mem_repo
from phimai.persistence import operations as ops_repo
from phimai.persistence import retrieval as retrieval_repo
from phimai.persistence.database import create_async_db_engine
from phimai.persistence.rls import user_scope
from phimai.persistence.users import PostgresUserDirectory
from phimai.projects.service import ProjectService
from phimai.providers.local import LocalEmbeddingProvider, LocalReranker
from phimai.rag.embedding import ChunkEmbedder, EmbeddingSpec
from phimai.rag.rerank import ChunkReranker
from phimai.rag.search import query_terms, tsquery_text
from phimai.security.gateway import ZeroCostGate

SCENES = [
    "Mai đứng ở hiên nhà, nắm tay Minh và hứa sẽ đợi anh trở về dù bao lâu đi nữa.",
    "Minh xách chiếc va li cũ lên chuyến tàu đêm vào Sài Gòn, không dám ngoái lại nhìn.",
    "Bà nội sốt cao suốt ba ngày, cả nhà phải đưa bà vào bệnh viện huyện lúc nửa đêm.",
    "Ở xưởng may, Mai bị quản đốc mắng vì làm hỏng một lô áo, cô cắn môi không khóc.",
    "Minh tìm được việc phụ hồ ở công trường, tối về ngủ chung phòng trọ với năm người.",
    "Lá thư đầu tiên của Minh đến tay Mai, trong đó kẹp một tấm ảnh chụp ở bến Nhà Rồng.",
    "Mùa lũ năm ấy nước ngập đến ngực, Mai bơi xuồng chở hàng xóm lên đê.",
    "Ông Tư bán cho Mai chiếc máy may cũ với giá rẻ, chỉ xin cô may giùm bộ đồ cúng giỗ.",
    "Minh bị ngã từ giàn giáo, gãy chân, nằm một mình trong bệnh xá không người thăm.",
    "Tết đến, Mai làm bánh tét cho cả xóm, để dành một đòn gửi vào Nam cho Minh.",
    "Hai năm không có thư, người làng xì xào rằng Minh đã lấy vợ ở thành phố.",
    "Mai mở tiệm may nhỏ ở đầu chợ, khách đến đông vì cô may khéo và lấy công rẻ.",
    "Một người lạ ghé tiệm, đưa Mai chiếc khăn tay thêu chữ M mà cô từng tặng Minh.",
    "Minh trở về làng trên chiếc xe khách cuối ngày, gầy sạm và chống nạng.",
    "Mai và Minh ngồi bên bờ sông, im lặng rất lâu, rồi cô bật cười như ngày xưa.",
    "Đám cưới đơn sơ ở sân nhà, bà nội đã khỏe, ngồi têm trầu cho khách.",
]
QUERIES = [  # (question, expected scene number, kind)
    ("Mai đã thề điều gì với người yêu trước khi chia tay?", 1, "paraphrase"),
    ("Người con trai rời quê bằng phương tiện gì?", 2, "paraphrase"),
    ("Ai trong gia đình bị ốm nặng phải nhập viện?", 3, "paraphrase"),
    ("Cô gái bị cấp trên khiển trách ở nơi làm việc", 4, "paraphrase"),
    ("Anh ấy làm nghề gì để kiếm sống ở thành phố?", 5, "paraphrase"),
    ("Bức ảnh gửi kèm thư chụp ở đâu?", 6, "paraphrase"),
    ("Thiên tai khiến làng bị ngập, cô ấy cứu người thế nào?", 7, "paraphrase"),
    ("Ai bán đồ nghề cho Mai và đổi lấy điều gì?", 8, "mixed"),
    ("Tai nạn lao động khiến anh bị thương", 9, "paraphrase"),
    ("Món ăn truyền thống ngày Tết cô ấy chuẩn bị", 10, "paraphrase"),
    ("Tin đồn trong làng về chuyện anh ấy đã có gia đình", 11, "paraphrase"),
    ("Cô ấy bắt đầu kinh doanh riêng như thế nào?", 12, "paraphrase"),
    ("Kỷ vật thêu chữ M", 13, "lexical"),
    ("Minh chống nạng về làng", 14, "lexical"),
    ("bờ sông", 15, "lexical"),
    ("bà nội têm trầu trong đám cưới", 16, "lexical"),
]
TOP_K = 3


def scene_of(label: str | None) -> int | None:
    if not label:
        return None
    digits = "".join(ch for ch in label.split(".")[0] if ch.isdigit())
    return int(digits) if digits else None


def score(ranked: list[int | None], expected: int) -> tuple[int, int, float]:
    if expected not in ranked:
        return 0, 0, 0.0
    position = ranked.index(expected)
    return int(position == 0), int(position < TOP_K), 1.0 / (position + 1)


async def index_record(
    engine: AsyncEngine, embedder: ChunkEmbedder, user: UUID, record: UUID
) -> None:
    async with user_scope(engine, user) as conn:
        op = await ops_repo.get_active_operation(conn, MEMORY_INDEX_CONTEXT, record)
        claimed = await ops_repo.claim_operation(conn, op.id if op else uuid4(), 3600)
    if claimed is None:
        raise SystemExit("could not claim the indexing operation")
    context = OperationContext(
        operation_id=claimed.id, owner_id=user, project_id=claimed.project_id, subject_id=record,
        task_type=claimed.task_type, attempt=claimed.attempts,
        max_attempts=claimed.max_attempts, fence=claimed.fence, expected_version=None,
    )  # fmt: skip
    started = time.perf_counter()
    outcome = await ContextIndexer(engine, embedder).index(context)
    print(f"indexed {len(SCENES)} scenes: {outcome.value} in {time.perf_counter() - started:.1f}s")
    async with user_scope(engine, user) as conn:
        await ops_repo.finish_operation(conn, claimed.id, claimed.fence, "succeeded")


async def timed(pending: Awaitable[list[int | None]]) -> tuple[list[int | None], float]:
    started = time.perf_counter()
    ranked = await pending
    return ranked, (time.perf_counter() - started) * 1000


async def main() -> int:
    settings = get_settings()
    if settings.embedder_url is None or settings.migration_database_url is None:
        raise SystemExit("PHIMAI_EMBEDDER_URL and PHIMAI_MIGRATION_DATABASE_URL are required")
    model = os.environ.get("EVAL_EMBEDDING_MODEL", "bge-m3@9a0624b8")
    rerank_model = os.environ.get("EVAL_RERANK_MODEL", "bge-reranker-v2-m3@953dc6f6")
    spec = EmbeddingSpec(model, 1024)
    embedder = ChunkEmbedder(
        LocalEmbeddingProvider(settings.embedder_url, model, 1024, 300), ZeroCostGate(), spec
    )
    reranker = ChunkReranker(
        LocalReranker(settings.embedder_url, rerank_model, 300), ZeroCostGate(), rerank_model
    )
    engine = create_async_db_engine(settings)
    owner_engine = create_async_engine(settings.migration_database_url.get_secret_value())
    subject = f"eval-{secrets.token_hex(6)}"
    try:
        user = await PostgresUserDirectory(engine).resolve("test", subject)
        if user is None:
            raise SystemExit("could not provision the evaluation user")
        project = (await ProjectService(engine, None).create_project(user, "Đánh giá")).id
        body = "\n\n".join(f"Cảnh {i}. NỘI - LÀNG QUÊ\n{s}" for i, s in enumerate(SCENES, 1))
        written = await MemoryWriter(engine, JobQueue()).write(
            user, project, ContextWrite(kind="user_prompt", subject_key="story", body=body)
        )
        await index_record(engine, embedder, user, written.record_id)
        async with user_scope(engine, user) as conn:
            version = await mem_repo.get_index_version(conn, project)

        async def lexical(q: str) -> list[int | None]:
            tsq = tsquery_text(query_terms(q))
            if tsq is None:
                return []
            async with user_scope(engine, user) as conn:
                rows = await retrieval_repo.lexical_candidates(
                    conn, project, version, tsq, False, 10
                )
            return [scene_of(r.scene_label) for r in rows]

        async def vector(q: str) -> list[int | None]:
            (vec,) = await embedder.embed(owner_id=user, project_id=project, operation_id=uuid4(),
                                          batch_index=0, texts=[q])  # fmt: skip
            async with user_scope(engine, user) as conn:
                rows = await retrieval_repo.vector_candidates(
                    conn, project, version, model, 1024, vec, False, 10
                )
            return [scene_of(r.scene_label) for r in rows]

        readers = {
            "hybrid": MemoryReader(engine, embedder=embedder, reranker=None),
            "hybrid+rerank": MemoryReader(engine, embedder=embedder, reranker=reranker),
        }

        def via(reader: MemoryReader) -> Callable[[str], Awaitable[list[int | None]]]:
            async def run(q: str) -> list[int | None]:
                bundle = await reader.retrieve(user, project, RetrievalQuery(text=q))
                return [scene_of(i.scene_label) for i in bundle.items]

            return run

        methods = {"lexical": lexical, "vector": vector, **{k: via(r) for k, r in readers.items()}}
        await vector("khởi động")  # warm-up: the first inference call is slow
        await readers["hybrid+rerank"].retrieve(user, project, RetrievalQuery(text="khởi động"))
        header = f"{'method':<15}{'hit@1':>8}{'hit@3':>8}{'MRR':>8}{'p50 ms':>9}{'p95 ms':>9}"
        print(f"\n{header}   by kind (hit@3)")
        for name, method in methods.items():
            hits1 = hits3 = 0
            mrr = 0.0
            latencies: list[float] = []
            by_kind: dict[str, list[int]] = {}
            misses = []
            for question, expected, kind in QUERIES:
                ranked, ms = await timed(method(question))
                h1, h3, rr = score(ranked, expected)
                hits1, hits3, mrr = hits1 + h1, hits3 + h3, mrr + rr
                latencies.append(ms)
                by_kind.setdefault(kind, []).append(h3)
                if not h3:
                    misses.append(expected)
            n = len(QUERIES)
            p95 = sorted(latencies)[max(0, int(0.95 * n) - 1)]
            kinds = " ".join(f"{k}={sum(v)}/{len(v)}" for k, v in by_kind.items())
            quality = f"{hits1 / n:>8.2f}{hits3 / n:>8.2f}{mrr / n:>8.2f}"
            speed = f"{statistics.median(latencies):>9.0f}{p95:>9.0f}"
            print(f"{name:<15}{quality}{speed}   {kinds}  missed={misses}")
    finally:
        async with owner_engine.begin() as conn:
            await conn.execute(
                text(
                    "DELETE FROM audit_events"
                    " WHERE user_id IN (SELECT id FROM users WHERE subject = :s)"
                ),
                {"s": subject},
            )
            await conn.execute(text("DELETE FROM users WHERE subject = :s"), {"s": subject})
        await engine.dispose()
        await owner_engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
