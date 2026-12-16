"""SQL for durable operations, the outbox and job events (migration 0004).

Two kinds of callers:

- Domain and worker code, with a connection from ``rls.user_scope``: RLS limits every statement
  to the scoped user's rows. Writes here join the caller's transaction, so a domain change, its
  operation and its outbox row commit or roll back together.
- The relay, with a connection logged in as a ``phimai_system`` member: it can only call the
  SECURITY DEFINER functions; it has no table privileges.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


@dataclass(frozen=True, slots=True)
class OperationRow:
    id: UUID
    owner_id: UUID
    project_id: UUID | None
    task_type: str
    subject_id: UUID
    expected_version: int | None
    status: str
    attempts: int
    max_attempts: int
    fence: int
    lease_expires_at: datetime | None
    available_at: datetime
    last_error: str | None
    cancel_requested_at: datetime | None
    created_at: datetime
    updated_at: datetime
    finished_at: datetime | None


@dataclass(frozen=True, slots=True)
class JobEventRow:
    id: int
    operation_id: UUID
    kind: str
    status: str
    detail: dict[str, Any]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ClaimedDispatch:
    event_id: int
    attempt: int
    envelope: dict[str, Any]


def _op(row: Any) -> OperationRow:
    return OperationRow(**row._mapping)


# ---- runtime role (user_scope) ----------------------------------------------------------------


async def insert_operation(
    conn: AsyncConnection,
    *,
    owner_id: UUID,
    project_id: UUID | None,
    task_type: str,
    subject_id: UUID,
    expected_version: int | None,
    max_attempts: int,
) -> UUID | None:
    """Insert a queued operation; None when an active one already exists for this subject."""
    return (
        await conn.execute(
            text(
                "INSERT INTO operations (owner_id, project_id, task_type, subject_id, "
                "expected_version, max_attempts) VALUES (:owner, :project, :task, :subject, "
                ":version, :max) ON CONFLICT (owner_id, task_type, subject_id) "
                "WHERE status IN ('queued', 'running') DO NOTHING RETURNING id"
            ),
            {
                "owner": owner_id,
                "project": project_id,
                "task": task_type,
                "subject": subject_id,
                "version": expected_version,
                "max": max_attempts,
            },
        )
    ).scalar_one_or_none()


async def get_active_operation(
    conn: AsyncConnection, task_type: str, subject_id: UUID
) -> OperationRow | None:
    row = (
        await conn.execute(
            text(
                "SELECT "
                "id, owner_id, project_id, task_type, subject_id, expected_version, "
                "status, attempts, max_attempts, fence, lease_expires_at, available_at, "
                "last_error, cancel_requested_at, created_at, updated_at, finished_at"
                " FROM operations WHERE task_type = :task "
                "AND subject_id = :subject AND status IN ('queued', 'running')"
            ),
            {"task": task_type, "subject": subject_id},
        )
    ).one_or_none()
    return None if row is None else _op(row)


async def get_operation(conn: AsyncConnection, operation_id: UUID) -> OperationRow | None:
    row = (
        await conn.execute(
            text(
                "SELECT "
                "id, owner_id, project_id, task_type, subject_id, expected_version, "
                "status, attempts, max_attempts, fence, lease_expires_at, available_at, "
                "last_error, cancel_requested_at, created_at, updated_at, finished_at"
                " FROM operations WHERE id = :id"
            ),
            {"id": operation_id},
        )
    ).one_or_none()
    return None if row is None else _op(row)


async def count_active(conn: AsyncConnection) -> int:
    """Active operations of the scoped user (RLS limits the count to their rows)."""
    return int(
        (
            await conn.execute(
                text("SELECT count(*) FROM operations WHERE status IN ('queued', 'running')")
            )
        ).scalar_one()
    )


async def queue_depth(conn: AsyncConnection) -> int:
    return int((await conn.execute(text("SELECT phimai_queue_depth()"))).scalar_one())


async def insert_outbox(
    conn: AsyncConnection, owner_id: UUID, operation_id: UUID, delay_seconds: float = 0
) -> None:
    await conn.execute(
        text(
            "INSERT INTO outbox_events (owner_id, operation_id, available_at) "
            "VALUES (:owner, :op, now() + make_interval(secs => :delay))"
        ),
        {"owner": owner_id, "op": operation_id, "delay": float(delay_seconds)},
    )


async def insert_job_event(
    conn: AsyncConnection,
    owner_id: UUID,
    operation_id: UUID,
    kind: str,
    status: str,
    detail: dict[str, Any] | None = None,
) -> None:
    """IDs, states and error codes only: never content, filenames or provider payloads."""
    await conn.execute(
        text(
            "INSERT INTO job_events (owner_id, operation_id, kind, status, detail) "
            "VALUES (:owner, :op, :kind, :status, CAST(:detail AS jsonb))"
        ),
        {
            "owner": owner_id,
            "op": operation_id,
            "kind": kind,
            "status": status,
            "detail": json.dumps(detail or {}),
        },
    )


async def list_job_events(
    conn: AsyncConnection, operation_id: UUID, after_id: int = 0
) -> list[JobEventRow]:
    rows = (
        await conn.execute(
            text(
                "SELECT id, operation_id, kind, status, detail, created_at FROM job_events "
                "WHERE operation_id = :op AND id > :after ORDER BY id"
            ),
            {"op": operation_id, "after": after_id},
        )
    ).all()
    return [JobEventRow(**row._mapping) for row in rows]


async def claim_operation(
    conn: AsyncConnection, operation_id: UUID, lease_seconds: int
) -> OperationRow | None:
    """Take a queued operation: one winner per attempt; every claim gets a new fence."""
    row = (
        await conn.execute(
            text(
                "UPDATE operations SET status = 'running', attempts = attempts + 1, "
                "fence = fence + 1, lease_expires_at = now() + make_interval(secs => :lease), "
                "updated_at = now() WHERE id = :id AND status = 'queued' "
                "AND available_at <= now() AND cancel_requested_at IS NULL "
                "AND attempts < max_attempts RETURNING "
                "id, owner_id, project_id, task_type, subject_id, expected_version, "
                "status, attempts, max_attempts, fence, lease_expires_at, available_at, "
                "last_error, cancel_requested_at, created_at, updated_at, finished_at"
            ),
            {"id": operation_id, "lease": lease_seconds},
        )
    ).one_or_none()
    return None if row is None else _op(row)


async def extend_lease(
    conn: AsyncConnection, operation_id: UUID, fence: int, lease_seconds: int
) -> bool:
    result = await conn.execute(
        text(
            "UPDATE operations SET lease_expires_at = now() + make_interval(secs => :lease), "
            "updated_at = now() WHERE id = :id AND status = 'running' AND fence = :fence"
        ),
        {"id": operation_id, "fence": fence, "lease": lease_seconds},
    )
    return result.rowcount == 1


async def lease_held(conn: AsyncConnection, operation_id: UUID, fence: int) -> bool:
    """True while this claim still holds the lease. Locks the row FOR SHARE, so the reaper cannot
    re-queue the operation until the caller's transaction ends (domain writes are fenced too)."""
    return (
        await conn.execute(
            text(
                "SELECT 1 FROM operations WHERE id = :id AND status = 'running' "
                "AND fence = :fence AND lease_expires_at > now() FOR SHARE"
            ),
            {"id": operation_id, "fence": fence},
        )
    ).scalar_one_or_none() is not None


