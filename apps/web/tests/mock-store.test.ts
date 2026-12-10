import { beforeEach, describe, expect, it } from "vitest";

import {
  MockStudioStore,
  ORDER_TTL_MS,
  PRE_STEP_MS,
  QUOTE_TTL_MS,
} from "@/lib/studio/mock/store";
import type { NewProjectInput } from "@/lib/studio/source";

const START = Date.parse("2026-12-09T10:00:00Z");
let now = START;
let store: MockStudioStore;

const advance = (ms: number) => {
  now += ms;
};

async function topUp(packageId = "goi-1200") {
  const order = await store.createOrder(packageId);
  if (!order.ok) throw new Error("order failed");
  await store.simulateIpn(order.value.orderId, "paid");
  return order.value.orderId;
}

async function finishProduction(projectId: string) {
  for (let i = 0; i < 200; i++) {
    const run = await store.getProduction(projectId);
    if (run && !["running", "rendering"].includes(run.state)) return run;
    advance(1000);
  }
  throw new Error("production never finished");
}

beforeEach(() => {
  now = START;
  store = new MockStudioStore(() => now);
});

describe("seed data", () => {
  it("keeps the ledger and balance consistent", async () => {
    const [balance, ledger] = await Promise.all([store.getCreditBalance(), store.listLedger()]);
    expect(ledger[0]?.balanceAfter).toBe(balance.available);
    expect(balance.available).toBe(665);
    // Two sample productions (940 each) plus one live preproduction (40) are held.
    expect(balance.held).toBe(1920);
  });

  it("covers every project status the Studio renders", async () => {
    const statuses = new Set((await store.listProjects()).map((p) => p.status));
    expect([...statuses].sort()).toEqual(
      ["awaiting_approval", "cancelled", "completed", "draft", "failed", "needs_review", "preproduction", "producing"].sort(),
    );
  });
});

describe("quote approval", () => {
  const projectId = "du-an-xe-buyt";

  it("refuses an approval the balance cannot cover", async () => {
    const quote = await store.getQuote(projectId);
    expect(quote?.total).toBe(1160);
    const result = await store.approveQuote(projectId, quote!.id, quote!.planVersion);
    expect(result).toEqual({ ok: false, code: "insufficient_credit" });
    expect((await store.getProject(projectId))?.status).toBe("awaiting_approval");
  });

  it("binds approval to the exact quote and plan version", async () => {
    await topUp();
    const quote = (await store.getQuote(projectId))!;
    expect(await store.approveQuote(projectId, "BG-0000", quote.planVersion)).toEqual({
      ok: false,
      code: "plan_changed",
    });
    expect(await store.approveQuote(projectId, quote.id, quote.planVersion - 1)).toEqual({
      ok: false,
      code: "plan_changed",
    });
  });

  it("rejects an expired quote and accepts a refreshed one", async () => {
    await topUp();
    const stale = (await store.getQuote(projectId))!;
    advance(QUOTE_TTL_MS + 1);
    expect(await store.approveQuote(projectId, stale.id, stale.planVersion)).toEqual({
      ok: false,
      code: "quote_expired",
    });
    expect((await store.refreshQuote(projectId)).ok).toBe(true);
    const fresh = (await store.getQuote(projectId))!;
    expect(fresh.id).not.toBe(stale.id);
    expect((await store.approveQuote(projectId, fresh.id, fresh.planVersion)).ok).toBe(true);
  });

  it("holds credit exactly once when approved twice", async () => {
    await topUp();
    const before = await store.getCreditBalance();
    const quote = (await store.getQuote(projectId))!;
    expect((await store.approveQuote(projectId, quote.id, quote.planVersion)).ok).toBe(true);
    expect((await store.approveQuote(projectId, quote.id, quote.planVersion)).ok).toBe(true);
    const after = await store.getCreditBalance();
    expect(before.available - after.available).toBe(1160);
    const holds = (await store.listLedger()).filter((e) => e.kind === "hold" && e.note.includes(quote.id));
    expect(holds).toHaveLength(1);
  });

  it("settles once on success: charge, release the reserve, publish a version", async () => {
    await topUp();
    const quote = (await store.getQuote(projectId))!;
    await store.approveQuote(projectId, quote.id, quote.planVersion);
    const availableAfterHold = (await store.getCreditBalance()).available;
    const run = await finishProduction(projectId);
    expect(run.state).toBe("succeeded");
    expect(run.usedCredits).toBe(quote.total - quote.retryReserve);
    // Reading again must not settle twice.
    await store.getProduction(projectId);
    await store.listProjects();
    const balance = await store.getCreditBalance();
    expect(balance.available).toBe(availableAfterHold + quote.retryReserve);
    const versions = await store.listFilmVersions(projectId);
    expect(versions).toHaveLength(1);
    expect((await store.getProject(projectId))?.status).toBe("completed");
  });

  it("cancellation releases the unused hold and publishes nothing", async () => {
    await topUp();
    const quote = (await store.getQuote(projectId))!;
    await store.approveQuote(projectId, quote.id, quote.planVersion);
    const afterHold = (await store.getCreditBalance()).available;
    advance(4500);
    expect((await store.cancelRun(projectId)).ok).toBe(true);
    const run = (await store.getProduction(projectId))!;
    expect(run.state).toBe("cancelled");
    const balance = await store.getCreditBalance();
    expect(balance.available).toBe(afterHold + quote.total - run.usedCredits);
    expect(await store.listFilmVersions(projectId)).toHaveLength(0);
    expect((await store.getProject(projectId))?.status).toBe("cancelled");
  });
});

