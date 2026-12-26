"""Film runs: the API's application service and the worker's graph driver (P07, ADR 0014).

``RunService`` (API):

- ``start_preproduction`` creates the run, prices and holds the preproduction fee, and queues
  the first graph operation, all in one transaction (402 if credits are short).
- ``approve`` binds the exact quote, plan version, total and pricing version. It holds the
  production credits, records the decision and queues its operation in one transaction (the
  atomic production hold).
- ``revise`` and ``cancel`` record a decision the same way. Every mutation takes an idempotency
  key. A run has at most one pending decision; a second one is a 409.

``RunAdvancer`` (worker), for one durable operation:

1. Take the run's fenced lease. If it is held, ``RetryLater``: one graph invocation per run.
   Read the run again under the lease.
2. Open the checkpointer and the compiled graph for thread = run ID.
3. Act on the operation's subject:
   - a new run starts, unless it already ended;
   - a run that stopped mid-segment (crash) continues from its last checkpoint;
   - a pending decision resumes the approval interrupt once;
   - a cancel that arrives before the graph started ends the run with nothing planned or
     charged;
   - a decision the graph is no longer waiting for is voided, and an approval's hold is
     released.
4. Release the lease. Checkpoints are written synchronously (``durability="sync"``) before each
   next step, so a killed worker loses at most the step it was running.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from langgraph.types import Command

from phimai.agents.schemas import FilmBrief, FilmPlan
from phimai.billing import catalog
from phimai.billing.service import BillingService
from phimai.core.errors import (
    IdempotencyConflictError,
    InvalidStateError,
    NotFoundError,
    QuoteChangedError,
)
from phimai.execution.jobs import JobQueue, OperationContext, RetryLater
from phimai.execution.queues import lease_seconds_for
from phimai.execution.task_names import ORCHESTRATION_ADVANCE_RUN
from phimai.orchestration.checkpoints import open_checkpointer
from phimai.orchestration.graph import FilmDeps, FilmState, build_film_graph, price_plan
from phimai.persistence import billing as billing_repo
from phimai.persistence import projects as projects_repo
from phimai.persistence import runs as repo
from phimai.persistence.billing import QuoteRow
from phimai.persistence.database import DatabaseEngine, DbConnection
from phimai.persistence.rls import user_scope

logger = logging.getLogger("phimai.orchestration")

RECURSION_LIMIT = 60  # far above one segment's steps; stops a runaway loop
ADVANCE_MAX_ATTEMPTS = 10  # lease contention is retried, with backoff
LEASE_BUSY_RETRY_SECONDS = 5.0
OPEN_STATUSES = frozenset({"preproduction", "awaiting_approval"})


def _fingerprint(payload: Mapping[str, object]) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


@dataclass(frozen=True, slots=True)
class RunView:
    run: repo.RunRow
    events: list[repo.EventRow]
    plan: repo.PlanRow | None
    report: repo.ReportRow | None
    quote: QuoteRow | None


class RunService:
    def __init__(
        self,
        engine: DatabaseEngine,
        billing: BillingService,
        jobs: JobQueue,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._engine = engine
        self._billing = billing
        self._jobs = jobs
        self._clock = clock

    async def start_preproduction(
        self, owner_id: UUID, project_id: UUID, brief: FilmBrief, idempotency_key: str
    ) -> repo.RunRow:
        fingerprint = _fingerprint({"project": str(project_id), **brief.model_dump(mode="json")})
        async with user_scope(self._engine, owner_id) as conn:
            run_id = uuid4()
            existing = await self._claim(
                conn, owner_id, "runs.preproduction", idempotency_key, fingerprint, run_id
            )
            if existing is not None:
                return await self._require_run(conn, existing)
            if await projects_repo.get_project(conn, project_id, lock=True) is None:
                raise NotFoundError("project not visible")
            run = await repo.insert_run(
                conn,
                run_id=run_id,
                owner_id=owner_id,
                project_id=project_id,
                brief=brief.model_dump(mode="json"),
            )
            if run is None:
                raise InvalidStateError("the project already has an active run")
            priced = catalog.price_preproduction()
            quote = await self._billing.issue_quote_in(
                conn, owner_id, project_id, priced, plan_version=0
            )
            hold = await self._billing.approve_quote_in(
                conn,
                owner_id,
                quote.id,
                expected_total=quote.total,
                expected_pricing_version=quote.pricing_version,
            )
            await repo.set_preproduction_hold(conn, run_id, hold.id)
            await self._jobs.enqueue(
                conn,
                owner_id=owner_id,
                task_type=ORCHESTRATION_ADVANCE_RUN,
                subject_id=run_id,
                project_id=project_id,
                max_attempts=ADVANCE_MAX_ATTEMPTS,
            )
            return await self._require_run(conn, run_id)

    async def approve(
        self,
        owner_id: UUID,
        run_id: UUID,
        *,
        quote_id: UUID,
        plan_version: int,
        expected_total: int,
        pricing_version: str,
        idempotency_key: str,
    ) -> repo.DecisionRow:
        payload = {
            "run": str(run_id),
            "quote": str(quote_id),
            "plan": plan_version,
            "total": expected_total,
            "pricing": pricing_version,
        }
        async with user_scope(self._engine, owner_id) as conn:
            decision_id = uuid4()
            existing = await self._claim(
                conn, owner_id, "runs.approve", idempotency_key, _fingerprint(payload), decision_id
            )
            if existing is not None:
                return await self._require_decision(conn, existing)
            run = await self._open_run(conn, run_id, {"awaiting_approval"})
            if run.quote_id != quote_id or run.plan_version != plan_version:
                raise QuoteChangedError("the plan or quote changed since it was shown")
            hold = await self._billing.approve_quote_in(
                conn,
                owner_id,
                quote_id,
                expected_total=expected_total,
                expected_pricing_version=pricing_version,
            )
            await self._decide(
                conn,
                owner_id,
                run,
                decision_id,
                "approve",
                quote_id=quote_id,
                plan_version=plan_version,
                hold_id=hold.id,
            )
            await repo.set_approval(conn, run_id, quote_id=quote_id, production_hold_id=hold.id)
            return await self._require_decision(conn, decision_id)

    async def revise(
        self, owner_id: UUID, run_id: UUID, feedback: str, idempotency_key: str
    ) -> repo.DecisionRow:
        payload = {"run": str(run_id), "feedback": feedback}
        async with user_scope(self._engine, owner_id) as conn:
            decision_id = uuid4()
            existing = await self._claim(
                conn, owner_id, "runs.revise", idempotency_key, _fingerprint(payload), decision_id
            )
            if existing is not None:
                return await self._require_decision(conn, existing)
            run = await self._open_run(conn, run_id, {"awaiting_approval"})
            await self._decide(conn, owner_id, run, decision_id, "revise", feedback=feedback)
            return await self._require_decision(conn, decision_id)

    async def cancel(self, owner_id: UUID, run_id: UUID, idempotency_key: str) -> repo.DecisionRow:
        async with user_scope(self._engine, owner_id) as conn:
            decision_id = uuid4()
            existing = await self._claim(
                conn,
                owner_id,
                "runs.cancel",
                idempotency_key,
                _fingerprint({"run": str(run_id)}),
                decision_id,
            )
            if existing is not None:
                return await self._require_decision(conn, existing)
            run = await self._open_run(conn, run_id, OPEN_STATUSES)
            await self._decide(conn, owner_id, run, decision_id, "cancel")
            return await self._require_decision(conn, decision_id)

    async def requote(self, owner_id: UUID, run_id: UUID) -> QuoteRow:
        """A fresh quote for the same plan after the shown one expired (no graph change)."""
        async with user_scope(self._engine, owner_id) as conn:
            run = await self._open_run(conn, run_id, {"awaiting_approval"})
            if run.plan_version is None:
                raise InvalidStateError("no plan to quote")
            plan = await repo.get_plan(conn, run.project_id, run.plan_version)
            if plan is None:
                raise NotFoundError("plan not visible")
            priced = price_plan(
                FilmPlan.model_validate(plan.plan), voice=bool(run.brief.get("voice", True))
            )
            quote = await self._billing.issue_quote_in(
                conn, owner_id, run.project_id, priced, plan_version=run.plan_version
            )
            await repo.set_approval(conn, run_id, quote_id=quote.id, production_hold_id=None)
            return quote

    async def view(self, owner_id: UUID, run_id: UUID) -> RunView:
        async with user_scope(self._engine, owner_id) as conn:
            run = await repo.get_run(conn, run_id)
            if run is None:
                raise NotFoundError("run not visible")
            events = await repo.list_events(conn, run_id)
            plan = report = None
            if run.plan_version is not None:
                plan = await repo.get_plan(conn, run.project_id, run.plan_version)
                report = await repo.get_report(conn, run_id, run.plan_version)
            quote = await billing_repo.get_quote(conn, run.quote_id) if run.quote_id else None
        return RunView(run=run, events=events, plan=plan, report=report, quote=quote)

    # ---- helpers ------------------------------------------------------------------------------

    async def _claim(
        self,
        conn: DbConnection,
        owner_id: UUID,
        scope: str,
        key: str,
        fingerprint: str,
        resource_id: UUID,
    ) -> UUID | None:
        """None when the key is new; otherwise the resource the key already created."""
        claimed, stored, resource = await billing_repo.claim_idempotency_key(
            conn,
            owner_id=owner_id,
            scope=scope,
            key=key,
            fingerprint=fingerprint,
            resource_id=resource_id,
        )
        if claimed:
            return None
        if stored != fingerprint:
            raise IdempotencyConflictError("key reused with another payload")
        return resource

    async def _open_run(
        self, conn: DbConnection, run_id: UUID, statuses: frozenset[str] | set[str]
    ) -> repo.RunRow:
        run = await repo.get_run(conn, run_id, for_update=True)
        if run is None:
            raise NotFoundError("run not visible")
        if run.status not in statuses:
            raise InvalidStateError(f"run is {run.status}")
        return run

    async def _decide(
        self,
        conn: DbConnection,
        owner_id: UUID,
        run: repo.RunRow,
        decision_id: UUID,
        kind: str,
        *,
        quote_id: UUID | None = None,
        plan_version: int | None = None,
        hold_id: UUID | None = None,
        feedback: str | None = None,
    ) -> None:
        inserted = await repo.insert_decision(
            conn,
            decision_id=decision_id,
            owner_id=owner_id,
            run_id=run.id,
            kind=kind,
            quote_id=quote_id,
            plan_version=plan_version,
            hold_id=hold_id,
            feedback=feedback,
        )
        if not inserted:
            raise InvalidStateError("a decision for this run is already pending")
        await self._jobs.enqueue(
            conn,
            owner_id=owner_id,
            task_type=ORCHESTRATION_ADVANCE_RUN,
            subject_id=decision_id,
            project_id=run.project_id,
            max_attempts=ADVANCE_MAX_ATTEMPTS,
        )

    @staticmethod
    async def _require_run(conn: DbConnection, run_id: UUID) -> repo.RunRow:
        run = await repo.get_run(conn, run_id)
        if run is None:
            raise NotFoundError("run not visible")
        return run

    @staticmethod
    async def _require_decision(conn: DbConnection, decision_id: UUID) -> repo.DecisionRow:
        decision = await repo.get_decision(conn, decision_id)
        if decision is None:
            raise NotFoundError("decision not visible")
        return decision


class RunAdvancer:
    def __init__(self, deps: FilmDeps, conninfo: str) -> None:
        self._deps = deps
        self._conninfo = conninfo
        self._lease_seconds = lease_seconds_for(ORCHESTRATION_ADVANCE_RUN)

    async def advance(self, context: OperationContext) -> str:
        owner = context.owner_id
        engine = self._deps.engine
        async with user_scope(engine, owner) as conn:
            run = await repo.get_run(conn, context.subject_id)
            decision = None
            if run is None:
                decision = await repo.get_decision(conn, context.subject_id)
                if decision is None:
                    raise NotFoundError("run or decision not visible")
                run = await repo.get_run(conn, decision.run_id)
            if run is None:
                raise NotFoundError("run not visible")
            fence = await repo.acquire_lease(conn, run.id, self._lease_seconds)
            # Read again under the lease: another operation may have ended the run meanwhile.
            current = await repo.get_run(conn, run.id) if fence is not None else None
        if fence is None:
            raise RetryLater("run_busy", LEASE_BUSY_RETRY_SECONDS)
        try:
            if current is None:
                raise NotFoundError("run not visible")
            return await self._invoke(context, current, decision, fence)
        finally:
            async with user_scope(engine, owner) as conn:
                await repo.release_lease(conn, run.id, fence)

    async def _invoke(
        self,
        context: OperationContext,
        run: repo.RunRow,
        decision: repo.DecisionRow | None,
        fence: int,
    ) -> str:
        config: Any = {
            "configurable": {
                "thread_id": str(run.id),
                "fence": fence,
                "operation_id": str(context.operation_id),
            },
            "recursion_limit": RECURSION_LIMIT,
        }
        async with open_checkpointer(self._conninfo) as saver:
            graph = build_film_graph(self._deps).compile(checkpointer=saver)
            snapshot = await graph.aget_state(config)
            if snapshot.next and not snapshot.interrupts:  # a crashed segment: finish it first
                await graph.ainvoke(None, config, durability="sync")
                snapshot = await graph.aget_state(config)
            if decision is None:
                if not snapshot.values:
                    if run.status != "preproduction":
                        return "idle"  # ended (cancelled) before the graph started
                    start: FilmState = {
                        "run_id": str(run.id),
                        "owner_id": str(run.owner_id),
                        "project_id": str(run.project_id),
                    }
                    await graph.ainvoke(start, config, durability="sync")
                    return "started"
                return "recovered" if snapshot.next else "idle"
            if decision.status != "pending":
                return "duplicate"
            if not snapshot.values and decision.kind == "cancel":
                await self._cancel_unstarted(run, decision, fence)
                return "cancelled"
            waiting = any(
                isinstance(i.value, dict) and i.value.get("kind") == "approval"
                for i in snapshot.interrupts
            )
            if not waiting:
                await self._void(run, decision)
                return "void"
            resume = {"kind": decision.kind, "decision_id": str(decision.id)}
            await graph.ainvoke(Command(resume=resume), config, durability="sync")
            return f"resumed_{decision.kind}"

    async def _cancel_unstarted(
        self, run: repo.RunRow, decision: repo.DecisionRow, fence: int
    ) -> None:
        """A cancel that arrives before the graph started: end the run, nothing planned or charged.

        The hold is released first: if the worker dies before the status changes, a retried
        cancel finds the hold closed (a no-op) and a graph started meanwhile charges nothing.
        """
        owner = run.owner_id
        if run.preproduction_hold_id is not None:
            await self._deps.billing.close_hold(owner, run.preproduction_hold_id)
        async with user_scope(self._deps.engine, owner) as conn:
            await repo.fenced_update(
                conn,
                run.id,
                fence,
                status="cancelled",
                plan_version=None,
                quote_id=None,
                failure_note=None,
            )
            await repo.finish_decision(conn, decision.id, "applied")
            await repo.add_event(
                conn,
                owner_id=owner,
                run_id=run.id,
                step="cancelled",
                attempt=1,
                state="done",
                detail="",
            )

    async def _void(self, run: repo.RunRow, decision: repo.DecisionRow) -> None:
        """The graph is no longer waiting for this answer: drop it and free its hold."""
        async with user_scope(self._deps.engine, run.owner_id) as conn:
            await repo.finish_decision(conn, decision.id, "void")
        if decision.hold_id is not None:
            await self._deps.billing.close_hold(run.owner_id, decision.hold_id)
        logger.warning("run decision voided", extra={"fields": {"run_id": str(run.id)}})


class RunPurger:
    """Delete a project's graph checkpoints before the project's rows are purged."""

    def __init__(self, engine: DatabaseEngine) -> None:
        self._engine = engine

    async def purge(self, owner_id: UUID, project_id: UUID) -> int:
        async with user_scope(self._engine, owner_id) as conn:
            run_ids = await repo.project_run_ids(conn, project_id)
            if run_ids:
                await repo.delete_checkpoints(conn, [str(run_id) for run_id in run_ids])
        return len(run_ids)
