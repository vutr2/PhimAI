"""Verifier: deterministic plan checks plus the model's critique (handouts §8).

Rules come first and are authoritative: a plan that fails one is repaired or rejected whatever
the model says. Durations must add up to the target within 15%. References must resolve.
Dependencies must point to earlier scenes. Speakers must be in their scene.
"""

from __future__ import annotations

from phimai.agents.ports import AgentContext, PlanningModel
from phimai.agents.schemas import FilmBrief, FilmPlan, PlanIssue, VerifierReport

DURATION_TOLERANCE = 0.15
MAX_WORDS_PER_SECOND = 3.5  # comfortable Vietnamese narration speed
MAX_ISSUES = 50


def check_plan(brief: FilmBrief, plan: FilmPlan) -> list[PlanIssue]:
    issues: list[PlanIssue] = []

    def error(code: str, message: str, scene: int | None = None) -> None:
        issues.append(PlanIssue(code=code, severity="error", message=message, scene_index=scene))

    def warning(code: str, message: str, scene: int | None = None) -> None:
        issues.append(PlanIssue(code=code, severity="warning", message=message, scene_index=scene))

    if plan.aspect_ratio != brief.aspect_ratio:
        error("aspect_ratio", f"Tỉ lệ khung hình phải là {brief.aspect_ratio}.")
    if plan.target_seconds != brief.target_seconds:
        error("target_seconds", f"Thời lượng mục tiêu phải là {brief.target_seconds} giây.")
    indexes = [scene.index for scene in plan.scenes]
    if indexes != list(range(1, len(plan.scenes) + 1)):
        error("scene_order", "Các cảnh phải được đánh số liên tục từ 1.")
    total = sum(scene.seconds for scene in plan.scenes)
    if abs(total - brief.target_seconds) > brief.target_seconds * DURATION_TOLERANCE:
        error(
            "duration",
            f"Tổng thời lượng {total} giây lệch quá 15% so với {brief.target_seconds} giây.",
        )
    ids = [character.id for character in plan.characters]
    if len(set(ids)) != len(ids):
        error("character_ids", "Mã nhân vật bị trùng.")
    known = set(ids)
    used: set[str] = set()
    for scene in plan.scenes:
        missing = [cid for cid in scene.character_ids if cid not in known]
        if missing:
            error(
                "unknown_character",
                f"Cảnh có nhân vật không tồn tại: {', '.join(missing)}.",
                scene.index,
            )
        used.update(scene.character_ids)
        for line in scene.dialogue:
            if line.speaker not in scene.character_ids:
                error("speaker", f"Người nói '{line.speaker}' không có trong cảnh.", scene.index)
        if scene.depends_on is not None and not 1 <= scene.depends_on < scene.index:
            error("dependency", "Cảnh chỉ được phụ thuộc vào một cảnh trước nó.", scene.index)
        words = sum(len(line.text.split()) for line in scene.dialogue)
        if words > scene.seconds * MAX_WORDS_PER_SECOND:
            warning("dialogue_pace", "Lời thoại quá dài so với thời lượng cảnh.", scene.index)
    for character in plan.characters:
        if character.id not in used:
            warning("unused_character", f"Nhân vật '{character.name}' không xuất hiện.")
    return issues[:MAX_ISSUES]


class Verifier:
    def __init__(self, model: PlanningModel) -> None:
        self._model = model

    async def review(self, ctx: AgentContext, brief: FilmBrief, plan: FilmPlan) -> VerifierReport:
        issues = check_plan(brief, plan)
        issues.extend(await self._model.critique(ctx, brief, plan))
        return VerifierReport(issues=tuple(issues[:MAX_ISSUES]))
