"""FilmGraph against real PostgreSQL and the real LangGraph checkpointer (P07, ADR 0014).

Acceptance (handouts §17): approval interrupt and resume across a process restart; bounded
repair; version pinning. Each ``advance`` builds a fresh graph with a fresh checkpointer
connection, as a restarted worker would; state comes back only from PostgreSQL.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from phimai.agents.director import Director
from phimai.agents.mock import MockPlanningModel
from phimai.agents.ports import AgentContext, PlanningModel
from phimai.agents.schemas import FilmBrief, FilmPlan, PlanIssue
from phimai.agents.verifier import Verifier
from phimai.billing.payments import MockPaymentProvider
from phimai.billing.service import BillingPolicy, BillingService
from phimai.core.config import Settings
from phimai.core.errors import (
    IdempotencyConflictError,
    InsufficientCreditError,
    InvalidStateError,
    NotFoundError,
    QuoteChangedError,
)
from phimai.execution.jobs import JobQueue, OperationContext, RetryLater
from phimai.execution.task_names import ORCHESTRATION_ADVANCE_RUN
from phimai.memory.writer import MemoryWriter
from phimai.orchestration.graph import FilmDeps
from phimai.orchestration.runs import RunAdvancer, RunPurger, RunService
from phimai.persistence import runs as runs_repo
from phimai.persistence.rls import user_scope
from phimai.persistence.runs import RunRow, StaleLeaseError
from phimai.projects.service import ProjectService
from phimai.security.content_policy import BasicContentPolicy
from phimai.security.gateway import ZeroCostGate

pytestmark = pytest.mark.integration

SECRET = "f" * 48
BRIEF = FilmBrief(
    title="Đêm Trung thu",
    idea=(
        "Hai chị em đi tìm con mèo lạc ở phố Hàng Mã. Đèn lồng sáng khắp phố. Cuối cùng mèo về nhà."
    ),
    target_seconds=45,
)


def _stretched(plan: FilmPlan) -> FilmPlan:
    """Every scene 20 s long: far over a 45-second target, so the Verifier refuses it."""
    return plan.model_copy(
        update={"scenes": tuple(s.model_copy(update={"seconds": 20}) for s in plan.scenes)}
    )


class TooLong(MockPlanningModel):
    """Always drafts scenes too long: every attempt is refused."""

    async def draft_plan(
        self,
        ctx: AgentContext,
        brief: FilmBrief,
        *,
        memory: str,
        feedback: tuple[PlanIssue, ...],
        revision_note: str | None,
    ) -> FilmPlan:
        plan = await super().draft_plan(
            ctx, brief, memory=memory, feedback=feedback, revision_note=revision_note
        )
        return _stretched(plan)


class FixedOnFeedback(MockPlanningModel):
    """Wrong first, right once the Verifier's feedback arrives."""

    async def draft_plan(
        self,
        ctx: AgentContext,
        brief: FilmBrief,
        *,
        memory: str,
        feedback: tuple[PlanIssue, ...],
        revision_note: str | None,
    ) -> FilmPlan:
        plan = await super().draft_plan(
            ctx, brief, memory=memory, feedback=feedback, revision_note=revision_note
        )
        return plan if feedback else _stretched(plan)


class Crashing(MockPlanningModel):
    """The worker dies while the Director is planning."""

    async def draft_plan(
        self,
        ctx: AgentContext,
        brief: FilmBrief,
        *,
        memory: str,
        feedback: tuple[PlanIssue, ...],
        revision_note: str | None,
    ) -> FilmPlan:
        raise RuntimeError("worker killed")


