"""SQL for film runs, plans, quality reports, decisions and events (migration 0009).

Functions take a connection from ``rls.user_scope`` unless they say otherwise. Writes made by
graph nodes are idempotent, because LangGraph may replay a node after a crash. A plan is keyed
by (run, attempt), a report by (run, version, stage), an event by (run, step, attempt, state).
Status changes are fenced by the run's lease (``graph_fence``), so a worker whose lease
expired cannot overwrite a newer one. Literal SQL only.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

ACTIVE_RUN_STATUSES = frozenset({"preproduction", "awaiting_approval", "producing"})


class StaleLeaseError(Exception):
    """The run's lease moved to another worker: this one must stop writing."""


@dataclass(frozen=True, slots=True)
class RunRow:
    id: UUID
    owner_id: UUID
    project_id: UUID
    status: str
    brief: dict[str, Any]
    plan_version: int | None
    quote_id: UUID | None
    preproduction_hold_id: UUID | None
    production_hold_id: UUID | None
    failure_note: str | None
    graph_fence: int
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class PlanRow:
    id: UUID
    project_id: UUID
    run_id: UUID
    attempt: int
    version: int
    status: str
    plan: dict[str, Any]
    production: dict[str, Any] | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ReportRow:
    plan_version: int
    stage: str
    approved: bool
    issues: list[dict[str, Any]]


@dataclass(frozen=True, slots=True)
class DecisionRow:
    id: UUID
    run_id: UUID
    kind: str
    quote_id: UUID | None
    plan_version: int | None
    hold_id: UUID | None
    feedback: str | None
    status: str


@dataclass(frozen=True, slots=True)
class EventRow:
    step: str
    attempt: int
    state: str
    detail: str
    created_at: datetime


_RUN = (
    "id, owner_id, project_id, status, brief, plan_version, quote_id, preproduction_hold_id, "
    "production_hold_id, failure_note, graph_fence, created_at, updated_at"
)


# ---- runs -----------------------------------------------------------------------------------


async def insert_run(
    conn: AsyncConnection, *, run_id: UUID, owner_id: UUID, project_id: UUID, brief: dict[str, Any]
) -> RunRow | None:
    """None when the project already has an active run."""
    row = (
        await conn.execute(
            text(
                "INSERT INTO production_runs (id, owner_id, project_id, brief) VALUES (:id, "
                ":owner, :project, CAST(:brief AS jsonb)) ON CONFLICT (project_id) WHERE status "
                "IN ('preproduction', 'awaiting_approval', 'producing') DO NOTHING RETURNING id, "
                "owner_id, project_id, status, brief, plan_version, quote_id, "
                "preproduction_hold_id, production_hold_id, failure_note, graph_fence, "
                "created_at, updated_at"
            ),
            {
                "id": run_id,
                "owner": owner_id,
                "project": project_id,
                "brief": json.dumps(brief, ensure_ascii=False),
            },
        )
    ).one_or_none()
    return RunRow(**row._mapping) if row is not None else None


async def get_run(
    conn: AsyncConnection, run_id: UUID, *, for_update: bool = False
) -> RunRow | None:
    if for_update:
        statement = text(
            "SELECT id, owner_id, project_id, status, brief, plan_version, quote_id, "
            "preproduction_hold_id, production_hold_id, failure_note, graph_fence, created_at, "
            "updated_at FROM production_runs WHERE id = :id FOR UPDATE"
        )
    else:
        statement = text(
            "SELECT id, owner_id, project_id, status, brief, plan_version, quote_id, "
            "preproduction_hold_id, production_hold_id, failure_note, graph_fence, created_at, "
            "updated_at FROM production_runs WHERE id = :id"
        )
    row = (await conn.execute(statement, {"id": run_id})).one_or_none()
    return RunRow(**row._mapping) if row is not None else None


async def set_preproduction_hold(conn: AsyncConnection, run_id: UUID, hold_id: UUID) -> None:
    await conn.execute(
        text(
            "UPDATE production_runs SET preproduction_hold_id = :hold, updated_at = now() "
            "WHERE id = :id"
        ),
        {"id": run_id, "hold": hold_id},
    )


async def set_approval(
    conn: AsyncConnection, run_id: UUID, *, quote_id: UUID, production_hold_id: UUID | None
) -> None:
    """API side, with the run row locked and no graph lease held (the graph is interrupted)."""
    await conn.execute(
        text(
            "UPDATE production_runs SET quote_id = :quote, "
            "production_hold_id = coalesce(:hold, production_hold_id), updated_at = now() "
            "WHERE id = :id"
        ),
        {"id": run_id, "quote": quote_id, "hold": production_hold_id},
    )


