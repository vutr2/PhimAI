"""Film runs (P07, ADR 0014): preproduction, plan and quote, and the owner's decision.

Long work never runs in the request. Starting preproduction or answering the approval returns
202 with the run or decision, and the worker advances the FilmGraph. Every mutation requires
an ``Idempotency-Key``. Runs are read through RLS, so another user's run is a 404. Approval
binds the exact quote, plan version, total and pricing version that the owner saw.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status
from pydantic import Field

from phimai.agents.schemas import FilmBrief, FilmPlan, PlanIssue, ProductionPlan
from phimai.core.contracts import StrictModel
from phimai.core.errors import DependencyUnavailableError
from phimai.orchestration.runs import RunService
from phimai.persistence.billing import QuoteRow
from phimai.persistence.runs import DecisionRow, RunRow
from phimai_api.auth import CurrentPrincipal
from phimai_api.dependencies import AppContainer, get_container
from phimai_api.routes.payments import IdempotencyKey

router = APIRouter(tags=["runs"])


def get_run_service(container: Annotated[AppContainer, Depends(get_container)]) -> RunService:
    if container.runs is None:
        raise DependencyUnavailableError("run service not wired")
    return container.runs


Runs = Annotated[RunService, Depends(get_run_service)]


class RunOut(StrictModel):
    id: UUID
    project_id: UUID
    status: str
    plan_version: int | None
    quote_id: UUID | None
    failure_note: str | None
    created_at: datetime
    updated_at: datetime


class StepOut(StrictModel):
    step: str
    attempt: int
    state: str
    detail: str
    created_at: datetime


class QuoteLineOut(StrictModel):
    key: str
    label: str
    detail: str
    credits: int


class QuoteOut(StrictModel):
    id: UUID
    kind: str
    plan_version: int
    pricing_version: str
    lines: list[QuoteLineOut]
    retry_reserve: int
    total: int
    status: str
    issued_at: datetime
    expires_at: datetime


class PlanOut(StrictModel):
    version: int
    status: str
    plan: FilmPlan
    production: ProductionPlan | None


class RunDetailOut(RunOut):
    steps: list[StepOut]
    plan: PlanOut | None
    issues: list[PlanIssue]
    quote: QuoteOut | None


class DecisionOut(StrictModel):
    id: UUID
    run_id: UUID
    kind: str
    status: str


class ApproveIn(StrictModel):
    quote_id: UUID
    plan_version: int = Field(ge=1)
    expected_total: int = Field(ge=1)
    pricing_version: str = Field(min_length=1, max_length=40)


class ReviseIn(StrictModel):
    feedback: str = Field(min_length=1, max_length=2000)


def _run_out(run: RunRow) -> RunOut:
    return RunOut(
        id=run.id,
        project_id=run.project_id,
        status=run.status,
        plan_version=run.plan_version,
        quote_id=run.quote_id,
        failure_note=run.failure_note,
        created_at=run.created_at,
        updated_at=run.updated_at,
    )


def _quote_out(quote: QuoteRow) -> QuoteOut:
    return QuoteOut(
        id=quote.id,
        kind=quote.kind,
        plan_version=quote.plan_version,
        pricing_version=quote.pricing_version,
        lines=[QuoteLineOut.model_validate(line) for line in quote.lines],
        retry_reserve=quote.retry_reserve,
        total=quote.total,
        status=quote.status,
        issued_at=quote.issued_at,
        expires_at=quote.expires_at,
    )


def _decision_out(decision: DecisionRow) -> DecisionOut:
    return DecisionOut(
        id=decision.id, run_id=decision.run_id, kind=decision.kind, status=decision.status
    )


@router.post(
    "/projects/{project_id}/preproduction",
    response_model=RunOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_preproduction(
    project_id: UUID,
    brief: FilmBrief,
    principal: CurrentPrincipal,
    runs: Runs,
    idempotency_key: IdempotencyKey,
) -> RunOut:
    return _run_out(
        await runs.start_preproduction(principal.user_id, project_id, brief, idempotency_key)
    )


@router.get("/runs/{run_id}", response_model=RunDetailOut)
async def get_run(run_id: UUID, principal: CurrentPrincipal, runs: Runs) -> RunDetailOut:
    view = await runs.view(principal.user_id, run_id)
    plan = None
    if view.plan is not None:
        plan = PlanOut(
            version=view.plan.version,
            status=view.plan.status,
            plan=FilmPlan.model_validate(view.plan.plan),
            production=(
                ProductionPlan.model_validate(view.plan.production)
                if view.plan.production
                else None
            ),
        )
    return RunDetailOut(
        **_run_out(view.run).model_dump(),
        steps=[
            StepOut(
                step=e.step,
                attempt=e.attempt,
                state=e.state,
                detail=e.detail,
                created_at=e.created_at,
            )
            for e in view.events
        ],
        plan=plan,
        issues=[PlanIssue.model_validate(i) for i in (view.report.issues if view.report else [])],
        quote=_quote_out(view.quote) if view.quote is not None else None,
    )


@router.post(
    "/runs/{run_id}/approve", response_model=DecisionOut, status_code=status.HTTP_202_ACCEPTED
)
async def approve_run(
    run_id: UUID,
    body: ApproveIn,
    principal: CurrentPrincipal,
    runs: Runs,
    idempotency_key: IdempotencyKey,
) -> DecisionOut:
    decision = await runs.approve(
        principal.user_id,
        run_id,
        quote_id=body.quote_id,
        plan_version=body.plan_version,
        expected_total=body.expected_total,
        pricing_version=body.pricing_version,
        idempotency_key=idempotency_key,
    )
    return _decision_out(decision)


@router.post(
    "/runs/{run_id}/revise", response_model=DecisionOut, status_code=status.HTTP_202_ACCEPTED
)
async def revise_run(
    run_id: UUID,
    body: ReviseIn,
    principal: CurrentPrincipal,
    runs: Runs,
    idempotency_key: IdempotencyKey,
) -> DecisionOut:
    return _decision_out(
        await runs.revise(principal.user_id, run_id, body.feedback, idempotency_key)
    )


@router.post(
    "/runs/{run_id}/cancel", response_model=DecisionOut, status_code=status.HTTP_202_ACCEPTED
)
async def cancel_run(
    run_id: UUID, principal: CurrentPrincipal, runs: Runs, idempotency_key: IdempotencyKey
) -> DecisionOut:
    return _decision_out(await runs.cancel(principal.user_id, run_id, idempotency_key))


@router.post("/runs/{run_id}/quote", response_model=QuoteOut)
async def requote_run(run_id: UUID, principal: CurrentPrincipal, runs: Runs) -> QuoteOut:
    """A fresh quote for the same plan, after the one shown has expired."""
    return _quote_out(await runs.requote(principal.user_id, run_id))