@dataclass
class Env:
    runtime: AsyncEngine
    billing: BillingService
    provider: MockPaymentProvider
    runs: RunService
    conninfo: str

    def advancer(self, model: PlanningModel | None = None) -> RunAdvancer:
        model = model or MockPlanningModel(ZeroCostGate())
        deps = FilmDeps(
            engine=self.runtime,
            director=Director(model, None),
            verifier=Verifier(model),
            billing=self.billing,
            writer=MemoryWriter(self.runtime),
            policy=BasicContentPolicy(),
        )
        return RunAdvancer(deps, self.conninfo)

    async def advance(self, user: UUID, subject: UUID, model: PlanningModel | None = None) -> str:
        context = OperationContext(
            operation_id=uuid4(),
            owner_id=user,
            project_id=None,
            subject_id=subject,
            task_type=ORCHESTRATION_ADVANCE_RUN,
            attempt=1,
            max_attempts=10,
            fence=1,
            expected_version=None,
        )
        return await self.advancer(model).advance(context)

    async def topup(self, user: UUID) -> None:
        order = await self.billing.create_order(user, "goi-500k", f"key-{uuid4().hex}")
        headers, body = self.provider.simulate(
            code=order.code, amount_vnd=order.amount_vnd, now=order.created_at
        )
        payment = self.provider.verify_callback(headers, body, now=order.created_at)
        await self.billing.apply_payment(payment)

    async def start(self, user: UUID, brief: FilmBrief = BRIEF) -> RunRow:
        project = (await ProjectService(self.runtime, None).create_project(user, brief.title)).id
        return await self.runs.start_preproduction(user, project, brief, f"key-{uuid4().hex}")

    async def to_approval(self, user: UUID) -> RunRow:
        await self.topup(user)
        run = await self.start(user)
        assert await self.advance(user, run.id) == "started"
        return run


@pytest.fixture
def env(runtime: AsyncEngine, settings: Settings) -> Env:
    policy = BillingPolicy(
        order_ttl=timedelta(minutes=15),
        quote_ttl=timedelta(minutes=15),
        user_daily_cap=7000,
        company_daily_cap_micros=0,
        timezone=ZoneInfo("Asia/Ho_Chi_Minh"),
    )
    provider = MockPaymentProvider(SECRET)
    billing = BillingService(runtime, policy, provider)
    return Env(
        runtime=runtime,
        billing=billing,
        provider=provider,
        runs=RunService(runtime, billing, JobQueue()),
        conninfo=settings.database_url.get_secret_value().replace(
            "postgresql+psycopg://", "postgresql://", 1
        ),
    )


async def balance(env: Env, user: UUID) -> tuple[int, int]:
    b = await env.billing.balance(user)
    return b.balance, b.held


# ---- the approval interrupt -------------------------------------------------------------------


async def test_preproduction_waits_for_approval_and_resumes_after_a_restart(
    env: Env, two_users: tuple[UUID, UUID], owner: AsyncEngine
) -> None:
    alice, _ = two_users
    await env.topup(alice)
    run = await env.start(alice)
    assert run.status == "preproduction"
    assert await balance(env, alice) == (6500, 40)  # the preproduction fee is held
    assert await env.advance(alice, run.id) == "started"

    view = await env.runs.view(alice, run.id)
    assert view.run.status == "awaiting_approval"
    assert view.plan is not None
    assert (view.plan.version, view.plan.status) == (1, "verified")
    assert view.report is not None
    assert view.report.approved
    assert view.quote is not None
    assert view.quote.plan_version == 1
    assert await balance(env, alice) == (6460, 0)  # plan delivered: the fee is charged, once
    done = {e.step for e in view.events if e.state == "done"}
    assert {"validate", "director", "verifier", "persist", "quote"} <= done
    async with owner.connect() as conn:
        saved = await conn.scalar(
            text("SELECT count(*) FROM checkpoints WHERE thread_id = :t"), {"t": str(run.id)}
        )
    assert saved > 0

    # A new advancer, graph and checkpointer connection: what a restarted worker has.
    quote = view.quote

    async def approve() -> runs_repo.DecisionRow:
        return await env.runs.approve(
            alice,
            run.id,
            quote_id=quote.id,
            plan_version=1,
            expected_total=quote.total,
            pricing_version=quote.pricing_version,
            idempotency_key="approve-0001",
        )

    decision = await approve()
    again = await approve()
    assert again.id == decision.id
    assert await balance(env, alice) == (6460, quote.total)  # the production hold, once
    assert await env.advance(alice, decision.id) == "resumed_approve"
    assert await env.advance(alice, decision.id) == "duplicate"  # a redelivered event

    after = await env.runs.view(alice, run.id)
    assert after.run.status == "producing"
    assert after.plan is not None
    assert after.plan.status == "approved"
    assert after.plan.production is not None
    assert after.plan.production["waves"]
    async with user_scope(env.runtime, alice) as conn:
        applied = await runs_repo.get_decision(conn, decision.id)
    assert applied is not None
    assert applied.status == "applied"


