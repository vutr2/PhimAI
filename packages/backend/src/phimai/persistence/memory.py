"""SQL for canonical context, the embedding cache and the versioned chunk index (migration 0005).

Every function takes a connection from ``rls.user_scope``; RLS limits each statement to the
scoped user's rows. Visibility rule for published chunks at index version v:
``valid_from <= v AND (valid_to IS NULL OR valid_to > v)``.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


@dataclass(frozen=True, slots=True)
class ContextRecordRow:
    id: UUID
    owner_id: UUID
    project_id: UUID
    kind: str
    subject_key: str
    version: int
    trust: str
    approval: str
    approved_by: str | None
    operation_id: UUID | None
    document_id: UUID | None
    body: str | None
    facts: list[dict[str, Any]]
    char_count: int
    content_sha256: str
    index_status: str
    indexed_version: int | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ChunkRow:
    id: UUID
    context_record_id: UUID
    ordinal: int
    body: str
    char_start: int
    char_end: int
    token_count: int
    scene_label: str | None
    content_sha256: str
    embedding_id: UUID
    kind: str
    trust: str
    approval: str
    valid_from: int | None
    valid_to: int | None


@dataclass(frozen=True, slots=True)
class StagedChunk:
    ordinal: int
    body: str
    char_start: int
    char_end: int
    token_count: int
    scene_label: str | None
    content_sha256: str
    embedding_id: UUID


def _record(row: Any) -> ContextRecordRow:
    return ContextRecordRow(**row._mapping)


# ---- project index state ----------------------------------------------------------------------


async def ensure_memory_state(conn: AsyncConnection, owner_id: UUID, project_id: UUID) -> None:
    await conn.execute(
        text(
            "INSERT INTO project_memory (project_id, owner_id) VALUES (:project, :owner) "
            "ON CONFLICT (project_id) DO NOTHING"
        ),
        {"project": project_id, "owner": owner_id},
    )


async def lock_index_version(conn: AsyncConnection, project_id: UUID) -> int | None:
    value = (
        await conn.execute(
            text("SELECT index_version FROM project_memory WHERE project_id = :project FOR UPDATE"),
            {"project": project_id},
        )
    ).scalar_one_or_none()
    return None if value is None else int(value)


async def get_index_version(conn: AsyncConnection, project_id: UUID) -> int:
    value = (
        await conn.execute(
            text("SELECT index_version FROM project_memory WHERE project_id = :project"),
            {"project": project_id},
        )
    ).scalar_one_or_none()
    return 0 if value is None else int(value)


async def set_index_version(conn: AsyncConnection, project_id: UUID, version: int) -> None:
    await conn.execute(
        text(
            "UPDATE project_memory SET index_version = :version, updated_at = now() "
            "WHERE project_id = :project"
        ),
        {"project": project_id, "version": version},
    )


async def insert_index_version(
    conn: AsyncConnection,
    *,
    owner_id: UUID,
    project_id: UUID,
    version: int,
    record_id: UUID,
    chunk_count: int,
    model: str,
) -> None:
    await conn.execute(
        text(
            "INSERT INTO index_versions (project_id, version, owner_id, context_record_id, "
            "chunk_count, embedding_model) VALUES (:project, :version, :owner, :record, :count, "
            ":model)"
        ),
        {
            "project": project_id,
            "version": version,
            "owner": owner_id,
            "record": record_id,
            "count": chunk_count,
            "model": model,
        },
    )


# ---- context records --------------------------------------------------------------------------


async def latest_record(
    conn: AsyncConnection, project_id: UUID, subject_key: str
) -> ContextRecordRow | None:
    row = (
        await conn.execute(
            text(
                "SELECT id, owner_id, project_id, kind, subject_key, version, trust, approval, "
                "approved_by, operation_id, document_id, body, facts, char_count, "
                "content_sha256, index_status, indexed_version, created_at "
                "FROM context_records WHERE project_id = :project AND subject_key = :subject "
                "ORDER BY version DESC LIMIT 1"
            ),
            {"project": project_id, "subject": subject_key},
        )
    ).one_or_none()
    return None if row is None else _record(row)


async def next_record_version(conn: AsyncConnection, project_id: UUID, subject_key: str) -> int:
    return int(
        (
            await conn.execute(
                text(
                    "SELECT coalesce(max(version), 0) + 1 FROM context_records "
                    "WHERE project_id = :project AND subject_key = :subject"
                ),
                {"project": project_id, "subject": subject_key},
            )
        ).scalar_one()
    )


async def insert_context_record(
    conn: AsyncConnection,
    *,
    owner_id: UUID,
    project_id: UUID,
    kind: str,
    subject_key: str,
    version: int,
    trust: str,
    approval: str,
    approved_by: str | None,
    operation_id: UUID | None,
    document_id: UUID | None,
    body: str | None,
    facts: Sequence[dict[str, Any]],
    char_count: int,
    content_sha256: str,
) -> UUID:
    record_id: UUID = (
        await conn.execute(
            text(
                "INSERT INTO context_records (owner_id, project_id, kind, subject_key, version, "
                "trust, approval, approved_by, operation_id, document_id, body, facts, "
                "char_count, content_sha256) VALUES (:owner, :project, :kind, :subject, "
                ":version, :trust, :approval, :approved_by, :operation, :document, :body, "
                "CAST(:facts AS jsonb), :chars, :sha) RETURNING id"
            ),
            {
                "owner": owner_id,
                "project": project_id,
                "kind": kind,
                "subject": subject_key,
                "version": version,
                "trust": trust,
                "approval": approval,
                "approved_by": approved_by,
                "operation": operation_id,
                "document": document_id,
                "body": body,
                "facts": json.dumps(list(facts), ensure_ascii=False),
                "chars": char_count,
                "sha": content_sha256,
            },
        )
    ).scalar_one()
    return record_id


async def get_context_record(
    conn: AsyncConnection, record_id: UUID, *, lock: bool = False
) -> ContextRecordRow | None:
    statement = (
        text(
            "SELECT id, owner_id, project_id, kind, subject_key, version, trust, approval, "
            "approved_by, operation_id, document_id, body, facts, char_count, content_sha256, "
            "index_status, indexed_version, created_at FROM context_records WHERE id = :id "
            "FOR UPDATE"
        )
        if lock
        else text(
            "SELECT id, owner_id, project_id, kind, subject_key, version, trust, approval, "
            "approved_by, operation_id, document_id, body, facts, char_count, content_sha256, "
            "index_status, indexed_version, created_at FROM context_records WHERE id = :id"
        )
    )
    row = (await conn.execute(statement, {"id": record_id})).one_or_none()
    return None if row is None else _record(row)


async def get_record_for_document(
    conn: AsyncConnection, document_id: UUID
) -> ContextRecordRow | None:
    row = (
        await conn.execute(
            text(
                "SELECT id, owner_id, project_id, kind, subject_key, version, trust, approval, "
                "approved_by, operation_id, document_id, body, facts, char_count, "
                "content_sha256, index_status, indexed_version, created_at "
                "FROM context_records WHERE document_id = :document"
            ),
            {"document": document_id},
        )
    ).one_or_none()
    return None if row is None else _record(row)


async def get_script_document(
    conn: AsyncConnection, project_id: UUID, document_id: UUID
) -> tuple[int, int, str] | None:
    """(project version, char count, sha256) of a stored script document, or None."""
    row = (
        await conn.execute(
            text(
                "SELECT v.version, d.char_count, d.sha256 FROM documents d "
                "JOIN project_versions v ON v.script_document_id = d.id "
                "AND v.project_id = d.project_id "
                "WHERE d.id = :document AND d.project_id = :project"
            ),
            {"document": document_id, "project": project_id},
        )
    ).one_or_none()
    return None if row is None else (int(row[0]), int(row[1]), str(row[2]))


async def get_document_body(conn: AsyncConnection, document_id: UUID) -> str | None:
    return (
        await conn.execute(
            text("SELECT body FROM documents WHERE id = :document"), {"document": document_id}
        )
    ).scalar_one_or_none()


async def set_record_status(
    conn: AsyncConnection,
    record_id: UUID,
    status: str,
    from_statuses: Sequence[str],
    indexed_version: int | None = None,
) -> bool:
    result = await conn.execute(
        text(
            "UPDATE context_records SET index_status = :status, "
            "indexed_version = coalesce(:indexed, indexed_version), updated_at = now() "
            "WHERE id = :id AND index_status = ANY(:from_statuses)"
        ),
        {
            "id": record_id,
            "status": status,
            "indexed": indexed_version,
            "from_statuses": list(from_statuses),
        },
    )
    return result.rowcount == 1


async def newer_record_blocks(
    conn: AsyncConnection, project_id: UUID, subject_key: str, version: int, approval: str
) -> bool:
    """True when a newer live record makes this one stale.

    A draft is stale behind any newer record; approved canon only behind newer approved canon.
    """
    return bool(
        (
            await conn.execute(
                text(
                    "SELECT EXISTS (SELECT 1 FROM context_records WHERE project_id = :project "
                    "AND subject_key = :subject AND version > :version "
                    "AND index_status IN ('pending', 'indexing', 'indexed') "
                    "AND (:approval = 'draft' OR approval = 'approved'))"
                ),
                {
                    "project": project_id,
                    "subject": subject_key,
                    "version": version,
                    "approval": approval,
                },
            )
        ).scalar_one()
    )


async def records_superseded_by(
    conn: AsyncConnection, project_id: UUID, subject_key: str, version: int, approval: str
) -> list[UUID]:
    """Older indexed records that a newly published one replaces.

    Approved canon replaces everything older; a draft replaces only older drafts.
    """
    rows = await conn.execute(
        text(
            "SELECT id FROM context_records WHERE project_id = :project "
            "AND subject_key = :subject AND version < :version AND index_status = 'indexed' "
            "AND (:approval = 'approved' OR approval = 'draft') FOR UPDATE"
        ),
        {"project": project_id, "subject": subject_key, "version": version, "approval": approval},
    )
    return [row[0] for row in rows]


# ---- embedding cache --------------------------------------------------------------------------


async def lookup_embeddings(
    conn: AsyncConnection, project_id: UUID, model: str, dimensions: int, hashes: Sequence[str]
) -> dict[str, UUID]:
    rows = await conn.execute(
        text(
            "SELECT content_sha256, id FROM chunk_embeddings WHERE project_id = :project "
            "AND model = :model AND dimensions = :dims AND content_sha256 = ANY(:hashes)"
        ),
        {"project": project_id, "model": model, "dims": dimensions, "hashes": list(hashes)},
    )
    return {row[0]: row[1] for row in rows}


async def insert_embedding(
    conn: AsyncConnection,
    *,
    owner_id: UUID,
    project_id: UUID,
    model: str,
    dimensions: int,
    content_sha256: str,
    vector: Sequence[float],
    token_count: int,
) -> None:
    await conn.execute(
        text(
            "INSERT INTO chunk_embeddings (owner_id, project_id, model, dimensions, "
            "content_sha256, embedding, token_count) VALUES (:owner, :project, :model, :dims, "
            ":sha, CAST(:vector AS vector), :tokens) "
            "ON CONFLICT (project_id, model, dimensions, content_sha256) DO NOTHING"
        ),
        {
            "owner": owner_id,
            "project": project_id,
            "model": model,
            "dims": dimensions,
            "sha": content_sha256,
            "vector": "[" + ",".join(repr(float(v)) for v in vector) + "]",
            "tokens": token_count,
        },
    )


# ---- chunks -----------------------------------------------------------------------------------


async def delete_staged_chunks(conn: AsyncConnection, record_id: UUID) -> int:
    result = await conn.execute(
        text("DELETE FROM document_chunks WHERE context_record_id = :record AND status = 'staged'"),
        {"record": record_id},
    )
    return result.rowcount


async def insert_staged_chunks(
    conn: AsyncConnection,
    *,
    owner_id: UUID,
    project_id: UUID,
    record: ContextRecordRow,
    chunker_version: str,
    chunks: Sequence[StagedChunk],
) -> None:
    for chunk in chunks:
        await conn.execute(
            text(
                "INSERT INTO document_chunks (owner_id, project_id, context_record_id, ordinal, "
                "body, char_start, char_end, token_count, scene_label, content_sha256, "
                "embedding_id, kind, trust, approval, chunker_version) VALUES (:owner, "
                ":project, :record, :ordinal, :body, :start, :end, :tokens, :label, :sha, "
                ":embedding, :kind, :trust, :approval, :chunker)"
            ),
            {
                "owner": owner_id,
                "project": project_id,
                "record": record.id,
                "ordinal": chunk.ordinal,
                "body": chunk.body,
                "start": chunk.char_start,
                "end": chunk.char_end,
                "tokens": chunk.token_count,
                "label": chunk.scene_label,
                "sha": chunk.content_sha256,
                "embedding": chunk.embedding_id,
                "kind": record.kind,
                "trust": record.trust,
                "approval": record.approval,
                "chunker": chunker_version,
            },
        )


async def count_staged_chunks(conn: AsyncConnection, record_id: UUID) -> int:
    return int(
        (
            await conn.execute(
                text(
                    "SELECT count(*) FROM document_chunks "
                    "WHERE context_record_id = :record AND status = 'staged'"
                ),
                {"record": record_id},
            )
        ).scalar_one()
    )


async def publish_staged_chunks(conn: AsyncConnection, record_id: UUID, version: int) -> int:
    result = await conn.execute(
        text(
            "UPDATE document_chunks SET status = 'published', valid_from = :version "
            "WHERE context_record_id = :record AND status = 'staged'"
        ),
        {"record": record_id, "version": version},
    )
    return result.rowcount


async def retire_chunks(conn: AsyncConnection, record_ids: Sequence[UUID], version: int) -> None:
    await conn.execute(
        text(
            "UPDATE document_chunks SET valid_to = :version WHERE context_record_id = ANY(:ids) "
            "AND status = 'published' AND valid_to IS NULL"
        ),
        {"ids": list(record_ids), "version": version},
    )


async def visible_chunks(conn: AsyncConnection, project_id: UUID, version: int) -> list[ChunkRow]:
    """Chunks visible at a pinned index version (P05 searches within exactly this set)."""
    rows = await conn.execute(
        text(
            "SELECT id, context_record_id, ordinal, body, char_start, char_end, token_count, "
            "scene_label, content_sha256, embedding_id, kind, trust, approval, valid_from, "
            "valid_to FROM document_chunks WHERE project_id = :project "
            "AND status = 'published' AND valid_from <= :version "
            "AND (valid_to IS NULL OR valid_to > :version) "
            "ORDER BY context_record_id, ordinal"
        ),
        {"project": project_id, "version": version},
    )
    return [ChunkRow(**row._mapping) for row in rows]


# ---- purge (deleted projects only; RLS enforces it) -------------------------------------------


async def purge_project_memory(conn: AsyncConnection, project_id: UUID) -> int:
    chunks = await conn.execute(
        text("DELETE FROM document_chunks WHERE project_id = :project"), {"project": project_id}
    )
    await conn.execute(
        text("DELETE FROM index_versions WHERE project_id = :project"), {"project": project_id}
    )
    await conn.execute(
        text("DELETE FROM context_records WHERE project_id = :project"), {"project": project_id}
    )
    await conn.execute(
        text("DELETE FROM chunk_embeddings WHERE project_id = :project"), {"project": project_id}
    )
    await conn.execute(
        text("DELETE FROM project_memory WHERE project_id = :project"), {"project": project_id}
    )
    return chunks.rowcount
