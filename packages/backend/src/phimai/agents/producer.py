"""Producer: turns an approved plan into typed media requests and a shot DAG (handouts §8, §9).

Deterministic: the plan already says what each scene shows, so no model call is needed to
list the shots. P08 generates them wave by wave: a shot starts once the shot it depends on
(its reference frame) exists, and shots in the same wave are independent.
"""

from __future__ import annotations

from phimai.agents.schemas import (
    FilmBrief,
    FilmPlan,
    KeyframeSpec,
    ProductionPlan,
    ShotRequest,
    SpeechSpec,
    VideoSpec,
)


class DependencyCycleError(ValueError):
    """Shot dependencies do not form a DAG (the Verifier should have refused the plan)."""


def waves_for(dependencies: dict[int, int | None]) -> tuple[tuple[int, ...], ...]:
    """Topological layers: every shot comes after the shot it depends on (Kahn's algorithm)."""
    remaining = dict(dependencies)
    done: set[int] = set()
    waves: list[tuple[int, ...]] = []
    while remaining:
        ready = sorted(i for i, dep in remaining.items() if dep is None or dep in done)
        if not ready:
            raise DependencyCycleError("shot dependencies contain a cycle or a missing shot")
        waves.append(tuple(ready))
        done.update(ready)
        for index in ready:
            del remaining[index]
    return tuple(waves)


def build_production(brief: FilmBrief, plan: FilmPlan, plan_version: int) -> ProductionPlan:
    characters = {character.id: character for character in plan.characters}
    shots = []
    for scene in plan.scenes:
        cast = [characters[cid] for cid in scene.character_ids if cid in characters]
        appearance = "; ".join(f"{c.name}: {c.appearance}" for c in cast)
        prompt = scene.description if not appearance else f"{scene.description} ({appearance})"
        speech = (
            tuple(
                SpeechSpec(
                    speaker=line.speaker, voice=characters[line.speaker].voice, text=line.text
                )
                for line in scene.dialogue
                if line.speaker in characters
            )
            if brief.voice
            else ()
        )
        shots.append(
            ShotRequest(
                scene_index=scene.index,
                depends_on=scene.depends_on,
                keyframe=KeyframeSpec(
                    prompt=prompt[:1500],
                    aspect_ratio=plan.aspect_ratio,
                    character_ids=scene.character_ids,
                ),
                video=VideoSpec(
                    seconds=scene.seconds, camera=scene.camera, aspect_ratio=plan.aspect_ratio
                ),
                speech=speech,
                ambience=scene.title[:200],
            )
        )
    waves = waves_for({shot.scene_index: shot.depends_on for shot in shots})
    return ProductionPlan(
        plan_version=plan_version,
        shots=tuple(shots),
        waves=waves,
        total_seconds=sum(scene.seconds for scene in plan.scenes),
        subtitles=brief.subtitles,
        voice=brief.voice,
    )
