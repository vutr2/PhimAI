"""SQL for retrieval (P05). Every query runs in ``rls.user_scope`` and filters by project, pinned
index version and approval *before* ranking (handouts §7): RLS is defence in depth, not the
filter. Vector search is an exact scan within that filtered set.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


@dataclass(frozen=True, slots=True)
class CandidateRow:
    id: UUID
    context_record_id: UUID
    ordinal: int
    body: str
    char_start: int
    char_end: int
    token_count: int
    scene_label: str | None
    kind: str
    trust: str
    approval: str
    score: float


@dataclass(frozen=True, slots=True)
class FactRecordRow:
    id: UUID
    kind: str
    subject_key: str
    version: int
    trust: str
    approval: str
    body: str | None
    facts: list[dict[str, Any]]


def _rows(result: Any) -> list[CandidateRow]:
    return [CandidateRow(**row._mapping) for row in result]


async def lexical_candidates(
    conn: AsyncConnection,
    project_id: UUID,
    version: int,
    tsquery: str,
    include_drafts: bool,
    limit: int,
) -> list[CandidateRow]:
    result = await conn.execute(
        text(
            "SELECT c.id, c.context_record_id, c.ordinal, c.body, c.char_start, c.char_end, "
            "c.token_count, c.scene_label, c.kind, c.trust, c.approval, "
            "ts_rank_cd(c.body_tsv, q.query) AS score "
            "FROM document_chunks c CROSS JOIN to_tsquery('simple', :tsquery) AS q(query) "
            "WHERE c.project_id = :project AND c.status = 'published' "
            "AND c.valid_from <= :version AND (c.valid_to IS NULL OR c.valid_to > :version) "
            "AND (:drafts OR c.approval = 'approved') AND c.body_tsv @@ q.query "
            "ORDER BY score DESC, c.ordinal, c.id LIMIT :limit"
        ),
        {
            "project": project_id,
            "version": version,
            "tsquery": tsquery,
            "drafts": include_drafts,
            "limit": limit,
        },
    )
    return _rows(result)


async def vector_candidates(
    conn: AsyncConnection,
    project_id: UUID,
    version: int,
    model: str,
    dimensions: int,
    vector: Sequence[float],
    include_drafts: bool,
    limit: int,
) -> list[CandidateRow]:
    result = await conn.execute(
        text(
            "SELECT c.id, c.context_record_id, c.ordinal, c.body, c.char_start, c.char_end, "
            "c.token_count, c.scene_label, c.kind, c.trust, c.approval, "
            "1 - (e.embedding <=> CAST(:query AS vector)) AS score "
            "FROM document_chunks c JOIN chunk_embeddings e ON e.project_id = c.project_id "
            "AND e.content_sha256 = c.content_sha256 AND e.model = :model "
            "AND e.dimensions = :dims "
            "WHERE c.project_id = :project AND c.status = 'published' "
            "AND c.valid_from <= :version AND (c.valid_to IS NULL OR c.valid_to > :version) "
            "AND (:drafts OR c.approval = 'approved') "
            "ORDER BY e.embedding <=> CAST(:query AS vector), c.id LIMIT :limit"
        ),
        {
            "project": project_id,
            "version": version,
            "model": model,
            "dims": dimensions,
            "query": "[" + ",".join(repr(float(v)) for v in vector) + "]",
            "drafts": include_drafts,
            "limit": limit,
        },
    )
    return _rows(result)


async def visible_chunks_by_id(
    conn: AsyncConnection,
    project_id: UUID,
    version: int,
    chunk_ids: Sequence[UUID],
    include_drafts: bool,
) -> list[CandidateRow]:
    """Re-read cached results: only chunks still visible under the same filters come back."""
    result = await conn.execute(
        text(
            "SELECT c.id, c.context_record_id, c.ordinal, c.body, c.char_start, c.char_end, "
            "c.token_count, c.scene_label, c.kind, c.trust, c.approval, 0.0 AS score "
            "FROM document_chunks c WHERE c.id = ANY(:ids) AND c.project_id = :project "
            "AND c.status = 'published' AND c.valid_from <= :version "
            "AND (c.valid_to IS NULL OR c.valid_to > :version) "
            "AND (:drafts OR c.approval = 'approved')"
        ),
        {
            "ids": list(chunk_ids),
            "project": project_id,
            "version": version,
            "drafts": include_drafts,
        },
    )
    return _rows(result)


async def current_approved_subjects(
    conn: AsyncConnection, project_id: UUID, subject_keys: Sequence[str]
) -> list[FactRecordRow]:
    """Authoritative structured state: the latest approved record per subject, read exactly
    (not by similarity) and whatever its indexing status."""
    result = await conn.execute(
        text(
            "SELECT DISTINCT ON (subject_key) id, kind, subject_key, version, trust, approval, "
            "body, facts FROM context_records WHERE project_id = :project "
            "AND subject_key = ANY(:subjects) AND approval = 'approved' "
            "ORDER BY subject_key, version DESC"
        ),
        {"project": project_id, "subjects": list(subject_keys)},
    )
    return [FactRecordRow(**row._mapping) for row in result]
