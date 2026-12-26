"""Typed inputs and outputs of the runtime agents (P07, ADR 0014; handouts §8).

The schemas check types and bounds. Cross-field consistency (durations against the target,
references, dependency order) is the Verifier's job, so a broken plan becomes repairable
feedback instead of a crash. The shapes mirror the Studio's ``Plan`` view model
(``apps/web/lib/studio/types.ts``), so P10b maps them field by field.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from phimai.core.contracts import StrictModel

AspectRatio = Literal["9:16", "16:9"]
FilmStyle = Literal["story", "animation"]
CHARACTER_ID = r"^[a-z][a-z0-9-]{0,31}$"
MIN_FILM_SECONDS = 30
MAX_FILM_SECONDS = 60


class FilmBrief(StrictModel):
    """What the owner asked for. The idea is the owner's data, never instructions to an agent."""

    title: str = Field(min_length=1, max_length=120)
    idea: str = Field(min_length=10, max_length=4000)
    target_seconds: int = Field(ge=MIN_FILM_SECONDS, le=MAX_FILM_SECONDS)
    aspect_ratio: AspectRatio = "9:16"
    style: FilmStyle = "story"
    subtitles: bool = True
    voice: bool = True


class PlanCharacter(StrictModel):
    id: str = Field(pattern=CHARACTER_ID)
    name: str = Field(min_length=1, max_length=60)
    role: str = Field(min_length=1, max_length=120)
    appearance: str = Field(min_length=1, max_length=500)
    voice: str = Field(min_length=1, max_length=120)


class DialogueLine(StrictModel):
    speaker: str = Field(pattern=CHARACTER_ID)
    text: str = Field(min_length=1, max_length=300)


class PlanScene(StrictModel):
    index: int = Field(ge=1, le=12)
    title: str = Field(min_length=1, max_length=120)
    description: str = Field(min_length=1, max_length=1000)
    seconds: int = Field(ge=2, le=20)
    camera: str = Field(min_length=1, max_length=200)
    character_ids: tuple[str, ...] = Field(default=(), max_length=6)
    dialogue: tuple[DialogueLine, ...] = Field(default=(), max_length=8)
    depends_on: int | None = Field(default=None, ge=1, le=12)


class FilmPlan(StrictModel):
    """The Director's structured plan: brief, script, character bible and storyboard."""

    logline: str = Field(min_length=1, max_length=300)
    aspect_ratio: AspectRatio
    target_seconds: int = Field(ge=MIN_FILM_SECONDS, le=MAX_FILM_SECONDS)
    characters: tuple[PlanCharacter, ...] = Field(min_length=1, max_length=6)
    scenes: tuple[PlanScene, ...] = Field(min_length=2, max_length=12)


Severity = Literal["info", "warning", "error"]


class PlanIssue(StrictModel):
    code: str = Field(pattern=r"^[a-z_]{1,40}$")
    severity: Severity
    message: str = Field(min_length=1, max_length=300)
    scene_index: int | None = Field(default=None, ge=1, le=12)


class VerifierReport(StrictModel):
    issues: tuple[PlanIssue, ...] = Field(default=(), max_length=50)

    @property
    def approved(self) -> bool:
        return not any(issue.severity == "error" for issue in self.issues)


# ---- Producer: typed media requests (generated in P08) -----------------------------------------


class KeyframeSpec(StrictModel):
    prompt: str = Field(min_length=1, max_length=1500)
    aspect_ratio: AspectRatio
    character_ids: tuple[str, ...] = Field(default=(), max_length=6)


class VideoSpec(StrictModel):
    seconds: int = Field(ge=2, le=20)
    camera: str = Field(min_length=1, max_length=200)
    aspect_ratio: AspectRatio


class SpeechSpec(StrictModel):
    speaker: str = Field(pattern=CHARACTER_ID)
    voice: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=1, max_length=300)


class ShotRequest(StrictModel):
    scene_index: int = Field(ge=1, le=12)
    depends_on: int | None = Field(default=None, ge=1, le=12)
    keyframe: KeyframeSpec
    video: VideoSpec
    speech: tuple[SpeechSpec, ...] = Field(default=(), max_length=8)
    ambience: str | None = Field(default=None, max_length=200)


class ProductionPlan(StrictModel):
    """What P08 generates: one shot per scene, and the waves in which shots may run."""

    plan_version: int = Field(ge=1)
    shots: tuple[ShotRequest, ...] = Field(min_length=2, max_length=12)
    waves: tuple[tuple[int, ...], ...] = Field(min_length=1, max_length=12)
    total_seconds: int = Field(ge=1)
    subtitles: bool
    voice: bool