async def fenced_update(
    conn: AsyncConnection,
    run_id: UUID,
    fence: int,
    *,
    status: str,
    plan_version: int | None,
    quote_id: UUID | None,
    failure_note: str | None,
) -> None:
    """Graph side: change status (and plan or quote when given) under the run's lease."""
    result = await conn.execute(
        text(
            "UPDATE production_runs SET status = :status, "
            "plan_version = coalesce(:plan_version, plan_version), "
            "quote_id = coalesce(:quote, quote_id), failure_note = :note, updated_at = now() "
            "WHERE id = :id AND graph_fence = :fence"
        ),
        {
            "id": run_id,
            "fence": fence,
            "status": status,
            "plan_version": plan_version,
            "quote": quote_id,
            "note": failure_note,
        },
    )
    if result.rowcount != 1:
        raise StaleLeaseError("run lease moved")


async def acquire_lease(conn: AsyncConnection, run_id: UUID, seconds: int) -> int | None:
    """Take the run's graph lease if free or expired: the new fence, or None if held."""
    value = await conn.scalar(
        text(
            "UPDATE production_runs SET graph_fence = graph_fence + 1, "
            "graph_lease_until = now() + make_interval(secs => :seconds) WHERE id = :id "
            "AND (graph_lease_until IS NULL OR graph_lease_until < now()) RETURNING graph_fence"
        ),
        {"id": run_id, "seconds": seconds},
    )
    return int(value) if value is not None else None


async def release_lease(conn: AsyncConnection, run_id: UUID, fence: int) -> None:
    await conn.execute(
        text(
            "UPDATE production_runs SET graph_lease_until = NULL "
            "WHERE id = :id AND graph_fence = :fence"
        ),
        {"id": run_id, "fence": fence},
    )


async def project_run_ids(conn: AsyncConnection, project_id: UUID) -> list[UUID]:
    result = await conn.execute(
        text("SELECT id FROM production_runs WHERE project_id = :project"), {"project": project_id}
    )
    return [row.id for row in result]


# ---- plans ----------------------------------------------------------------------------------


async def insert_plan(
    conn: AsyncConnection,
    *,
    owner_id: UUID,
    project_id: UUID,
    run_id: UUID,
    attempt: int,
    plan: dict[str, Any],
) -> PlanRow:
    """The plan of (run, attempt), inserted once with the project's next version."""
    existing = await get_plan_by_attempt(conn, run_id, attempt)
    if existing is not None:
        return existing
    row = (
        await conn.execute(
            text(
                "INSERT INTO project_plans (owner_id, project_id, run_id, attempt, version, plan) "
                "SELECT :owner, :project, :run, :attempt, coalesce(max(version), 0) + 1, "
                "CAST(:plan AS jsonb) FROM project_plans WHERE project_id = :project "
                "RETURNING id, project_id, run_id, attempt, version, status, plan, production, "
                "created_at"
            ),
            {
                "owner": owner_id,
                "project": project_id,
                "run": run_id,
                "attempt": attempt,
                "plan": json.dumps(plan, ensure_ascii=False),
            },
        )
    ).one()
    return PlanRow(**row._mapping)


async def get_plan_by_attempt(conn: AsyncConnection, run_id: UUID, attempt: int) -> PlanRow | None:
    row = (
        await conn.execute(
            text(
                "SELECT id, project_id, run_id, attempt, version, status, plan, production, "
                "created_at FROM project_plans WHERE run_id = :run AND attempt = :attempt"
            ),
            {"run": run_id, "attempt": attempt},
        )
    ).one_or_none()
    return PlanRow(**row._mapping) if row is not None else None


async def get_plan(conn: AsyncConnection, project_id: UUID, version: int) -> PlanRow | None:
    row = (
        await conn.execute(
            text(
                "SELECT id, project_id, run_id, attempt, version, status, plan, production, "
                "created_at FROM project_plans WHERE project_id = :project AND version = :version"
            ),
            {"project": project_id, "version": version},
        )
    ).one_or_none()
    return PlanRow(**row._mapping) if row is not None else None


async def set_plan_status(
    conn: AsyncConnection, plan_id: UUID, status: str, *, production: dict[str, Any] | None
) -> None:
    await conn.execute(
        text(
            "UPDATE project_plans SET status = :status, "
            "production = coalesce(CAST(:production AS jsonb), production), updated_at = now() "
            "WHERE id = :id"
        ),
        {
            "id": plan_id,
            "status": status,
            "production": json.dumps(production, ensure_ascii=False) if production else None,
        },
    )


# ---- quality reports --------------------------------------------------------------------------