describe("payments", () => {
  it("credits a duplicate IPN only once and never on 'I transferred'", async () => {
    const before = (await store.getCreditBalance()).available;
    const order = await store.createOrder("goi-500");
    if (!order.ok) throw new Error();
    const id = order.value.orderId;
    await store.markTransferred(id);
    expect((await store.getOrder(id))?.status).toBe("confirming");
    expect((await store.getCreditBalance()).available).toBe(before);
    await store.simulateIpn(id, "paid");
    await store.simulateIpn(id, "paid");
    expect((await store.getCreditBalance()).available).toBe(before + 500);
    expect(await store.simulateIpn(id, "failed")).toEqual({ ok: false, code: "invalid_state" });
  });

  it("expires unpaid orders and rejects unknown packages", async () => {
    const order = await store.createOrder("goi-500");
    if (!order.ok) throw new Error();
    advance(ORDER_TTL_MS + 1);
    expect((await store.getOrder(order.value.orderId))?.status).toBe("expired");
    expect(await store.createOrder("goi-khong-co")).toEqual({ ok: false, code: "invalid_input" });
  });
});

describe("project lifecycle", () => {
  const input: NewProjectInput = {
    title: "",
    source: "idea",
    idea: "Hai chị em đi tìm con mèo lạc trong đêm Trung thu ở phố Hàng Mã.",
    uploadName: null,
    aspectRatio: "9:16",
    targetSeconds: 30,
    style: "animation",
    subtitles: true,
    voice: true,
  };

  it("runs preproduction to a versioned draft plan and quote", async () => {
    const created = await store.createProject(input);
    if (!created.ok) throw new Error();
    const id = created.value.projectId;
    expect((await store.getProject(id))?.status).toBe("preproduction");
    advance(PRE_STEP_MS * 2.5);
    const mid = (await store.getPreproduction(id))!;
    expect(mid.steps.map((s) => s.state)).toEqual(["done", "done", "running", "pending", "pending", "pending"]);
    advance(PRE_STEP_MS * 4);
    const project = (await store.getProject(id))!;
    expect(project.status).toBe("awaiting_approval");
    const plan = (await store.getPlan(id))!;
    expect(plan.approved).toBe(false);
    expect(plan.scenes.reduce((sum, s) => sum + s.seconds, 0)).toBe(30);
    expect((await store.getQuote(id))?.planVersion).toBe(plan.version);
    const fees = (await store.listLedger()).filter((e) => e.projectTitle === project.title);
    expect(fees.map((e) => e.kind).sort()).toEqual(["charge", "hold"]);
  });

  it("a rewrite bumps the plan version and invalidates the quote", async () => {
    const before = (await store.getPlan("du-an-xe-buyt"))!.version;
    expect((await store.requestRewrite("du-an-xe-buyt", "Thêm cảnh mưa")).ok).toBe(true);
    expect(await store.getQuote("du-an-xe-buyt")).toBeNull();
    advance(PRE_STEP_MS * 6);
    expect((await store.getPlan("du-an-xe-buyt"))!.version).toBe(before + 1);
    expect((await store.getQuote("du-an-xe-buyt"))!.planVersion).toBe(before + 1);
  });

  it("revision re-quotes on the server and keeps prior versions", async () => {
    const id = "du-an-banh-mi";
    const change = { kind: "dialogue" as const, sceneIndex: 2, lines: [{ speaker: "Linh", text: "Bánh nóng đây!" }] };
    const preview = (await store.previewRevision(id, change))!;
    expect(await store.approveRevision(id, change, preview.total - 1)).toEqual({ ok: false, code: "plan_changed" });
    expect((await store.approveRevision(id, change, preview.total)).ok).toBe(true);
    const run = await finishProduction(id);
    expect(run.shots.filter((s) => s.state === "reused")).toHaveLength(7);
    const versions = await store.listFilmVersions(id);
    expect(versions.map((v) => v.version)).toEqual([3, 2, 1]);
    expect((await store.getPlan(id))!.scenes[1]?.dialogue[0]?.text).toBe("Bánh nóng đây!");
  });

  it("rejects invalid revision input", async () => {
    expect(
      await store.approveRevision("du-an-banh-mi", { kind: "reorder", order: [1, 1, 2, 3, 4, 5, 6, 7] }, 80),
    ).toEqual({ ok: false, code: "invalid_input" });
    expect(await store.previewRevision("du-an-banh-mi", { kind: "regenerate", sceneIndex: 99 })).toBeNull();
  });

  it("deletion is a tombstone: hidden everywhere, ledger kept", async () => {
    const ledgerBefore = (await store.listLedger()).length;
    expect((await store.deleteProject("du-an-banh-mi")).ok).toBe(true);
    expect(await store.getProject("du-an-banh-mi")).toBeNull();
    expect(await store.getPlan("du-an-banh-mi")).toBeNull();
    expect((await store.listProjects()).some((p) => p.id === "du-an-banh-mi")).toBe(false);
    expect((await store.listLedger()).length).toBe(ledgerBefore);
    expect(await store.deleteProject("du-an-banh-mi")).toEqual({ ok: false, code: "not_found" });
  });

  it("returns copies, so callers cannot mutate store state", async () => {
    const plan = (await store.getPlan("du-an-banh-mi"))!;
    plan.scenes.length = 0;
    expect((await store.getPlan("du-an-banh-mi"))!.scenes).toHaveLength(8);
  });
});