async def finish_operation(
    conn: AsyncConnection,
    operation_id: UUID,
    fence: int,
    status: str,
    error_code: str | None = None,
) -> bool:
    """Terminal transition, only for the current lease holder (compare-and-swap on fence)."""
    result = await conn.execute(
        text(
            "UPDATE operations SET status = :status, last_error = :error, "
            "lease_expires_at = NULL, finished_at = now(), updated_at = now() "
            "WHERE id = :id AND status = 'running' AND fence = :fence"
        ),
        {"id": operation_id, "fence": fence, "status": status, "error": error_code},
    )
    return result.rowcount == 1


async def requeue_operation(
    conn: AsyncConnection,
    operation_id: UUID,
    fence: int,
    delay_seconds: float,
    error_code: str,
) -> bool:
    """Back to queued for a later attempt (lease holder only); the caller adds an outbox row."""
    result = await conn.execute(
        text(
            "UPDATE operations SET status = 'queued', lease_expires_at = NULL, "
            "available_at = now() + make_interval(secs => :delay), last_error = :error, "
            "updated_at = now() WHERE id = :id AND status = 'running' AND fence = :fence"
        ),
        {"id": operation_id, "fence": fence, "delay": float(delay_seconds), "error": error_code},
    )
    return result.rowcount == 1


