"""SQL for projects, versions, uploads, assets and documents (migration 0003).

Every function takes a connection opened by ``rls.user_scope``: RLS limits each statement to the
scoped user's rows, and the statements also filter on IDs, never on names supplied by clients.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from phimai.core.errors import ConflictError


@dataclass(frozen=True, slots=True)
class ProjectRow:
    id: UUID
    title: str
    status: str
    current_version: int
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class VersionRow:
    version: int
    script_document_id: UUID | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class UploadRow:
    id: UUID
    owner_id: UUID
    project_id: UUID
    kind: str
    file_type: str
    filename: str
    content_type: str
    declared_size: int
    quarantine_key: str
    status: str
    reject_reason: str | None
    asset_id: UUID | None
    attempts: int
    claimed_at: datetime | None
    expires_at: datetime
    created_at: datetime


@dataclass(frozen=True, slots=True)
class AssetRow:
    id: UUID
    project_id: UUID
    kind: str
    object_key: str
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    width: int | None
    height: int | None
    created_at: datetime


def _project(row: Any) -> ProjectRow:
    return ProjectRow(**row._mapping)


def _upload(row: Any) -> UploadRow:
    return UploadRow(**row._mapping)


def _asset(row: Any) -> AssetRow:
    return AssetRow(**row._mapping)


# ---- projects ------------------------------------------------------------------------------


async def insert_project(conn: AsyncConnection, owner_id: UUID, title: str) -> ProjectRow:
    row = (
        await conn.execute(
            text(
                "INSERT INTO projects (owner_id, title) VALUES (:owner, :title) "
                "RETURNING "
                "id, title, status, current_version, created_at, updated_at"
            ),
            {"owner": owner_id, "title": title},
        )
    ).one()
    project = _project(row)
    await conn.execute(
        text(
            "INSERT INTO project_versions (project_id, version, owner_id) "
            "VALUES (:project, 1, :owner)"
        ),
        {"project": project.id, "owner": owner_id},
    )
    return project


async def list_projects(conn: AsyncConnection, limit: int = 100) -> list[ProjectRow]:
    rows = await conn.execute(
        text(
            "SELECT "
            "id, title, status, current_version, created_at, updated_at"
            " FROM projects WHERE status = 'active' "
            "ORDER BY created_at DESC LIMIT :limit"
        ),
        {"limit": limit},
    )
    return [_project(row) for row in rows]


async def get_project(
    conn: AsyncConnection, project_id: UUID, *, lock: bool = False
) -> ProjectRow | None:
    """An active project, or None.

    ``lock`` takes FOR NO KEY UPDATE: a concurrent delete or promotion waits for this transaction,
    so nothing is added to a project after its tombstone commits.
    """
    statement = (
        text(
            "SELECT id, title, status, current_version, created_at, updated_at "
            "FROM projects WHERE id = :id AND status = 'active' FOR NO KEY UPDATE"
        )
        if lock
        else text(
            "SELECT id, title, status, current_version, created_at, updated_at "
            "FROM projects WHERE id = :id AND status = 'active'"
        )
    )
    row = (await conn.execute(statement, {"id": project_id})).one_or_none()
    return _project(row) if row is not None else None


async def tombstone_project(conn: AsyncConnection, project_id: UUID) -> bool:
    row = (
        await conn.execute(
            text(
                "UPDATE projects SET status = 'deleted', deleted_at = now(), updated_at = now() "
                "WHERE id = :id AND status = 'active' RETURNING id"
            ),
            {"id": project_id},
        )
    ).one_or_none()
    if row is None:
        return False
    await conn.execute(
        text(
            "UPDATE uploads SET status = 'cancelled', updated_at = now() "
            "WHERE project_id = :id AND status IN ('pending', 'uploaded', 'processing')"
        ),
        {"id": project_id},
    )
    return True


async def add_version(
    conn: AsyncConnection,
    owner_id: UUID,
    project_id: UUID,
    expected_version: int,
    script_document_id: UUID | None,
) -> int:
    """Compare-and-set: create ``expected_version + 1`` only if nobody moved the project on."""
    row = (
        await conn.execute(
            text(
                "UPDATE projects SET current_version = current_version + 1, updated_at = now() "
                "WHERE id = :id AND current_version = :expected AND status = 'active' "
                "RETURNING current_version"
            ),
            {"id": project_id, "expected": expected_version},
        )
    ).one_or_none()
    if row is None:
        raise ConflictError("project version changed concurrently")
    version = int(row.current_version)
    await conn.execute(
        text(
            "INSERT INTO project_versions (project_id, version, owner_id, script_document_id) "
            "VALUES (:project, :version, :owner, :document)"
        ),
        {
            "project": project_id,
            "version": version,
            "owner": owner_id,
            "document": script_document_id,
        },
    )
    return version


async def list_versions(conn: AsyncConnection, project_id: UUID) -> list[VersionRow]:
    rows = await conn.execute(
        text(
            "SELECT version, script_document_id, created_at FROM project_versions "
            "WHERE project_id = :id ORDER BY version"
        ),
        {"id": project_id},
    )
    return [VersionRow(**row._mapping) for row in rows]


# ---- uploads -------------------------------------------------------------------------------


async def insert_upload(
    conn: AsyncConnection,
    *,
    owner_id: UUID,
    project_id: UUID,
    kind: str,
    file_type: str,
    filename: str,
    content_type: str,
    declared_size: int,
    quarantine_key: str,
    ttl_seconds: int,
) -> UploadRow:
    row = (
        await conn.execute(
            text(
                "INSERT INTO uploads (owner_id, project_id, kind, file_type, filename, "
                "content_type, declared_size, quarantine_key, expires_at) VALUES (:owner, "
                ":project, :kind, :file_type, :filename, :content_type, :size, :key, "
                "now() + make_interval(secs => :ttl)) RETURNING "
                "id, owner_id, project_id, kind, file_type, filename, content_type, "
                "declared_size, quarantine_key, status, reject_reason, asset_id, "
                "attempts, claimed_at, expires_at, created_at"
            ),
            {
                "owner": owner_id,
                "project": project_id,
                "kind": kind,
                "file_type": file_type,
                "filename": filename,
                "content_type": content_type,
                "size": declared_size,
                "key": quarantine_key,
                "ttl": ttl_seconds,
            },
        )
    ).one()
    return _upload(row)


async def get_upload(conn: AsyncConnection, project_id: UUID, upload_id: UUID) -> UploadRow | None:
    row = (
        await conn.execute(
            text(
                "SELECT "
                "id, owner_id, project_id, kind, file_type, filename, content_type, "
                "declared_size, quarantine_key, status, reject_reason, asset_id, "
                "attempts, claimed_at, expires_at, created_at"
                " FROM uploads WHERE id = :id AND project_id = :project"
            ),
            {"id": upload_id, "project": project_id},
        )
    ).one_or_none()
    return _upload(row) if row is not None else None


async def set_upload_status(
    conn: AsyncConnection,
    upload_id: UUID,
    *,
    status: str,
    from_statuses: tuple[str, ...],
    reject_reason: str | None = None,
    asset_id: UUID | None = None,
    expected_attempts: int | None = None,
) -> UploadRow | None:
    """Move an upload between states; None when it was not in one of ``from_statuses``.

    ``expected_attempts`` fences a worker: if another worker re-claimed the upload after a lease
    expired, the first worker's late write matches no row.
    """
    row = (
        await conn.execute(
            text(
                "UPDATE uploads SET status = :status, reject_reason = :reason, "
                "asset_id = :asset, updated_at = now() "
                "WHERE id = :id AND status = ANY(:from_statuses) "
                "AND (CAST(:attempts AS integer) IS NULL OR attempts = CAST(:attempts AS integer)) "
                "RETURNING "
                "id, owner_id, project_id, kind, file_type, filename, content_type, "
                "declared_size, quarantine_key, status, reject_reason, asset_id, "
                "attempts, claimed_at, expires_at, created_at"
            ),
            {
                "attempts": expected_attempts,
                "status": status,
                "reason": reject_reason,
                "asset": asset_id,
                "id": upload_id,
                "from_statuses": list(from_statuses),
            },
        )
    ).one_or_none()
    return _upload(row) if row is not None else None


async def claim_upload(
    conn: AsyncConnection, upload_id: UUID, lease_seconds: int
) -> UploadRow | None:
    """Take an uploaded file for processing; also re-takes one whose worker died mid-way."""
    row = (
        await conn.execute(
            text(
                "UPDATE uploads SET status = 'processing', attempts = attempts + 1, "
                "claimed_at = now(), updated_at = now() WHERE id = :id AND (status = 'uploaded' "
                "OR (status = 'processing' AND claimed_at < now() - make_interval(secs => :lease)))"
                " RETURNING "
                "id, owner_id, project_id, kind, file_type, filename, content_type, "
                "declared_size, quarantine_key, status, reject_reason, asset_id, "
                "attempts, claimed_at, expires_at, created_at"
            ),
            {"id": upload_id, "lease": lease_seconds},
        )
    ).one_or_none()
    return _upload(row) if row is not None else None


# ---- assets and documents ------------------------------------------------------------------


async def insert_asset(
    conn: AsyncConnection,
    *,
    owner_id: UUID,
    project_id: UUID,
    kind: str,
    object_key: str,
    filename: str,
    content_type: str,
    size_bytes: int,
    sha256: str,
    width: int | None,
    height: int | None,
) -> AssetRow:
    row = (
        await conn.execute(
            text(
                "INSERT INTO assets (owner_id, project_id, kind, object_key, filename, "
                "content_type, size_bytes, sha256, width, height) VALUES (:owner, :project, "
                ":kind, :key, :filename, :content_type, :size, :sha, :width, :height) "
                "RETURNING "
                "id, project_id, kind, object_key, filename, content_type, size_bytes, "
                "sha256, width, height, created_at"
            ),
            {
                "owner": owner_id,
                "project": project_id,
                "kind": kind,
                "key": object_key,
                "filename": filename,
                "content_type": content_type,
                "size": size_bytes,
                "sha": sha256,
                "width": width,
                "height": height,
            },
        )
    ).one()
    return _asset(row)


async def insert_document(
    conn: AsyncConnection,
    *,
    owner_id: UUID,
    project_id: UUID,
    asset_id: UUID,
    body: str,
    page_count: int | None,
    sha256: str,
) -> UUID:
    row = (
        await conn.execute(
            text(
                "INSERT INTO documents (owner_id, project_id, asset_id, body, char_count, "
                "page_count, sha256) VALUES (:owner, :project, :asset, :body, "
                "char_length(:body), :pages, :sha) RETURNING id"
            ),
            {
                "owner": owner_id,
                "project": project_id,
                "asset": asset_id,
                "body": body,
                "pages": page_count,
                "sha": sha256,
            },
        )
    ).one()
    return UUID(str(row.id))


async def list_assets(conn: AsyncConnection, project_id: UUID) -> list[AssetRow]:
    rows = await conn.execute(
        text(
            "SELECT "
            "id, project_id, kind, object_key, filename, content_type, size_bytes, "
            "sha256, width, height, created_at"
            " FROM assets WHERE project_id = :id AND purged_at IS NULL "
            "ORDER BY created_at"
        ),
        {"id": project_id},
    )
    return [_asset(row) for row in rows]


async def get_downloadable_asset(conn: AsyncConnection, asset_id: UUID) -> AssetRow | None:
    row = (
        await conn.execute(
            text(
                "SELECT "
                "a.id, a.project_id, a.kind, a.object_key, a.filename, a.content_type, "
                "a.size_bytes, a.sha256, a.width, a.height, a.created_at"
                " "
                "FROM assets a JOIN projects p ON p.id = a.project_id "
                "WHERE a.id = :id AND a.purged_at IS NULL AND p.status = 'active'"
            ),
            {"id": asset_id},
        )
    ).one_or_none()
    return _asset(row) if row is not None else None


async def assets_to_purge(conn: AsyncConnection, project_id: UUID) -> list[AssetRow]:
    rows = await conn.execute(
        text(
            "SELECT "
            "a.id, a.project_id, a.kind, a.object_key, a.filename, a.content_type, "
            "a.size_bytes, a.sha256, a.width, a.height, a.created_at"
            " "
            "FROM assets a JOIN projects p ON p.id = a.project_id "
            "WHERE a.project_id = :id AND p.status = 'deleted' AND a.purged_at IS NULL"
        ),
        {"id": project_id},
    )
    return [_asset(row) for row in rows]


async def quarantine_keys(conn: AsyncConnection, project_id: UUID) -> list[str]:
    rows = await conn.execute(
        text("SELECT quarantine_key FROM uploads WHERE project_id = :id"), {"id": project_id}
    )
    return [row.quarantine_key for row in rows]


async def mark_asset_purged(conn: AsyncConnection, asset_id: UUID) -> None:
    await conn.execute(
        text("UPDATE assets SET purged_at = now() WHERE id = :id AND purged_at IS NULL"),
        {"id": asset_id},
    )


async def purge_documents(conn: AsyncConnection, project_id: UUID) -> int:
    """Delete canonical text of a deleted project (RLS allows it only after the tombstone)."""
    result = await conn.execute(
        text("DELETE FROM documents WHERE project_id = :id"), {"id": project_id}
    )
    return int(result.rowcount or 0)


async def deleted_project_exists(conn: AsyncConnection, project_id: UUID) -> bool:
    value = await conn.scalar(
        text("SELECT 1 FROM projects WHERE id = :id AND status = 'deleted'"), {"id": project_id}
    )
    return value is not None


# ---- audit ---------------------------------------------------------------------------------


async def audit(
    conn: AsyncConnection, owner_id: UUID, action: str, detail: dict[str, Any] | None = None
) -> None:
    """Non-sensitive audit event: IDs, states and reasons only; never content or filenames."""
    await conn.execute(
        text(
            "INSERT INTO audit_events (user_id, action, detail) "
            "VALUES (:user, :action, CAST(:detail AS jsonb))"
        ),
        {"user": owner_id, "action": action, "detail": json.dumps(detail or {})},
    )
