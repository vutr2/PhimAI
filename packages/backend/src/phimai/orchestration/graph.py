"""FilmGraph: preproduction, owner approval, production planning (P07, ADR 0014; handouts §8).

- validate → director → verifier
- verifier: approved → persist → quote → approval; repair → director (at most MAX_REPAIRS);
  exhausted → fail
- approval: approve → producer → media; revise → revise → director; cancel → cancelled

Rules for every node, since LangGraph may replay one after a crash:

- **State is small and primitive.** Run, project and owner IDs, counters, the plan version,
  the quote ID and the last decision. Plans, reports and memory live in PostgreSQL.
- **Every write is idempotent.** A plan is keyed by (run, attempt), a report by (run, version),
  an event by (run, step, attempt, state). Memory writes reuse identical content, billing calls
  are keyed by operation and call, and run status changes are fenced by the run's lease.
- **``approval`` and ``media`` only call ``interrupt``.** LangGraph re-executes an interrupted
  node from its start on resume, so a side effect there would run twice.

The production hold is taken by the approval API, in the same transaction as the decision
(atomic hold). ``producer`` only plans the media. Generation is P08: ``media`` waits for its
completion events.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, TypedDict
from uuid import UUID

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from phimai.agents.director import Director
from phimai.agents.ports import AgentContext, AgentOutputError
from phimai.agents.producer import build_production
from phimai.agents.schemas import FilmBrief, FilmPlan, PlanIssue
from phimai.agents.verifier import Verifier
from phimai.billing import catalog
from phimai.billing.service import BillingService
from phimai.memory.schemas import ContextKind, ContextWrite, Fact
from phimai.memory.writer import MemoryWriter
from phimai.persistence import runs as repo
from phimai.persistence.database import DatabaseEngine
from phimai.persistence.rls import user_scope
from phimai.security.content_policy import ContentPolicy

MAX_REPAIRS = 2  # Director attempts after the first one (handouts §8: default 2)
PLAN_SUBJECT = "plan"
NOTES = {
    "rejected": "Ý tưởng chưa phù hợp chính sách nội dung. Vui lòng chỉnh lại ý tưởng.",
    "exhausted": "Kế hoạch chưa đạt yêu cầu sau nhiều lần thử. Hãy chỉnh ý tưởng rồi thử lại.",
}


class FilmState(TypedDict, total=False):
    run_id: str
    owner_id: str
    project_id: str
    attempt: int  # Director attempts so far in this run
    repairs: int  # repairs used since the last owner decision
    plan_version: int
    verdict: str  # "" | approved | repair | exhausted | agent_failed
    outcome: str  # "" | rejected | exhausted
    quote_id: str
    decision: str  # approve | revise | cancel
    decision_id: str
    revise_decision_id: str


@dataclass(frozen=True, slots=True)
class FilmDeps:
    engine: DatabaseEngine
    director: Director
    verifier: Verifier
    billing: BillingService
    writer: MemoryWriter
    policy: ContentPolicy
    max_repairs: int = MAX_REPAIRS


def render_plan(plan: FilmPlan) -> str:
    lines = [f"Logline: {plan.logline}", f"Khung hình {plan.aspect_ratio}, {plan.target_seconds}s"]
    lines += [f"Nhân vật {c.name} ({c.id}): {c.role}; {c.appearance}" for c in plan.characters]
    for scene in plan.scenes:
        lines.append(f"Cảnh {scene.index} ({scene.seconds}s, {scene.camera}): {scene.description}")
        lines += [f"  {line.speaker}: {line.text}" for line in scene.dialogue]
    return "\n".join(lines)


def price_plan(plan: FilmPlan, *, voice: bool) -> catalog.PricedQuote:
    """Production quote for a plan: per second of the planned film (ADR 0015)."""
    return catalog.price_production(
        seconds=sum(scene.seconds for scene in plan.scenes), scenes=len(plan.scenes), voice=voice
    )


def plan_facts(plan: FilmPlan) -> tuple[Fact, ...]:
    facts = []
    for character in plan.characters:
        subject = f"character:{character.id}"
        facts += [
            Fact(subject=subject, attribute="name", value=character.name),
            Fact(subject=subject, attribute="appearance", value=character.appearance),
            Fact(subject=subject, attribute="voice", value=character.voice),
        ]
    return tuple(facts)


class _Nodes:
    def __init__(self, deps: FilmDeps) -> None:
        self.deps = deps

    # ---- helpers ------------------------------------------------------------------------------

    @staticmethod
    def _ids(state: FilmState) -> tuple[UUID, UUID, UUID]:
        return UUID(state["owner_id"]), UUID(state["project_id"]), UUID(state["run_id"])

    @staticmethod
    def _lease(config: RunnableConfig) -> tuple[int, UUID]:
        configurable = config.get("configurable", {})
        return int(configurable["fence"]), UUID(str(configurable["operation_id"]))

    async def _run(self, owner: UUID, run_id: UUID) -> repo.RunRow:
        async with user_scope(self.deps.engine, owner) as conn:
            run = await repo.get_run(conn, run_id)
        if run is None:
            raise LookupError("run not visible")
        return run

    async def _plan(self, owner: UUID, project: UUID, version: int) -> repo.PlanRow:
        async with user_scope(self.deps.engine, owner) as conn:
            plan = await repo.get_plan(conn, project, version)
        if plan is None:
            raise LookupError("plan not visible")
        return plan

    async def _event(
        self, owner: UUID, run_id: UUID, step: str, attempt: int, state: str, detail: str = ""
    ) -> None:
        async with user_scope(self.deps.engine, owner) as conn:
            await repo.add_event(
                conn,
                owner_id=owner,
                run_id=run_id,
                step=step,
                attempt=attempt,
                state=state,
                detail=detail,
            )

    async def _status(
        self,
        owner: UUID,
        run_id: UUID,
        fence: int,
        status: str,
        *,
        plan_version: int | None = None,
        quote_id: UUID | None = None,
        note: str | None = None,
        decision_id: str | None = None,
    ) -> None:
        async with user_scope(self.deps.engine, owner) as conn:
            await repo.fenced_update(
                conn,
                run_id,
                fence,
                status=status,
                plan_version=plan_version,
                quote_id=quote_id,
                failure_note=note,
            )
            if decision_id:
                await repo.finish_decision(conn, UUID(decision_id), "applied")

    async def _settle_hold(self, owner: UUID, run_id: UUID, hold_id: UUID, key: str) -> None:
        """Charge a whole hold once for a delivered result (keyed by run and call)."""
        hold = await self.deps.billing.hold(owner, hold_id)
        if hold.status == "closed":
            return
        reservation = await self.deps.billing.reserve(
            owner,
            hold_id=hold_id,
            operation_id=run_id,
            call_key=key,
            provider="phimai",
            kind="service",
            max_credits=hold.amount,
            max_cost_micros=0,
        )
        await self.deps.billing.settle(
            owner, reservation.id, credits=hold.amount, cost_micros=0, units=1, provider_ref=None
        )
        await self.deps.billing.close_hold(owner, hold_id)

    async def _release_hold(self, owner: UUID, hold_id: UUID | None) -> None:
        if hold_id is not None:
            await self.deps.billing.close_hold(owner, hold_id)  # releases what was not charged

    # ---- nodes ------------------------------------------------------------------------------

    async def validate(self, state: FilmState, config: RunnableConfig) -> dict[str, Any]:
        owner, _, run_id = self._ids(state)
        brief = FilmBrief.model_validate((await self._run(owner, run_id)).brief)
        decision = self.deps.policy.check(f"{brief.title}\n{brief.idea}")
        if not decision.allowed:
            await self._event(owner, run_id, "validate", 1, "failed", NOTES["rejected"])
            return {"outcome": "rejected"}
        await self._event(owner, run_id, "validate", 1, "done")
        return {"outcome": ""}

    async def director(self, state: FilmState, config: RunnableConfig) -> dict[str, Any]:
        owner, project, run_id = self._ids(state)
        fence, operation = self._lease(config)
        attempt = state.get("attempt", 0) + 1
        async with user_scope(self.deps.engine, owner) as conn:
            existing = await repo.get_plan_by_attempt(conn, run_id, attempt)
        if existing is not None:  # replay after a crash: the plan of this attempt exists
            return {"attempt": attempt, "plan_version": existing.version, "verdict": ""}
        run = await self._run(owner, run_id)
        brief = FilmBrief.model_validate(run.brief)
        feedback: tuple[PlanIssue, ...] = ()
        if state.get("verdict") in {"repair", "agent_failed"} and state.get("plan_version"):
            async with user_scope(self.deps.engine, owner) as conn:
                report = await repo.get_report(conn, run_id, state["plan_version"])
            if report is not None:
                feedback = tuple(PlanIssue.model_validate(issue) for issue in report.issues)
        revision_note = None
        if state.get("revise_decision_id"):
            async with user_scope(self.deps.engine, owner) as conn:
                decision = await repo.get_decision(conn, UUID(state["revise_decision_id"]))
            revision_note = decision.feedback if decision is not None else None
        await self._event(owner, run_id, "director", attempt, "running")
        ctx = AgentContext(owner, project, run_id, operation, attempt)
        try:
            plan = await self.deps.director.plan(
                ctx, brief, feedback=feedback, revision_note=revision_note
            )
        except AgentOutputError:
            await self._event(owner, run_id, "director", attempt, "failed")
            return {"attempt": attempt, "verdict": "agent_failed"}
        async with user_scope(self.deps.engine, owner) as conn:
            row = await repo.insert_plan(
                conn,
                owner_id=owner,
                project_id=project,
                run_id=run_id,
                attempt=attempt,
                plan=plan.model_dump(mode="json"),
            )
            await repo.fenced_update(
                conn,
                run_id,
                fence,
                status="preproduction",
                plan_version=row.version,
                quote_id=None,
                failure_note=None,
            )
            if state.get("revise_decision_id"):
                await repo.finish_decision(conn, UUID(state["revise_decision_id"]), "applied")
        await self._event(owner, run_id, "director", attempt, "done", f"Phiên bản {row.version}")
        return {"attempt": attempt, "plan_version": row.version, "verdict": ""}

    async def verifier(self, state: FilmState, config: RunnableConfig) -> dict[str, Any]:
        owner, project, run_id = self._ids(state)
        _, operation = self._lease(config)
        attempt = state.get("attempt", 1)
        if state.get("verdict") == "agent_failed":
            return self._repair_or_exhaust(state)
        version = state["plan_version"]
        async with user_scope(self.deps.engine, owner) as conn:
            report = await repo.get_report(conn, run_id, version)
        if report is None:
            await self._event(owner, run_id, "verifier", attempt, "running")
            run = await self._run(owner, run_id)
            brief = FilmBrief.model_validate(run.brief)
            plan = FilmPlan.model_validate((await self._plan(owner, project, version)).plan)
            ctx = AgentContext(owner, project, run_id, operation, attempt)
            result = await self.deps.verifier.review(ctx, brief, plan)
            async with user_scope(self.deps.engine, owner) as conn:
                await repo.insert_report(
                    conn,
                    owner_id=owner,
                    run_id=run_id,
                    plan_version=version,
                    stage="plan",
                    approved=result.approved,
                    issues=[issue.model_dump(mode="json") for issue in result.issues],
                )
                report = await repo.get_report(conn, run_id, version)
            if report is None:  # inserted just above, in this transaction
                raise LookupError("quality report not visible")
            await self._event(
                owner,
                run_id,
                "verifier",
                attempt,
                "done" if report.approved else "failed",
                f"{len(report.issues)} vấn đề",
            )
        if report.approved:
            return {"verdict": "approved"}
        return self._repair_or_exhaust(state)

    def _repair_or_exhaust(self, state: FilmState) -> dict[str, Any]:
        repairs = state.get("repairs", 0)
        if repairs >= self.deps.max_repairs:
            return {"verdict": "exhausted", "outcome": "exhausted"}
        return {"verdict": "repair", "repairs": repairs + 1}

    async def persist(self, state: FilmState, config: RunnableConfig) -> dict[str, Any]:
        owner, project, run_id = self._ids(state)
        _, operation = self._lease(config)
        version = state["plan_version"]
        row = await self._plan(owner, project, version)
        plan = FilmPlan.model_validate(row.plan)
        async with user_scope(self.deps.engine, owner) as conn:
            if row.status == "draft":
                await repo.set_plan_status(conn, row.id, "verified", production=None)
        await self.deps.writer.write(
            owner,
            project,
            ContextWrite(
                kind=ContextKind.DIRECTOR_PLAN,
                subject_key=PLAN_SUBJECT,
                body=render_plan(plan),
                facts=plan_facts(plan),
                approved_by="verifier",
                operation_id=operation,
            ),
        )
        run = await self._run(owner, run_id)
        if run.preproduction_hold_id is not None:  # the plan is delivered: charge it once
            await self._settle_hold(owner, run_id, run.preproduction_hold_id, "preproduction")
        await self._event(owner, run_id, "persist", state.get("attempt", 1), "done")
        return {}

    async def quote(self, state: FilmState, config: RunnableConfig) -> dict[str, Any]:
        owner, project, run_id = self._ids(state)
        fence, _ = self._lease(config)
        version = state["plan_version"]
        run = await self._run(owner, run_id)
        quote = None
        if run.quote_id is not None:
            existing = await self.deps.billing.quote(owner, run.quote_id)
            if existing.plan_version == version and existing.status == "issued":
                quote = existing  # replay: the quote of this plan already exists
        if quote is None:
            plan = FilmPlan.model_validate((await self._plan(owner, project, version)).plan)
            priced = price_plan(plan, voice=bool(run.brief.get("voice", True)))
            quote = await self.deps.billing.issue_quote(
                owner, project, priced, plan_version=version
            )
        await self._status(
            owner, run_id, fence, "awaiting_approval", plan_version=version, quote_id=quote.id
        )
        await self._event(owner, run_id, "quote", state.get("attempt", 1), "done", f"{quote.total}")
        return {"quote_id": str(quote.id)}

    async def approval(self, state: FilmState) -> dict[str, Any]:
        # No side effects: this node re-executes from its start when resumed.
        answer = interrupt(
            {
                "kind": "approval",
                "quote_id": state.get("quote_id"),
                "plan_version": state.get("plan_version"),
            }
        )
        return {"decision": str(answer["kind"]), "decision_id": str(answer["decision_id"])}

    async def revise(self, state: FilmState) -> dict[str, Any]:
        return {"revise_decision_id": state["decision_id"], "repairs": 0, "verdict": ""}

    async def producer(self, state: FilmState, config: RunnableConfig) -> dict[str, Any]:
        owner, project, run_id = self._ids(state)
        fence, operation = self._lease(config)
        version = state["plan_version"]
        row = await self._plan(owner, project, version)
        brief = FilmBrief.model_validate((await self._run(owner, run_id)).brief)
        plan = FilmPlan.model_validate(row.plan)
        production = build_production(brief, plan, version)
        async with user_scope(self.deps.engine, owner) as conn:
            await repo.set_plan_status(
                conn, row.id, "approved", production=production.model_dump(mode="json")
            )
        await self.deps.writer.write(
            owner,
            project,
            ContextWrite(
                kind=ContextKind.DIRECTOR_PLAN,
                subject_key=PLAN_SUBJECT,
                body=render_plan(plan),
                facts=plan_facts(plan),
                approved_by="owner",
                operation_id=operation,
            ),
        )
        await self._status(
            owner,
            run_id,
            fence,
            "producing",
            plan_version=version,
            decision_id=state.get("decision_id"),
        )
        await self._event(
            owner,
            run_id,
            "producer",
            state.get("attempt", 1),
            "done",
            f"{len(production.shots)} cảnh, {len(production.waves)} đợt",
        )
        return {}

    async def media(self, state: FilmState) -> dict[str, Any]:
        # P08: SceneGraph jobs run on the durable queue; their completion events resume here.
        interrupt({"kind": "media", "plan_version": state.get("plan_version")})
        return {}

    async def cancelled(self, state: FilmState, config: RunnableConfig) -> dict[str, Any]:
        owner, _, run_id = self._ids(state)
        fence, _ = self._lease(config)
        run = await self._run(owner, run_id)
        await self._release_hold(owner, run.preproduction_hold_id)
        await self._status(owner, run_id, fence, "cancelled", decision_id=state.get("decision_id"))
        await self._event(owner, run_id, "cancelled", 1, "done")
        return {}

    async def fail(self, state: FilmState, config: RunnableConfig) -> dict[str, Any]:
        owner, _, run_id = self._ids(state)
        fence, _ = self._lease(config)
        outcome = state.get("outcome") or "exhausted"
        run = await self._run(owner, run_id)
        await self._release_hold(owner, run.preproduction_hold_id)  # nothing was delivered
        status = "failed" if outcome == "rejected" else "needs_review"
        await self._status(
            owner, run_id, fence, status, note=NOTES.get(outcome, NOTES["exhausted"])
        )
        await self._event(owner, run_id, "fail", 1, "done", outcome)
        return {}


def _after_validate(state: FilmState) -> Literal["director", "fail"]:
    return "fail" if state.get("outcome") == "rejected" else "director"


def _after_verifier(state: FilmState) -> Literal["persist", "director", "fail"]:
    verdict = state.get("verdict")
    if verdict == "approved":
        return "persist"
    return "director" if verdict == "repair" else "fail"


def _after_approval(state: FilmState) -> Literal["producer", "revise", "cancelled"]:
    decision = state.get("decision")
    if decision == "approve":
        return "producer"
    return "revise" if decision == "revise" else "cancelled"


def build_film_graph(deps: FilmDeps) -> StateGraph[FilmState]:
    nodes = _Nodes(deps)
    graph: StateGraph[FilmState] = StateGraph(FilmState)
    graph.add_node("validate", nodes.validate)
    graph.add_node("director", nodes.director)
    graph.add_node("verifier", nodes.verifier)
    graph.add_node("persist", nodes.persist)
    graph.add_node("quote", nodes.quote)
    graph.add_node("approval", nodes.approval)
    graph.add_node("revise", nodes.revise)
    graph.add_node("producer", nodes.producer)
    graph.add_node("media", nodes.media)
    graph.add_node("cancelled", nodes.cancelled)
    graph.add_node("fail", nodes.fail)
    graph.add_edge(START, "validate")
    graph.add_conditional_edges("validate", _after_validate)
    graph.add_edge("director", "verifier")
    graph.add_conditional_edges("verifier", _after_verifier)
    graph.add_edge("persist", "quote")
    graph.add_edge("quote", "approval")
    graph.add_conditional_edges("approval", _after_approval)
    graph.add_edge("revise", "director")
    graph.add_edge("producer", "media")
    graph.add_edge("media", END)
    graph.add_edge("cancelled", END)
    graph.add_edge("fail", END)
    return graph