async def request_cancel(conn: AsyncConnection, operation_id: UUID) -> OperationRow | None:
    """Queued work is cancelled at once; running work stops at its next check or lease end."""
    row = (
        await conn.execute(
            text(
                "UPDATE operations SET cancel_requested_at = coalesce(cancel_requested_at, now()), "
                "status = CASE WHEN status = 'queued' THEN 'cancelled' ELSE status END, "
                "finished_at = CASE WHEN status = 'queued' THEN now() ELSE finished_at END, "
                "updated_at = now() "
                "WHERE id = :id AND status IN ('queued', 'running') RETURNING "
                "id, owner_id, project_id, task_type, subject_id, expected_version, "
                "status, attempts, max_attempts, fence, lease_expires_at, available_at, "
                "last_error, cancel_requested_at, created_at, updated_at, finished_at"
            ),
            {"id": operation_id},
        )
    ).one_or_none()
    return None if row is None else _op(row)


# ---- system role (relay) ----------------------------------------------------------------------


async def claim_dispatches(
    conn: AsyncConnection, limit: int, lease_seconds: int
) -> list[ClaimedDispatch]:
    rows = (
        await conn.execute(
            text("SELECT event_id, attempt, envelope FROM phimai_outbox_claim(:limit, :lease)"),
            {"limit": limit, "lease": lease_seconds},
        )
    ).all()
    return [ClaimedDispatch(int(r[0]), int(r[1]), dict(r[2])) for r in rows]


async def mark_dispatched(conn: AsyncConnection, event_id: int, attempt: int) -> bool:
    return bool(
        (
            await conn.execute(
                text("SELECT phimai_outbox_mark_published(:id, :attempt)"),
                {"id": event_id, "attempt": attempt},
            )
        ).scalar_one()
    )


async def mark_dispatch_failed(
    conn: AsyncConnection,
    event_id: int,
    attempt: int,
    error_code: str,
    retry_seconds: int,
    max_attempts: int,
) -> str:
    return str(
        (
            await conn.execute(
                text("SELECT phimai_outbox_mark_failed(:id, :attempt, :error, :retry, :max)"),
                {
                    "id": event_id,
                    "attempt": attempt,
                    "error": error_code,
                    "retry": retry_seconds,
                    "max": max_attempts,
                },
            )
        ).scalar_one()
    )


async def reap_expired(conn: AsyncConnection, limit: int) -> int:
    return int(
        (
            await conn.execute(
                text("SELECT phimai_reap_expired_operations(:limit)"), {"limit": limit}
            )
        ).scalar_one()
    )


async def redispatch_stale(conn: AsyncConnection, older_than_seconds: int, limit: int) -> int:
    return int(
        (
            await conn.execute(
                text("SELECT phimai_redispatch_stale_operations(:older, :limit)"),
                {"older": older_than_seconds, "limit": limit},
            )
        ).scalar_one()
    )


async def dead_letter_counts(conn: AsyncConnection) -> tuple[int, int]:
    row = (
        await conn.execute(
            text("SELECT failed_operations, dead_events FROM phimai_dead_letter_count()")
        )
    ).one()
    return int(row[0]), int(row[1])
