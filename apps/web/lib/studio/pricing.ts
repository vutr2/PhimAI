// SAMPLE pricing used only by the mock data source so screens show realistic, internally
// consistent figures. Real prices come from the server price catalog (P06) and are not decided
// (handouts §1, §18). The UI never computes a charge it then trusts: the server re-quotes.
import type {
  Plan,
  QuoteLine,
  RevisionChange,
  RevisionImpact,
  TrackKind,
} from "./types";

export const SAMPLE_PRICING_VERSION = "2026.12-mau";

export const SAMPLE_RATES = {
  imagePerScene: 40,
  videoPerScene: 60,
  voicePerCharacter: 60,
  dialoguePerScene: 15,
  soundFlat: 60,
  soundPerScene: 10,
  renderFlat: 80,
  preproductionFlat: 40,
} as const;

/** 10% of the subtotal, rounded down to a multiple of 10. */
export function retryReserveFor(subtotal: number): number {
  return Math.floor((subtotal * 0.1) / 10) * 10;
}

export function productionQuoteLines(plan: Plan): QuoteLine[] {
  const scenes = plan.scenes.length;
  const voices = plan.characters.length;
  return [
    {
      key: "image",
      label: "Hình ảnh",
      detail: `${scenes} cảnh`,
      credits: scenes * SAMPLE_RATES.imagePerScene,
    },
    {
      key: "video",
      label: "Video",
      detail: `${scenes} cảnh`,
      credits: scenes * SAMPLE_RATES.videoPerScene,
    },
    {
      key: "voice",
      label: "Lồng tiếng",
      detail: `${voices} giọng`,
      credits: voices * SAMPLE_RATES.voicePerCharacter,
    },
    { key: "sound", label: "Âm thanh & nhạc nền", detail: "", credits: SAMPLE_RATES.soundFlat },
    { key: "render", label: "Dựng phim & phụ đề", detail: "", credits: SAMPLE_RATES.renderFlat },
  ];
}

export function sumCredits(lines: readonly QuoteLine[]): number {
  return lines.reduce((total, line) => total + line.credits, 0);
}

const ALL_TRACKS: TrackKind[] = ["image", "video", "dialogue", "sound"];

/** Scenes that (transitively) depend on any scene in `roots`, including the roots. */
export function withDependents(plan: Plan, roots: ReadonlySet<number>): Set<number> {
  const affected = new Set(roots);
  let grew = true;
  while (grew) {
    grew = false;
    for (const scene of plan.scenes) {
      if (
        scene.dependsOn !== null &&
        affected.has(scene.dependsOn) &&
        !affected.has(scene.index)
      ) {
        affected.add(scene.index);
        grew = true;
      }
    }
  }
  return affected;
}

/**
 * Dependency impact of one edit (handouts §10): dialogue invalidates audio and subtitles of that
 * scene; appearance invalidates every scene showing the character and frames that depend on them;
 * reorder invalidates only the timeline render; an explicit regenerate bypasses reuse for the scene
 * and its dependents.
 */
export function analyzeRevision(plan: Plan, change: RevisionChange): RevisionImpact {
  const regenerate = new Map<number, TrackKind[]>();

  switch (change.kind) {
    case "dialogue":
      regenerate.set(change.sceneIndex, ["dialogue"]);
      break;
    case "appearance": {
      const showing = new Set(
        plan.scenes
          .filter((scene) => scene.characterIds.includes(change.characterId))
          .map((scene) => scene.index),
      );
      for (const index of withDependents(plan, showing)) {
        regenerate.set(index, ALL_TRACKS.filter((t) => t !== "dialogue"));
      }
      break;
    }
    case "regenerate":
      for (const index of withDependents(plan, new Set([change.sceneIndex]))) {
        regenerate.set(index, ALL_TRACKS.filter((t) => t !== "dialogue"));
      }
      break;
    case "reorder":
      break;
  }

  const lines: QuoteLine[] = [];
  const count = (track: TrackKind) =>
    [...regenerate.values()].filter((tracks) => tracks.includes(track)).length;
  const images = count("image");
  const videos = count("video");
  const dialogue = count("dialogue");
  const sound = count("sound");
  if (images) {
    lines.push({
      key: "image",
      label: "Hình ảnh",
      detail: `${images} cảnh`,
      credits: images * SAMPLE_RATES.imagePerScene,
    });
  }
  if (videos) {
    lines.push({
      key: "video",
      label: "Video",
      detail: `${videos} cảnh`,
      credits: videos * SAMPLE_RATES.videoPerScene,
    });
  }
  if (dialogue) {
    lines.push({
      key: "dialogue",
      label: "Lời thoại & phụ đề",
      detail: `${dialogue} cảnh`,
      credits: dialogue * SAMPLE_RATES.dialoguePerScene,
    });
  }
  if (sound) {
    lines.push({
      key: "sound",
      label: "Âm thanh",
      detail: `${sound} cảnh`,
      credits: sound * SAMPLE_RATES.soundPerScene,
    });
  }
  lines.push({ key: "render", label: "Dựng lại phim", detail: "", credits: SAMPLE_RATES.renderFlat });

  const subtotal = sumCredits(lines);
  const retryReserve = retryReserveFor(subtotal);
  const regenerated = [...regenerate.entries()]
    .map(([sceneIndex, tracks]) => ({ sceneIndex, tracks }))
    .sort((a, b) => a.sceneIndex - b.sceneIndex);
  const reused = plan.scenes
    .map((scene) => scene.index)
    .filter((index) => !regenerate.has(index));

  return {
    change,
    regenerate: regenerated,
    reused,
    rerender: true,
    lines,
    retryReserve,
    total: subtotal + retryReserve,
  };
}
