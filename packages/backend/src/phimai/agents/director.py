"""Director: reads project memory, then drafts the structured plan (handouts §8)."""

from __future__ import annotations

from phimai.agents.ports import AgentContext, PlanningModel
from phimai.agents.schemas import FilmBrief, FilmPlan, PlanIssue
from phimai.memory.reader import MemoryReader, RetrievalQuery

MEMORY_QUERY_CHARS = 2000


class Director:
    def __init__(self, model: PlanningModel, reader: MemoryReader | None) -> None:
        self._model = model
        self._reader = reader

    async def plan(
        self,
        ctx: AgentContext,
        brief: FilmBrief,
        *,
        feedback: tuple[PlanIssue, ...] = (),
        revision_note: str | None = None,
    ) -> FilmPlan:
        memory = ""
        if self._reader is not None:
            # Scoped, version-pinned retrieval; rendered as escaped, untrusted data (P05).
            bundle = await self._reader.retrieve(
                ctx.owner_id,
                ctx.project_id,
                RetrievalQuery(text=brief.idea[:MEMORY_QUERY_CHARS]),
                operation_id=ctx.operation_id,
            )
            memory = bundle.render() if bundle.items else ""
        return await self._model.draft_plan(
            ctx, brief, memory=memory, feedback=feedback, revision_note=revision_note
        )
