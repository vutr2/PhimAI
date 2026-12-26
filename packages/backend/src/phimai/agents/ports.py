"""What the runtime agents need from a model (P07, ADR 0014).

Agents never import providers. They call a ``PlanningModel``, which is one of two things: the
deterministic mock (local, CI and tests), or ``LLMPlanningModel``, which prompts a language
model through ``security.models.GatedLanguageModel`` (the permission and cost gateway) and
validates its JSON. The composition root picks one from settings.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from phimai.agents.schemas import FilmBrief, FilmPlan, PlanIssue


@dataclass(frozen=True, slots=True)
class AgentContext:
    owner_id: UUID
    project_id: UUID
    run_id: UUID
    operation_id: UUID  # the durable operation advancing the run (provider idempotency)
    attempt: int  # Director attempt within the run: stable across a node's replay


class AgentOutputError(Exception):
    """The model's output stayed unusable after the bounded retries."""


class PlanningModel(Protocol):
    name: str

    async def draft_plan(
        self,
        ctx: AgentContext,
        brief: FilmBrief,
        *,
        memory: str,
        feedback: tuple[PlanIssue, ...],
        revision_note: str | None,
    ) -> FilmPlan: ...

    async def critique(
        self, ctx: AgentContext, brief: FilmBrief, plan: FilmPlan
    ) -> tuple[PlanIssue, ...]: ...
