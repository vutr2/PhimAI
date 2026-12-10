import { describe, expect, it } from "vitest";

import { banhMiPlan } from "@/lib/studio/mock/plans";
import {
  analyzeRevision,
  productionQuoteLines,
  retryReserveFor,
  sumCredits,
} from "@/lib/studio/pricing";

const plan = banhMiPlan("p", 1, true);

describe("sample production quote", () => {
  it("matches the design's worked example (8 scenes, 2 voices = 1.160)", () => {
    const lines = productionQuoteLines(plan);
    const subtotal = sumCredits(lines);
    expect(lines.map((l) => l.credits)).toEqual([320, 480, 120, 60, 80]);
    expect(retryReserveFor(subtotal)).toBe(100);
    expect(subtotal + retryReserveFor(subtotal)).toBe(1160);
  });
});

describe("revision impact (handouts §10)", () => {
  it("dialogue change regenerates only that scene's dialogue and re-renders", () => {
    const impact = analyzeRevision(plan, {
      kind: "dialogue",
      sceneIndex: 3,
      lines: [{ speaker: "Mướp", text: "Thơm quá!" }],
    });
    expect(impact.regenerate).toEqual([{ sceneIndex: 3, tracks: ["dialogue"] }]);
    expect(impact.reused).toHaveLength(7);
    expect(impact.lines.map((l) => l.key)).toEqual(["dialogue", "render"]);
    expect(impact.total).toBe(95);
  });

  it("appearance change regenerates every scene showing the character plus dependents", () => {
    const impact = analyzeRevision(plan, { kind: "appearance", characterId: "linh", appearance: "Áo đỏ" });
    // Linh appears in 2, 4, 5, 6, 7; scene 3 depends on 2 and must follow.
    expect(impact.regenerate.map((r) => r.sceneIndex)).toEqual([2, 3, 4, 5, 6, 7]);
    expect(impact.reused).toEqual([1, 8]);
    expect(impact.regenerate[0]?.tracks).not.toContain("dialogue");
  });

  it("reorder only re-renders the timeline", () => {
    const impact = analyzeRevision(plan, { kind: "reorder", order: [2, 1, 3, 4, 5, 6, 7, 8] });
    expect(impact.regenerate).toEqual([]);
    expect(impact.reused).toHaveLength(8);
    expect(impact.lines.map((l) => l.key)).toEqual(["render"]);
  });

  it("regenerate follows the dependency chain transitively", () => {
    const impact = analyzeRevision(plan, { kind: "regenerate", sceneIndex: 2 });
    // 3 depends on 2, 4 depends on 3.
    expect(impact.regenerate.map((r) => r.sceneIndex)).toEqual([2, 3, 4]);
  });
});