async def insert_report(
    conn: AsyncConnection,
    *,
    owner_id: UUID,
    run_id: UUID,
    plan_version: int,
    stage: str,
    approved: bool,
    issues: list[dict[str, Any]],
) -> None:
    await conn.execute(
        text(
            "INSERT INTO quality_reports (owner_id, run_id, plan_version, stage, approved, issues) "
            "VALUES (:owner, :run, :version, :stage, :approved, CAST(:issues AS jsonb)) "
            "ON CONFLICT (run_id, plan_version, stage) DO NOTHING"
        ),
        {
            "owner": owner_id,
            "run": run_id,
            "version": plan_version,
            "stage": stage,
            "approved": approved,
            "issues": json.dumps(issues, ensure_ascii=False),
        },
    )


async def get_report(
    conn: AsyncConnection, run_id: UUID, plan_version: int, stage: str = "plan"
) -> ReportRow | None:
    row = (
        await conn.execute(
            text(
                "SELECT plan_version, stage, approved, issues FROM quality_reports "
                "WHERE run_id = :run AND plan_version = :version AND stage = :stage"
            ),
            {"run": run_id, "version": plan_version, "stage": stage},
        )
    ).one_or_none()
    return ReportRow(**row._mapping) if row is not None else None


# ---- decisions --------------------------------------------------------------------------------


async def insert_decision(
    conn: AsyncConnection,
    *,
    decision_id: UUID,
    owner_id: UUID,
    run_id: UUID,
    kind: str,
    quote_id: UUID | None,
    plan_version: int | None,
    hold_id: UUID | None,
    feedback: str | None,
) -> bool:
    """False when the run already has a pending decision."""
    row = (
        await conn.execute(
            text(
                "INSERT INTO run_decisions (id, owner_id, run_id, kind, quote_id, plan_version, "
                "hold_id, feedback) VALUES (:id, :owner, :run, :kind, :quote, :version, :hold, "
                ":feedback) ON CONFLICT (run_id) WHERE status = 'pending' DO NOTHING RETURNING id"
            ),
            {
                "id": decision_id,
                "owner": owner_id,
                "run": run_id,
                "kind": kind,
                "quote": quote_id,
                "version": plan_version,
                "hold": hold_id,
                "feedback": feedback,
            },
        )
    ).one_or_none()
    return row is not None


async def get_decision(conn: AsyncConnection, decision_id: UUID) -> DecisionRow | None:
    row = (
        await conn.execute(
            text(
                "SELECT id, run_id, kind, quote_id, plan_version, hold_id, feedback, status "
                "FROM run_decisions WHERE id = :id"
            ),
            {"id": decision_id},
        )
    ).one_or_none()
    return DecisionRow(**row._mapping) if row is not None else None


async def finish_decision(conn: AsyncConnection, decision_id: UUID, status: str) -> None:
    """Mark a pending decision applied or void (idempotent: only a pending one changes)."""
    await conn.execute(
        text(
            "UPDATE run_decisions SET status = :status, applied_at = now() "
            "WHERE id = :id AND status = 'pending'"
        ),
        {"id": decision_id, "status": status},
    )


# ---- progress events ------------------------------------------------------------------------


async def add_event(
    conn: AsyncConnection,
    *,
    owner_id: UUID,
    run_id: UUID,
    step: str,
    attempt: int,
    state: str,
    detail: str = "",
) -> None:
    await conn.execute(
        text(
            "INSERT INTO run_events (owner_id, run_id, step, attempt, state, detail) VALUES "
            "(:owner, :run, :step, :attempt, :state, :detail) "
            "ON CONFLICT (run_id, step, attempt, state) DO NOTHING"
        ),
        {
            "owner": owner_id,
            "run": run_id,
            "step": step,
            "attempt": attempt,
            "state": state,
            "detail": detail[:300],
        },
    )


async def list_events(conn: AsyncConnection, run_id: UUID) -> list[EventRow]:
    result = await conn.execute(
        text(
            "SELECT step, attempt, state, detail, created_at FROM run_events WHERE run_id = :run "
            "ORDER BY id"
        ),
        {"run": run_id},
    )
    return [EventRow(**row._mapping) for row in result]


# ---- checkpoints (no RLS: reached only after the run was read through RLS) ------------------


async def delete_checkpoints(conn: AsyncConnection, thread_ids: list[str]) -> None:
    params = {"threads": thread_ids}
    await conn.execute(
        text("DELETE FROM checkpoint_writes WHERE thread_id = ANY(:threads)"), params
    )
    await conn.execute(text("DELETE FROM checkpoint_blobs WHERE thread_id = ANY(:threads)"), params)
    await conn.execute(text("DELETE FROM checkpoints WHERE thread_id = ANY(:threads)"), params)
