"""Deterministic planning model for local development, CI and tests (P07, ADR 0014).

The same brief always yields the same plan, in Vietnamese, satisfying every Verifier rule. Each
call is still admitted by the provider gate as a zero-cost mock call, so the accounting path is
the same as for a real model.
"""

from __future__ import annotations

import hashlib
import re

from phimai.agents.ports import AgentContext
from phimai.agents.schemas import (
    DialogueLine,
    FilmBrief,
    FilmPlan,
    PlanCharacter,
    PlanIssue,
    PlanScene,
)
from phimai.security.gateway import CallKind, ProviderCall, ProviderCallGate

_CAST = (
    ("mai", "Mai", "Cô gái trẻ, tóc dài, áo dài trắng", "Nữ, giọng miền Bắc, ấm"),
    ("nam", "Nam", "Chàng trai, tóc ngắn, áo sơ mi xanh", "Nam, giọng miền Nam, trầm"),
    ("lan", "Bà Lan", "Bà cụ tóc bạc, áo bà ba nâu", "Nữ, giọng miền Trung, chậm"),
    ("minh", "Minh", "Cậu bé đội mũ lưỡi trai đỏ", "Nam, giọng trẻ, trong"),
)
_CAMERAS = ("Toàn cảnh", "Trung cảnh", "Cận cảnh", "Góc máy từ trên cao")
_SENTENCE = re.compile(r"[^.!?…]+[.!?…]?")


class MockPlanningModel:
    name = "mock"

    def __init__(self, gate: ProviderCallGate) -> None:
        self._gate = gate

    async def draft_plan(
        self,
        ctx: AgentContext,
        brief: FilmBrief,
        *,
        memory: str,
        feedback: tuple[PlanIssue, ...],
        revision_note: str | None,
    ) -> FilmPlan:
        await self._admit(ctx, brief.idea + (revision_note or ""))
        seed = int.from_bytes(
            hashlib.sha256(f"{brief.model_dump_json()}|{revision_note or ''}".encode()).digest()[
                :4
            ],
            "big",
        )
        count = max(3, min(6, round(brief.target_seconds / 9)))
        base, extra = divmod(brief.target_seconds, count)
        lead, partner = _CAST[seed % 4], _CAST[(seed + 1) % 4]
        characters = (
            PlanCharacter(
                id=lead[0], name=lead[1], role="Nhân vật chính", appearance=lead[2], voice=lead[3]
            ),
            PlanCharacter(
                id=partner[0],
                name=partner[1],
                role="Nhân vật phụ",
                appearance=partner[2],
                voice=partner[3],
            ),
        )
        sentences = [s.strip() for s in _SENTENCE.findall(brief.idea) if s.strip()] or [brief.idea]
        scenes = []
        for index in range(1, count + 1):
            cast = (lead[0], partner[0]) if index % 2 == 0 else (lead[0],)
            speaker = _CAST[[c[0] for c in _CAST].index(cast[-1])][1]
            scenes.append(
                PlanScene(
                    index=index,
                    title=f"Cảnh {index}",
                    description=sentences[(index - 1) % len(sentences)][:900],
                    seconds=base + (1 if index <= extra else 0),
                    camera=_CAMERAS[index % len(_CAMERAS)],
                    character_ids=cast,
                    dialogue=(
                        DialogueLine(speaker=cast[-1], text=f"{speaker} kể tiếp câu chuyện."),
                    ),
                    depends_on=index - 1 if index % 2 == 0 else None,
                )
            )
        logline = sentences[0][:280]
        if revision_note:
            logline = f"{logline[:180]} (sửa theo yêu cầu: {revision_note[:90]})"
        return FilmPlan(
            logline=logline,
            aspect_ratio=brief.aspect_ratio,
            target_seconds=brief.target_seconds,
            characters=characters,
            scenes=tuple(scenes),
        )

    async def critique(
        self, ctx: AgentContext, brief: FilmBrief, plan: FilmPlan
    ) -> tuple[PlanIssue, ...]:
        await self._admit(ctx, plan.logline)
        return ()

    async def _admit(self, ctx: AgentContext, text: str) -> None:
        await self._gate.admit(
            ProviderCall(
                owner_id=ctx.owner_id,
                project_id=ctx.project_id,
                operation_id=ctx.operation_id,
                provider="mock",
                kind=CallKind.LLM,
                units=len(text.split()),
            )
        )