async def test_revise_replans_and_requires_the_new_quote(
    env: Env, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    run = await env.to_approval(alice)
    first = await env.runs.view(alice, run.id)
    assert first.quote is not None
    decision = await env.runs.revise(alice, run.id, "Thêm cảnh mưa ở cuối.", "revise-0001")
    assert await env.advance(alice, decision.id) == "resumed_revise"
    second = await env.runs.view(alice, run.id)
    assert second.run.status == "awaiting_approval"
    assert second.plan is not None
    assert second.plan.version == 2
    assert "mưa" in second.plan.plan["logline"]
    assert second.quote is not None
    assert second.quote.id != first.quote.id
    with pytest.raises(QuoteChangedError):  # the old quote and plan are pinned out
        await env.runs.approve(
            alice,
            run.id,
            quote_id=first.quote.id,
            plan_version=1,
            expected_total=first.quote.total,
            pricing_version=first.quote.pricing_version,
            idempotency_key="approve-old-01",
        )
    assert await balance(env, alice) == (6460, 0)  # a revision is not charged again


async def test_cancel_ends_the_run_and_frees_the_project(
    env: Env, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    run = await env.to_approval(alice)
    decision = await env.runs.cancel(alice, run.id, "cancel-0001")
    assert await env.advance(alice, decision.id) == "resumed_cancel"
    assert (await env.runs.view(alice, run.id)).run.status == "cancelled"
    assert await balance(env, alice) == (6460, 0)
    again = await env.runs.start_preproduction(alice, run.project_id, BRIEF, "start-again-01")
    assert again.status == "preproduction"


async def test_a_cancel_before_the_graph_starts_ends_the_run_without_charge(
    env: Env, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    await env.topup(alice)
    run = await env.start(alice)
    decision = await env.runs.cancel(alice, run.id, "cancel-early-01")
    assert await env.advance(alice, decision.id) == "cancelled"  # its operation came first
    assert await env.advance(alice, run.id) == "idle"  # the queued start plans nothing
    assert await env.advance(alice, decision.id) == "duplicate"
    view = await env.runs.view(alice, run.id)
    assert view.run.status == "cancelled"
    assert view.plan is None
    assert await balance(env, alice) == (6500, 0)  # nothing delivered, nothing charged


async def test_a_decision_the_graph_no_longer_waits_for_is_voided(
    env: Env, two_users: tuple[UUID, UUID], owner: AsyncEngine
) -> None:
    alice, _ = two_users
    await env.topup(alice)
    run = await env.start(alice)
    decision = await env.runs.cancel(alice, run.id, "cancel-late-01")
    await env.advance(alice, run.id, TooLong(ZeroCostGate()))  # the run ends before the cancel
    assert await env.advance(alice, decision.id) == "void"
    assert (await env.runs.view(alice, run.id)).run.status == "needs_review"
    async with owner.connect() as conn:
        status = await conn.scalar(
            text("SELECT status FROM run_decisions WHERE id = :d"), {"d": decision.id}
        )
    assert status == "void"
    assert await balance(env, alice) == (6500, 0)


async def test_another_user_cannot_see_or_act_on_a_run(
    env: Env, two_users: tuple[UUID, UUID]
) -> None:
    alice, bob = two_users
    run = await env.to_approval(alice)
    with pytest.raises(NotFoundError):
        await env.runs.view(bob, run.id)
    with pytest.raises(NotFoundError):
        await env.runs.revise(bob, run.id, "Của tôi.", "revise-bob-01")
    with pytest.raises(NotFoundError):
        await env.runs.cancel(bob, run.id, "cancel-bob-01")
    with pytest.raises(NotFoundError):
        await env.runs.requote(bob, run.id)
    with pytest.raises(NotFoundError):  # the worker acts as the operation's owner
        await env.advance(bob, run.id)
    assert (await env.runs.view(alice, run.id)).run.status == "awaiting_approval"


# ---- bounded repair ---------------------------------------------------------------------------


async def test_repair_is_bounded_and_a_failed_plan_is_not_charged(
    env: Env, two_users: tuple[UUID, UUID], owner: AsyncEngine
) -> None:
    alice, _ = two_users
    await env.topup(alice)
    run = await env.start(alice)
    await env.advance(alice, run.id, TooLong(ZeroCostGate()))
    view = await env.runs.view(alice, run.id)
    assert view.run.status == "needs_review"
    assert view.run.failure_note
    assert view.run.plan_version == 3  # the first attempt and two repairs
    assert await balance(env, alice) == (6500, 0)  # nothing delivered: the fee is released
    async with owner.connect() as conn:
        reports = await conn.scalar(
            text("SELECT count(*) FROM quality_reports WHERE run_id = :r AND NOT approved"),
            {"r": run.id},
        )
    assert reports == 3


async def test_a_repair_that_works_reaches_approval(env: Env, two_users: tuple[UUID, UUID]) -> None:
    alice, _ = two_users
    await env.topup(alice)
    run = await env.start(alice)
    await env.advance(alice, run.id, FixedOnFeedback(ZeroCostGate()))
    view = await env.runs.view(alice, run.id)
    assert view.run.status == "awaiting_approval"
    assert view.run.plan_version == 2
    assert view.report is not None
    assert view.report.approved


async def test_content_policy_refuses_before_any_planning(
    env: Env, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    await env.topup(alice)
    blocked = BRIEF.model_copy(update={"idea": "Một bộ phim khiêu dâm ngắn trong căn phòng tối."})
    run = await env.start(alice, blocked)
    await env.advance(alice, run.id)
    view = await env.runs.view(alice, run.id)
    assert (view.run.status, view.run.plan_version) == ("failed", None)
    assert await balance(env, alice) == (6500, 0)


# ---- one invocation per run, crash recovery, checkpoints ----------------------------------


async def test_one_graph_invocation_per_run(env: Env, two_users: tuple[UUID, UUID]) -> None:
    alice, _ = two_users
    await env.topup(alice)
    run = await env.start(alice)
    async with user_scope(env.runtime, alice) as conn:
        fence = await runs_repo.acquire_lease(conn, run.id, 60)
    assert fence is not None
    with pytest.raises(RetryLater):
        await env.advance(alice, run.id)
    with pytest.raises(StaleLeaseError):  # a writer with an older fence is refused
        async with user_scope(env.runtime, alice) as conn:
            await runs_repo.fenced_update(
                conn,
                run.id,
                fence - 1,
                status="failed",
                plan_version=None,
                quote_id=None,
                failure_note=None,
            )
    async with user_scope(env.runtime, alice) as conn:
        await runs_repo.release_lease(conn, run.id, fence)
    assert await env.advance(alice, run.id) == "started"


async def test_a_crashed_segment_continues_from_its_checkpoint(
    env: Env, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    await env.topup(alice)
    run = await env.start(alice)
    with pytest.raises(RuntimeError, match="worker killed"):
        await env.advance(alice, run.id, Crashing(ZeroCostGate()))
    assert await env.advance(alice, run.id) == "recovered"
    view = await env.runs.view(alice, run.id)
    assert view.run.status == "awaiting_approval"
    assert view.run.plan_version == 1  # the replayed Director wrote its plan once
    assert [e.step for e in view.events].count("validate") == 1  # not run again


async def test_checkpoints_hold_ids_and_statuses_not_documents(
    env: Env, two_users: tuple[UUID, UUID], owner: AsyncEngine
) -> None:
    alice, _ = two_users
    run = await env.to_approval(alice)
    view = await env.runs.view(alice, run.id)
    assert view.plan is not None
    async with owner.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT checkpoint::text AS c, NULL::bytea AS b FROM checkpoints "
                "WHERE thread_id = :t "
                "UNION ALL SELECT NULL, blob FROM checkpoint_blobs WHERE thread_id = :t "
                "UNION ALL SELECT NULL, blob FROM checkpoint_writes WHERE thread_id = :t"
            ),
            {"t": str(run.id)},
        )
        stored = [(row.c or "") + (row.b or b"").decode("utf-8", "ignore") for row in rows]
    everything = "\n".join(stored)
    assert stored
    assert BRIEF.idea[:30] not in everything
    assert view.plan.plan["logline"][:30] not in everything
    assert max(len(item) for item in stored) < 8192


# ---- version pinning and decisions --------------------------------------------------------


async def test_approval_binds_the_exact_quote_and_one_pending_decision(
    env: Env, two_users: tuple[UUID, UUID]
) -> None:
    alice, bob = two_users
    run = await env.to_approval(alice)
    view = await env.runs.view(alice, run.id)
    assert view.quote is not None
    q = view.quote

    async def approve(user: UUID, key: str, **change: object) -> object:
        values: dict[str, object] = {
            "quote_id": q.id,
            "plan_version": 1,
            "expected_total": q.total,
            "pricing_version": q.pricing_version,
        }
        values.update(change)
        return await env.runs.approve(user, run.id, idempotency_key=key, **values)  # type: ignore[arg-type]

    with pytest.raises(QuoteChangedError):
        await approve(alice, "approve-x-01", expected_total=q.total + 1)
    with pytest.raises(QuoteChangedError):
        await approve(alice, "approve-x-02", plan_version=2)
    with pytest.raises(NotFoundError):
        await approve(bob, "approve-x-03")
    await env.runs.revise(alice, run.id, "Ngắn gọn hơn.", "revise-x-01")
    with pytest.raises(InvalidStateError):  # one pending decision at a time
        await env.runs.cancel(alice, run.id, "cancel-x-01")
    with pytest.raises(IdempotencyConflictError):
        await env.runs.revise(alice, run.id, "Khác đi.", "revise-x-01")
    assert (await balance(env, alice))[1] == 0  # no production hold was taken


async def test_one_active_run_per_project_and_credit_is_checked_first(
    env: Env, two_users: tuple[UUID, UUID]
) -> None:
    alice, bob = two_users
    with pytest.raises(InsufficientCreditError):  # no credits: nothing is created
        await env.start(bob)
    await env.topup(alice)
    run = await env.start(alice)
    with pytest.raises(InvalidStateError):
        await env.runs.start_preproduction(alice, run.project_id, BRIEF, "start-second-01")
    with pytest.raises(NotFoundError):
        await env.runs.view(bob, run.id)


async def test_purging_a_project_removes_its_checkpoints(
    env: Env, two_users: tuple[UUID, UUID], owner: AsyncEngine
) -> None:
    alice, _ = two_users
    run = await env.to_approval(alice)
    assert await RunPurger(env.runtime).purge(alice, run.project_id) == 1
    async with owner.connect() as conn:
        left = await conn.scalar(
            text("SELECT count(*) FROM checkpoints WHERE thread_id = :t"), {"t": str(run.id)}
        )
    assert left == 0
