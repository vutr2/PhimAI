// In-memory mock of the Studio backend for local development and tests (ADR 0005).
//
// It is a test identity with sample data. It mirrors the server-side rules the real API must
// enforce (exact-version approval, quote expiry, atomic hold, idempotent approval and IPN, settle
// once, keep the previous film on failure) so the UI is built against realistic outcomes. It is NOT
// the source of truth for those rules: the backend phases (P01–P09) are.
//
// Progress is a pure function of elapsed time, so a reload or an SSE reconnect shows the same state.
import { randomUUID } from "node:crypto";

import { formatSeconds } from "../format";
import {
  analyzeRevision,
  productionQuoteLines,
  retryReserveFor,
  SAMPLE_PRICING_VERSION,
  SAMPLE_RATES,
  sumCredits,
} from "../pricing";
import type { NewProjectInput, StudioDataSource } from "../source";
import type {
  ActionResult,
  ConsentSettings,
  CreditBalance,
  CreditPackage,
  FilmVersion,
  JobState,
  LedgerEntry,
  LedgerKind,
  PaymentOrder,
  Plan,
  Preproduction,
  ProductionRun,
  ProjectDetail,
  ProjectStatus,
  ProjectSummary,
  Quote,
  RevisionChange,
  RevisionImpact,
  RunStep,
  ShotJob,
  TrackKind,
  Viewer,
} from "../types";
import { banhMiPlan, templatePlan, xeBuytPlan } from "./plans";

export const PRE_STEP_MS = 2500;
export const SHOT_MS = 4000;
export const SHOT_STAGGER_MS = 600;
export const RENDER_MS = 3000;
export const QUOTE_TTL_MS = 15 * 60 * 1000;
export const ORDER_TTL_MS = 15 * 60 * 1000;

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

const PRE_STEPS: { id: string; label: string; agent: RunStep["agent"] }[] = [
  { id: "moderate", label: "Kiểm tra nội dung", agent: null },
  { id: "budget", label: "Giữ credit tiền kỳ", agent: null },
  { id: "context", label: "Đọc ngữ cảnh", agent: null },
  { id: "director", label: "Đạo diễn viết kịch bản", agent: "director" },
  { id: "verifier", label: "Kiểm định duyệt kế hoạch", agent: "verifier" },
  { id: "quote", label: "Lập báo giá", agent: null },
];

const ALL_TRACKS: TrackKind[] = ["image", "video", "dialogue", "sound"];

interface SimPreproduction {
  type: "sim";
  runId: string;
  startedAt: number;
  held: number;
  settled: boolean;
  nextPlanVersion: number;
}

interface FrozenPreproduction {
  type: "frozen";
  value: Preproduction;
}

interface SimProduction {
  type: "sim";
  runId: string;
  quoteId: string;
  kind: "production" | "revision";
  startedAt: number;
  /** Scenes to generate and which of their tracks. Others are reused or already done. */
  work: Map<number, TrackKind[]>;
  alreadyDone: Set<number>;
  held: number;
  charge: number;
  cancelledAt: number | null;
  settled: boolean;
  changeSummary: string;
}

interface FrozenProduction {
  type: "frozen";
  value: ProductionRun;
}

interface ProjectRecord {
  detail: ProjectDetail;
  deleted: boolean;
  plan: Plan | null;
  pre: SimPreproduction | FrozenPreproduction | null;
  quote: Quote | null;
  production: SimProduction | FrozenProduction | null;
  versions: FilmVersion[];
  failureNote: string | null;
}

interface LedgerEvent {
  at: number;
  kind: LedgerKind;
  amount: number;
  project: string | null;
  note: string;
}

const PACKAGES: CreditPackage[] = [
  // Same packages as the server catalog (ADR 0013, ADR 0015): 1 credit = 100 VND, bonus included.
  { id: "goi-50k", credits: 500, bonusCredits: 0, priceVnd: 50_000, highlight: false },
  { id: "goi-100k", credits: 1_100, bonusCredits: 100, priceVnd: 100_000, highlight: false },
  { id: "goi-200k", credits: 2_400, bonusCredits: 400, priceVnd: 200_000, highlight: true },
  { id: "goi-500k", credits: 6_500, bonusCredits: 1_500, priceVnd: 500_000, highlight: false },
];

function shortCode(seed: string): string {
  let hash = 2166136261;
  for (const char of seed) {
    hash ^= char.charCodeAt(0);
    hash = Math.imul(hash, 16777619);
  }
  return (hash >>> 0).toString(16).toUpperCase().padStart(8, "0").slice(0, 4);
}

function iso(ms: number): string {
  return new Date(ms).toISOString();
}

function totalSeconds(plan: Plan): number {
  return plan.scenes.reduce((sum, scene) => sum + scene.seconds, 0);
}

function buildQuote(plan: Plan, issuedAt: number): Quote {
  const lines = productionQuoteLines(plan);
  const subtotal = sumCredits(lines);
  const retryReserve = retryReserveFor(subtotal);
  return {
    id: `BG-${shortCode(`${plan.projectId}:${plan.version}:${issuedAt}`)}`,
    kind: "production",
    projectId: plan.projectId,
    planVersion: plan.version,
    pricingVersion: SAMPLE_PRICING_VERSION,
    issuedAt: iso(issuedAt),
    expiresAt: iso(issuedAt + QUOTE_TTL_MS),
    lines,
    retryReserve,
    total: subtotal + retryReserve,
  };
}

function applyChange(plan: Plan, change: RevisionChange): Plan {
  const next: Plan = structuredClone(plan);
  next.version += 1;
  next.approved = true;
  switch (change.kind) {
    case "dialogue": {
      const scene = next.scenes.find((s) => s.index === change.sceneIndex);
      if (scene) scene.dialogue = change.lines;
      break;
    }
    case "appearance": {
      const character = next.characters.find((c) => c.id === change.characterId);
      if (character) character.appearance = change.appearance;
      break;
    }
    case "reorder": {
      const byIndex = new Map(next.scenes.map((s) => [s.index, s]));
      next.scenes = change.order.flatMap((index, position) => {
        const scene = byIndex.get(index);
        return scene ? [{ ...scene, index: position + 1, dependsOn: null }] : [];
      });
      break;
    }
    case "regenerate":
      break;
  }
  return next;
}

export function describeChange(change: RevisionChange, plan: Plan): string {
  switch (change.kind) {
    case "dialogue":
      return `Sửa lời thoại cảnh ${change.sceneIndex}`;
    case "appearance": {
      const name = plan.characters.find((c) => c.id === change.characterId)?.name ?? "nhân vật";
      return `Đổi ngoại hình ${name}`;
    }
    case "reorder":
      return "Đổi thứ tự cảnh";
    case "regenerate":
      return `Tạo lại cảnh ${change.sceneIndex}`;
  }
}

export class MockStudioStore implements StudioDataSource {
  readonly mode = "mock" as const;
  private readonly projects = new Map<string, ProjectRecord>();
  private readonly orders = new Map<string, PaymentOrder>();
  private readonly ledger: LedgerEvent[] = [];
  private consent: ConsentSettings = { voiceProcessing: true, imageReferences: false };

  constructor(private readonly now: () => number = Date.now) {
    this.seed(this.now());
  }

  // ------------------------------------------------------------------ reads

  async getViewer(): Promise<Viewer> {
    return { displayName: "Người dùng thử", isTestIdentity: true };
  }

  async getCreditBalance(): Promise<CreditBalance> {
    this.tick();
    return this.balance();
  }

  async listProjects(): Promise<ProjectSummary[]> {
    this.tick();
    return [...this.projects.values()]
      .filter((record) => !record.deleted)
      .map((record) => this.summary(record))
      .sort((a, b) => b.updatedAt.localeCompare(a.updatedAt));
  }

  async getProject(projectId: string): Promise<ProjectDetail | null> {
    this.tick();
    const record = this.live(projectId);
    return record
      ? { ...structuredClone(record.detail), ...this.summary(record), failureNote: record.failureNote }
      : null;
  }

  async getPlan(projectId: string): Promise<Plan | null> {
    this.tick();
    const plan = this.live(projectId)?.plan;
    return plan ? structuredClone(plan) : null;
  }

  async getPreproduction(projectId: string): Promise<Preproduction | null> {
    this.tick();
    const record = this.live(projectId);
    if (!record?.pre) return null;
    if (record.pre.type === "frozen") return structuredClone(record.pre.value);
    return this.simulatePre(record, record.pre, this.now());
  }

  async getQuote(projectId: string): Promise<Quote | null> {
    this.tick();
    const quote = this.live(projectId)?.quote;
    return quote ? structuredClone(quote) : null;
  }

  async getProduction(projectId: string): Promise<ProductionRun | null> {
    this.tick();
    const record = this.live(projectId);
    if (!record?.production) return null;
    if (record.production.type === "frozen") return structuredClone(record.production.value);
    return this.simulateProduction(record, record.production, this.now());
  }

  async listFilmVersions(projectId: string): Promise<FilmVersion[]> {
    this.tick();
    const record = this.live(projectId);
    return record ? structuredClone(record.versions).sort((a, b) => b.version - a.version) : [];
  }

  async previewRevision(projectId: string, change: RevisionChange): Promise<RevisionImpact | null> {
    this.tick();
    const plan = this.live(projectId)?.plan;
    if (!plan || !this.validChange(plan, change)) return null;
    return analyzeRevision(plan, change);
  }

  async listLedger(): Promise<LedgerEntry[]> {
    this.tick();
    let balance = 0;
    const entries = this.ledger.map((event, i): LedgerEntry => {
      if (event.kind !== "charge") balance += event.amount;
      return {
        id: `gd-${String(i + 1).padStart(4, "0")}`,
        at: iso(event.at),
        kind: event.kind,
        amount: event.amount,
        balanceAfter: balance,
        projectTitle: event.project,
        note: event.note,
      };
    });
    return entries.reverse();
  }

  async listPackages(): Promise<CreditPackage[]> {
    return structuredClone(PACKAGES);
  }

  async getOrder(orderId: string): Promise<PaymentOrder | null> {
    this.tick();
    const order = this.orders.get(orderId);
    return order ? structuredClone(order) : null;
  }

  async getConsent(): Promise<ConsentSettings> {
    return { ...this.consent };
  }

  async preproductionEstimate(): Promise<number> {
    return SAMPLE_RATES.preproductionFlat;
  }

  // -------------------------------------------------------------- mutations

  async createProject(input: NewProjectInput): Promise<ActionResult<{ projectId: string }>> {
    this.tick();
    const fee = SAMPLE_RATES.preproductionFlat;
    if (this.balance().available < fee) return { ok: false, code: "insufficient_credit" };
    const now = this.now();
    const id = randomUUID();
    const title = input.title.trim() || input.idea.trim().slice(0, 60) || "Dự án chưa đặt tên";
    const record: ProjectRecord = {
      detail: {
        id,
        title,
        status: "preproduction",
        aspectRatio: input.aspectRatio,
        targetSeconds: input.targetSeconds,
        sceneCount: 0,
        updatedAt: iso(now),
        publishedVersion: null,
        idea: input.source === "idea" ? input.idea.trim() : `Tệp tải lên: ${input.uploadName ?? ""}`,
        style: input.style,
        subtitles: input.subtitles,
        voice: input.voice,
        createdAt: iso(now),
        failureNote: null,
      },
      deleted: false,
      plan: null,
      pre: null,
      quote: null,
      production: null,
      versions: [],
      failureNote: null,
    };
    this.projects.set(id, record);
    this.startPreproduction(record, now, 1);
    return { ok: true, value: { projectId: id } };
  }

  async requestRewrite(projectId: string, note: string): Promise<ActionResult> {
    this.tick();
    void note; // Stored by the real API as a user revision context record (handouts §6).
    const record = this.live(projectId);
    if (!record) return { ok: false, code: "not_found" };
    if (this.status(record) !== "awaiting_approval" || !record.plan) {
      return { ok: false, code: "invalid_state" };
    }
    if (this.balance().available < SAMPLE_RATES.preproductionFlat) {
      return { ok: false, code: "insufficient_credit" };
    }
    record.quote = null;
    this.startPreproduction(record, this.now(), record.plan.version + 1);
    return { ok: true, value: undefined };
  }

  async refreshQuote(projectId: string): Promise<ActionResult> {
    this.tick();
    const record = this.live(projectId);
    if (!record?.plan) return { ok: false, code: "not_found" };
    if (this.status(record) !== "awaiting_approval") return { ok: false, code: "invalid_state" };
    record.quote = buildQuote(record.plan, this.now());
    return { ok: true, value: undefined };
  }

  async approveQuote(
    projectId: string,
    quoteId: string,
    planVersion: number,
  ): Promise<ActionResult> {
    this.tick();
    const record = this.live(projectId);
    if (!record) return { ok: false, code: "not_found" };
    // Idempotent: approving the same quote twice returns the original outcome.
    if (record.production?.type === "sim" && record.production.quoteId === quoteId) {
      return { ok: true, value: undefined };
    }
    const { plan, quote } = record;
    if (this.status(record) !== "awaiting_approval" || !plan || !quote) {
      return { ok: false, code: "invalid_state" };
    }
    if (quote.id !== quoteId || quote.planVersion !== planVersion || plan.version !== planVersion) {
      return { ok: false, code: "plan_changed" };
    }
    const now = this.now();
    if (Date.parse(quote.expiresAt) <= now) return { ok: false, code: "quote_expired" };
    if (this.balance().available < quote.total) return { ok: false, code: "insufficient_credit" };

    this.record(now, "hold", -quote.total, record, `Tạm giữ cho báo giá ${quote.id}`);
    record.plan = { ...plan, approved: true };
    record.production = {
      type: "sim",
      runId: randomUUID(),
      quoteId: quote.id,
      kind: "production",
      startedAt: now,
      work: new Map(plan.scenes.map((s) => [s.index, [...ALL_TRACKS]])),
      alreadyDone: new Set(),
      held: quote.total,
      charge: quote.total - quote.retryReserve,
      cancelledAt: null,
      settled: false,
      changeSummary: "Bản đầu tiên",
    };
    this.setStatus(record, "producing", now);
    return { ok: true, value: undefined };
  }

  async cancelRun(projectId: string): Promise<ActionResult> {
    this.tick();
    const record = this.live(projectId);
    if (!record) return { ok: false, code: "not_found" };
    const now = this.now();
    const status = this.status(record);
    if (status === "producing" && record.production?.type === "sim") {
      record.production.cancelledAt = now;
      this.tick();
      return { ok: true, value: undefined };
    }
    if (status === "awaiting_approval" || status === "draft") {
      record.quote = null;
      this.setStatus(record, "cancelled", now);
      return { ok: true, value: undefined };
    }
    return { ok: false, code: "invalid_state" };
  }

  async resolveReview(projectId: string, decision: "retry" | "accept"): Promise<ActionResult> {
    this.tick();
    const record = this.live(projectId);
    const production = record?.production;
    if (!record || !record.plan || production?.type !== "frozen") {
      return { ok: false, code: "invalid_state" };
    }
    if (production.value.state !== "needs_review") return { ok: false, code: "invalid_state" };
    const run = production.value;
    const flagged = run.shots.filter((s) => s.state === "needs_review").map((s) => s.sceneIndex);
    const done = new Set(run.shots.filter((s) => s.state === "succeeded").map((s) => s.sceneIndex));
    const work = new Map<number, TrackKind[]>();
    if (decision === "retry") {
      for (const index of flagged) work.set(index, ["image", "video"]);
    }
    for (const index of flagged) if (decision === "accept") done.add(index);
    for (const shot of run.shots) {
      if (!done.has(shot.sceneIndex) && !work.has(shot.sceneIndex)) {
        work.set(shot.sceneIndex, [...ALL_TRACKS]);
      }
    }
    const now = this.now();
    record.production = {
      type: "sim",
      runId: run.runId,
      quoteId: run.quoteId,
      kind: run.kind,
      startedAt: now,
      work,
      alreadyDone: done,
      held: run.heldCredits,
      charge: run.heldCredits - retryReserveFor(run.heldCredits),
      cancelledAt: null,
      settled: false,
      changeSummary: "Bản đầu tiên",
    };
    this.setStatus(record, "producing", now);
    return { ok: true, value: undefined };
  }

  async approveRevision(
    projectId: string,
    change: RevisionChange,
    expectedTotal: number,
  ): Promise<ActionResult> {
    this.tick();
    const record = this.live(projectId);
    if (!record?.plan) return { ok: false, code: "not_found" };
    if (this.status(record) !== "completed" || record.versions.length === 0) {
      return { ok: false, code: "invalid_state" };
    }
    if (!this.validChange(record.plan, change)) return { ok: false, code: "invalid_input" };
    // Re-quote on the server; never trust a client-side figure.
    const impact = analyzeRevision(record.plan, change);
    if (impact.total !== expectedTotal) return { ok: false, code: "plan_changed" };
    if (this.balance().available < impact.total) return { ok: false, code: "insufficient_credit" };
    const now = this.now();
    const quoteId = `BG-${shortCode(`${projectId}:rev:${now}`)}`;
    const summary = describeChange(change, record.plan);
    this.record(now, "hold", -impact.total, record, `Tạm giữ cho chỉnh sửa (${summary})`);
    const nextPlan = applyChange(record.plan, change);
    record.plan = nextPlan;
    record.production = {
      type: "sim",
      runId: randomUUID(),
      quoteId,
      kind: "revision",
      startedAt: now,
      work: new Map(impact.regenerate.map((r) => [r.sceneIndex, r.tracks])),
      alreadyDone: new Set(),
      held: impact.total,
      charge: impact.total - impact.retryReserve,
      cancelledAt: null,
      settled: false,
      changeSummary: summary,
    };
    this.setStatus(record, "producing", now);
    return { ok: true, value: undefined };
  }

  async deleteProject(projectId: string): Promise<ActionResult> {
    this.tick();
    const record = this.live(projectId);
    if (!record) return { ok: false, code: "not_found" };
    if (record.production?.type === "sim" && !record.production.settled) {
      record.production.cancelledAt = this.now();
      this.tick();
    }
    // Tombstone: hidden everywhere, financial history is kept.
    record.deleted = true;
    return { ok: true, value: undefined };
  }

  async createOrder(packageId: string): Promise<ActionResult<{ orderId: string }>> {
    const pkg = PACKAGES.find((p) => p.id === packageId);
    if (!pkg) return { ok: false, code: "invalid_input" };
    const now = this.now();
    const id = randomUUID();
    const code = `DH${shortCode(`${id}:${now}`)}${shortCode(id)}`;
    this.orders.set(id, {
      id,
      code,
      packageId: pkg.id,
      credits: pkg.credits,
      amountVnd: pkg.priceVnd,
      status: "pending",
      createdAt: iso(now),
      expiresAt: iso(now + ORDER_TTL_MS),
      transferNote: `PHIMAI ${code}`,
    });
    return { ok: true, value: { orderId: id } };
  }

  async simulateIpn(orderId: string, outcome: "paid" | "failed"): Promise<ActionResult> {
    this.tick();
    const order = this.orders.get(orderId);
    if (!order) return { ok: false, code: "not_found" };
    // Duplicate IPN: acknowledge, never credit twice.
    if (order.status === outcome) return { ok: true, value: undefined };
    if (order.status !== "pending" && order.status !== "confirming") {
      return { ok: false, code: "invalid_state" };
    }
    order.status = outcome;
    if (outcome === "paid") {
      this.ledger.push({
        at: this.now(),
        kind: "topup",
        amount: order.credits,
        project: null,
        note: `Nạp gói ${order.credits} credit · đơn ${order.code}`,
      });
    }
    return { ok: true, value: undefined };
  }

  async markTransferred(orderId: string): Promise<ActionResult> {
    this.tick();
    const order = this.orders.get(orderId);
    if (!order) return { ok: false, code: "not_found" };
    if (order.status !== "pending") return { ok: true, value: undefined };
    order.status = "confirming";
    return { ok: true, value: undefined };
  }

  async setConsent(consent: ConsentSettings): Promise<ActionResult> {
    this.consent = { ...consent };
    return { ok: true, value: undefined };
  }

  async startDraft(projectId: string): Promise<ActionResult> {
    this.tick();
    const record = this.live(projectId);
    if (!record) return { ok: false, code: "not_found" };
    if (this.status(record) !== "draft") return { ok: false, code: "invalid_state" };
    if (this.balance().available < SAMPLE_RATES.preproductionFlat) {
      return { ok: false, code: "insufficient_credit" };
    }
    this.startPreproduction(record, this.now(), 1);
    return { ok: true, value: undefined };
  }

  // -------------------------------------------------------------- internals

  private live(projectId: string): ProjectRecord | null {
    const record = this.projects.get(projectId);
    return record && !record.deleted ? record : null;
  }

  private status(record: ProjectRecord): ProjectStatus {
    return record.detail.status;
  }

  private setStatus(record: ProjectRecord, status: ProjectStatus, at: number): void {
    record.detail.status = status;
    record.detail.updatedAt = iso(at);
  }

  private summary(record: ProjectRecord): ProjectSummary {
    const { detail } = record;
    return {
      id: detail.id,
      title: detail.title,
      status: detail.status,
      aspectRatio: detail.aspectRatio,
      targetSeconds: detail.targetSeconds,
      sceneCount: record.plan?.scenes.length ?? 0,
      updatedAt: detail.updatedAt,
      publishedVersion: record.versions.length
        ? Math.max(...record.versions.map((v) => v.version))
        : null,
    };
  }

  private balance(): CreditBalance {
    let available = 0;
    for (const event of this.ledger) if (event.kind !== "charge") available += event.amount;
    let held = 0;
    for (const record of this.projects.values()) {
      const pre = record.pre;
      if (pre?.type === "sim" && !pre.settled) held += pre.held;
      const production = record.production;
      if (production?.type === "sim" && !production.settled) held += production.held;
      if (
        production?.type === "frozen" &&
        (production.value.state === "running" || production.value.state === "needs_review")
      ) {
        held += production.value.heldCredits;
      }
    }
    return { available, held };
  }

  private record(
    at: number,
    kind: LedgerKind,
    amount: number,
    project: ProjectRecord | null,
    note: string,
  ): void {
    this.ledger.push({ at, kind, amount, project: project?.detail.title ?? null, note });
  }

  private validChange(plan: Plan, change: RevisionChange): boolean {
    const hasScene = (index: number) => plan.scenes.some((s) => s.index === index);
    switch (change.kind) {
      case "dialogue":
        return (
          hasScene(change.sceneIndex) &&
          change.lines.length <= 6 &&
          change.lines.every((l) => l.text.trim().length > 0 && l.text.length <= 240)
        );
      case "appearance":
        return (
          plan.characters.some((c) => c.id === change.characterId) &&
          change.appearance.trim().length > 0 &&
          change.appearance.length <= 400
        );
      case "reorder":
        return (
          change.order.length === plan.scenes.length &&
          new Set(change.order).size === change.order.length &&
          change.order.every(hasScene)
        );
      case "regenerate":
        return hasScene(change.sceneIndex);
    }
  }

  private startPreproduction(record: ProjectRecord, now: number, nextPlanVersion: number): void {
    const fee = SAMPLE_RATES.preproductionFlat;
    this.record(now, "hold", -fee, record, "Tạm giữ cho tiền kỳ");
    record.pre = {
      type: "sim",
      runId: randomUUID(),
      startedAt: now,
      held: fee,
      settled: false,
      nextPlanVersion,
    };
    this.setStatus(record, "preproduction", now);
  }

  private simulatePre(record: ProjectRecord, pre: SimPreproduction, now: number): Preproduction {
    const elapsed = now - pre.startedAt;
    const steps = PRE_STEPS.map((step, i): RunStep => {
      const start = i * PRE_STEP_MS;
      const end = start + PRE_STEP_MS;
      const state = elapsed >= end ? "done" : elapsed >= start ? "running" : "pending";
      const detail =
        state === "done"
          ? `Xong · ${formatSeconds(PRE_STEP_MS / 1000)}`
          : state === "running"
            ? "Đang chạy"
            : "Đang chờ";
      return { ...step, state, detail };
    });
    return {
      runId: pre.runId,
      projectId: record.detail.id,
      steps,
      finished: elapsed >= PRE_STEPS.length * PRE_STEP_MS,
    };
  }

  private schedule(production: SimProduction, plan: Plan): Map<number, number> {
    const starts = new Map<number, number>();
    let slot = 0;
    for (const scene of plan.scenes) {
      if (!production.work.has(scene.index)) continue;
      const dependency = scene.dependsOn;
      const depStart = dependency !== null ? starts.get(dependency) : undefined;
      const start =
        depStart !== undefined ? depStart + SHOT_MS : slot++ * SHOT_STAGGER_MS;
      starts.set(scene.index, start);
    }
    return starts;
  }

  private trackState(track: TrackKind, elapsed: number): JobState {
    if (elapsed < 0) return "queued";
    switch (track) {
      case "image":
        return elapsed < 1200 ? "running" : "succeeded";
      case "video":
        if (elapsed < 1200) return "queued";
        if (elapsed < 3000) return "waiting_provider";
        return elapsed < SHOT_MS ? "running" : "succeeded";
      case "dialogue":
        return elapsed < 1500 ? "running" : "succeeded";
      case "sound":
        if (elapsed < 500) return "queued";
        return elapsed < 2000 ? "running" : "succeeded";
    }
  }

  private simulateProduction(
    record: ProjectRecord,
    production: SimProduction,
    now: number,
  ): ProductionRun {
    const plan = record.plan;
    const scenes = plan?.scenes ?? [];
    const starts = plan ? this.schedule(production, plan) : new Map<number, number>();
    const effectiveNow = production.cancelledAt ?? now;
    const elapsed = effectiveNow - production.startedAt;

    const shots = scenes.map((scene): ShotJob => {
      const base = { sceneIndex: scene.index, title: scene.title, dependsOn: scene.dependsOn };
      const tracksToRun = production.work.get(scene.index);
      if (!tracksToRun) {
        const state: JobState = production.alreadyDone.has(scene.index) ? "succeeded" : "reused";
        return {
          ...base,
          state,
          attempt: 1,
          tracks: { image: state, video: state, dialogue: state, sound: state },
        };
      }
      const start = starts.get(scene.index) ?? 0;
      const tracks = Object.fromEntries(
        ALL_TRACKS.map((track) => {
          if (!tracksToRun.includes(track)) return [track, "reused" as JobState];
          let state = this.trackState(track, elapsed - start);
          if (production.cancelledAt !== null && state !== "succeeded") state = "cancelled";
          return [track, state];
        }),
      ) as Record<TrackKind, JobState>;
      const values = Object.values(tracks);
      const state: JobState = values.every((s) => s === "succeeded" || s === "reused")
        ? "succeeded"
        : values.includes("cancelled")
          ? "cancelled"
          : values.includes("running")
            ? "running"
            : values.includes("waiting_provider")
              ? "waiting_provider"
              : "queued";
      return { ...base, state, tracks, attempt: 1 };
    });

    const shotsEnd = Math.max(0, ...[...starts.values()].map((s) => s + SHOT_MS));
    const renderEnd = shotsEnd + RENDER_MS;
    const working = shots.filter((s) => production.work.has(s.sceneIndex));
    const done = working.filter((s) => s.state === "succeeded").length;
    const fraction = working.length ? done / working.length : 1;
    const state: ProductionRun["state"] =
      production.cancelledAt !== null
        ? "cancelled"
        : elapsed >= renderEnd
          ? "succeeded"
          : elapsed >= shotsEnd
            ? "rendering"
            : "running";
    const used =
      state === "succeeded"
        ? production.charge
        : Math.round(
            (production.charge - SAMPLE_RATES.renderFlat) * fraction,
          );
    return {
      runId: production.runId,
      projectId: record.detail.id,
      quoteId: production.quoteId,
      kind: production.kind,
      state,
      shots,
      heldCredits: production.held,
      usedCredits: Math.max(0, used),
      issues: [],
      etaMinutes:
        state === "running" || state === "rendering"
          ? Math.max(1, Math.ceil((renderEnd - elapsed) / MINUTE))
          : null,
      live: true,
    };
  }

  /** Settles every finished simulation exactly once. Called before every read and mutation. */
  private tick(): void {
    const now = this.now();
    for (const record of this.projects.values()) {
      const pre = record.pre;
      if (pre?.type === "sim" && !pre.settled) {
        const snapshot = this.simulatePre(record, pre, now);
        if (snapshot.finished) {
          pre.settled = true;
          const doneAt = pre.startedAt + PRE_STEPS.length * PRE_STEP_MS;
          this.record(doneAt, "charge", -pre.held, record, "Trừ phí tiền kỳ từ khoản giữ");
          const previous = record.plan;
          record.plan = previous
            ? { ...structuredClone(previous), version: pre.nextPlanVersion, approved: false }
            : templatePlan(
                record.detail.id,
                record.detail.idea,
                record.detail.aspectRatio,
                record.detail.targetSeconds,
                pre.nextPlanVersion,
              );
          record.quote = buildQuote(record.plan, doneAt);
          this.setStatus(record, "awaiting_approval", doneAt);
        }
      }

      const production = record.production;
      if (production?.type === "sim" && !production.settled) {
        const run = this.simulateProduction(record, production, now);
        if (run.state === "succeeded" || run.state === "cancelled") {
          production.settled = true;
          const at = production.cancelledAt ?? now;
          const charged = run.usedCredits;
          this.record(at, "charge", -charged, record, `Trừ chi phí thực tế (${production.quoteId})`);
          const release = production.held - charged;
          if (release > 0) {
            this.record(at, "release", release, record, "Hoàn phần tạm giữ chưa dùng");
          }
          if (run.state === "succeeded" && record.plan) {
            const version = (record.versions.at(-1)?.version ?? 0) + 1;
            record.versions.push({
              version,
              createdAt: iso(at),
              durationSeconds: totalSeconds(record.plan),
              aspectRatio: record.plan.aspectRatio,
              changeSummary: production.changeSummary,
              chargedCredits: charged,
              heldCredits: production.held,
              refundedCredits: release,
            });
            this.setStatus(record, "completed", at);
          } else {
            this.setStatus(record, record.versions.length ? "completed" : "cancelled", at);
          }
        }
      }
    }
    for (const order of this.orders.values()) {
      if (order.status === "pending" && Date.parse(order.expiresAt) <= now) {
        order.status = "expired";
      }
    }
  }

  // ------------------------------------------------------------------ seed

  private seed(now: number): void {
    const add = (
      id: string,
      title: string,
      status: ProjectStatus,
      plan: Plan | null,
      ageMs: number,
      idea: string,
    ): ProjectRecord => {
      const record: ProjectRecord = {
        detail: {
          id,
          title,
          status,
          aspectRatio: plan?.aspectRatio ?? "9:16",
          targetSeconds: plan?.targetSeconds ?? 30,
          sceneCount: plan?.scenes.length ?? 0,
          updatedAt: iso(now - ageMs),
          publishedVersion: null,
          idea,
          style: "story",
          subtitles: true,
          voice: true,
          createdAt: iso(now - ageMs - DAY),
          failureNote: null,
        },
        deleted: false,
        plan,
        pre: null,
        quote: null,
        production: null,
        versions: [],
        failureNote: null,
      };
      this.projects.set(id, record);
      return record;
    };
    const event = (at: number, kind: LedgerKind, amount: number, project: string | null, note: string) =>
      this.ledger.push({ at, kind, amount, project, note });
    const preFee = SAMPLE_RATES.preproductionFlat;

    event(now - 7 * DAY, "topup", 3_000, null, "Nạp gói 3.000 credit · đơn DH5E21A7C0");
    event(now - 7 * DAY + HOUR, "topup", 1_200, null, "Nạp gói 1.200 credit · đơn DH9B0C44F1");

    // 1. Completed film with two published versions.
    const banhMiTitle = "Cô bé bán bánh mì và chú mèo biết nói";
    const banhMi = add("du-an-banh-mi", banhMiTitle, "completed", banhMiPlan("du-an-banh-mi", 4, true), 3 * DAY, "Cô bé bán bánh mì ở phố cổ Hà Nội và chú mèo biết nói.");
    const banhMiQuote = buildQuote(banhMiPlan("du-an-banh-mi", 3, false), now - 6 * DAY);
    const banhMiSub = banhMiQuote.total - banhMiQuote.retryReserve;
    event(now - 6 * DAY - HOUR, "hold", -preFee, banhMiTitle, "Tạm giữ cho tiền kỳ");
    event(now - 6 * DAY - HOUR, "charge", -preFee, banhMiTitle, "Trừ phí tiền kỳ từ khoản giữ");
    event(now - 6 * DAY, "hold", -banhMiQuote.total, banhMiTitle, `Tạm giữ cho báo giá ${banhMiQuote.id}`);
    event(now - 5 * DAY, "charge", -banhMiSub, banhMiTitle, `Trừ chi phí thực tế (${banhMiQuote.id})`);
    event(now - 5 * DAY, "release", banhMiQuote.retryReserve, banhMiTitle, "Hoàn phần tạm giữ chưa dùng");
    const revision = analyzeRevision(banhMiPlan("du-an-banh-mi", 3, true), {
      kind: "dialogue",
      sceneIndex: 3,
      lines: [{ speaker: "Mướp", text: "Bánh mì hôm nay thơm quá!" }],
    });
    event(now - 3 * DAY - HOUR, "hold", -revision.total, banhMiTitle, "Tạm giữ cho chỉnh sửa (Sửa lời thoại cảnh 3)");
    event(now - 3 * DAY, "charge", -(revision.total - revision.retryReserve), banhMiTitle, "Trừ chi phí thực tế");
    if (revision.retryReserve > 0) {
      event(now - 3 * DAY, "release", revision.retryReserve, banhMiTitle, "Hoàn phần tạm giữ chưa dùng");
    }
    banhMi.versions.push(
      {
        version: 1,
        createdAt: iso(now - 5 * DAY),
        durationSeconds: 42,
        aspectRatio: "9:16",
        changeSummary: "Bản đầu tiên",
        chargedCredits: banhMiSub,
        heldCredits: banhMiQuote.total,
        refundedCredits: banhMiQuote.retryReserve,
      },
      {
        version: 2,
        createdAt: iso(now - 3 * DAY),
        durationSeconds: 42,
        aspectRatio: "9:16",
        changeSummary: "Sửa lời thoại cảnh 3",
        chargedCredits: revision.total - revision.retryReserve,
        heldCredits: revision.total,
        refundedCredits: revision.retryReserve,
      },
    );

    // 2. Failed first production: nothing published, unused hold released.
    const thuTitle = "Mùa thu Hà Nội";
    const thuPlan = templatePlan("du-an-mua-thu", "Một bức thư tình gửi mùa thu Hà Nội, lá vàng và hồ Gươm.", "16:9", 30, 1);
    const thu = add("du-an-mua-thu", thuTitle, "failed", { ...thuPlan, approved: true }, 2 * DAY, thuPlan.logline);
    const thuQuote = buildQuote(thuPlan, now - 2 * DAY - HOUR);
    event(now - 2 * DAY - 2 * HOUR, "hold", -preFee, thuTitle, "Tạm giữ cho tiền kỳ");
    event(now - 2 * DAY - 2 * HOUR, "charge", -preFee, thuTitle, "Trừ phí tiền kỳ từ khoản giữ");
    event(now - 2 * DAY - HOUR, "hold", -thuQuote.total, thuTitle, `Tạm giữ cho báo giá ${thuQuote.id}`);
    event(now - 2 * DAY, "charge", -220, thuTitle, "Trừ chi phí các tác vụ đã chạy");
    event(now - 2 * DAY, "release", thuQuote.total - 220, thuTitle, "Hoàn phần tạm giữ chưa dùng");
    thu.failureNote =
      "Nhà cung cấp video liên tục trả kết quả lỗi ở cảnh 3 sau 2 lần thử lại. Hệ thống đã dừng để không tốn thêm credit.";
    thu.production = {
      type: "frozen",
      value: {
        runId: "run-mua-thu",
        projectId: "du-an-mua-thu",
        quoteId: thuQuote.id,
        kind: "production",
        state: "failed",
        shots: thuPlan.scenes.map((scene) => {
          const state: JobState = scene.index < 3 ? "succeeded" : scene.index === 3 ? "failed" : "cancelled";
          return {
            sceneIndex: scene.index,
            title: scene.title,
            state,
            dependsOn: scene.dependsOn,
            attempt: scene.index === 3 ? 3 : 1,
            tracks: { image: scene.index <= 3 ? "succeeded" : state, video: state, dialogue: scene.index <= 3 ? "succeeded" : state, sound: scene.index <= 3 ? "succeeded" : state },
          };
        }),
        heldCredits: thuQuote.total,
        usedCredits: 220,
        issues: [
          { id: "i-thu-1", sceneIndex: 3, severity: "error", category: "Nhà cung cấp", message: "Video cảnh 3 lỗi định dạng ở cả 3 lần tạo.", resolved: false },
        ],
        etaMinutes: null,
        live: false,
      },
    };

    // 3. Producing (static sample showing every shot state).
    const senTitle = "Bà ngoại và vườn sen";
    const senPlan = { ...templatePlan("du-an-vuon-sen", "Bà ngoại dạy cháu gái hái sen lúc bình minh ở Đồng Tháp.", "9:16", 36, 2), approved: true };
    const sen = add("du-an-vuon-sen", senTitle, "producing", senPlan, 20 * MINUTE, senPlan.logline);
    const senQuote = buildQuote(senPlan, now - HOUR);
    event(now - 90 * MINUTE, "hold", -preFee, senTitle, "Tạm giữ cho tiền kỳ");
    event(now - 90 * MINUTE, "charge", -preFee, senTitle, "Trừ phí tiền kỳ từ khoản giữ");
    event(now - HOUR, "hold", -senQuote.total, senTitle, `Tạm giữ cho báo giá ${senQuote.id}`);
    const senStates: [JobState, Record<TrackKind, JobState>, number][] = [
      ["succeeded", { image: "succeeded", video: "succeeded", dialogue: "succeeded", sound: "succeeded" }, 1],
      ["succeeded", { image: "succeeded", video: "succeeded", dialogue: "succeeded", sound: "succeeded" }, 2],
      ["waiting_provider", { image: "succeeded", video: "waiting_provider", dialogue: "succeeded", sound: "succeeded" }, 1],
      ["running", { image: "running", video: "queued", dialogue: "succeeded", sound: "running" }, 1],
      ["running", { image: "succeeded", video: "running", dialogue: "running", sound: "queued" }, 1],
      ["queued", { image: "queued", video: "queued", dialogue: "queued", sound: "queued" }, 1],
    ];
    sen.production = {
      type: "frozen",
      value: {
        runId: "run-vuon-sen",
        projectId: "du-an-vuon-sen",
        quoteId: senQuote.id,
        kind: "production",
        state: "running",
        shots: senPlan.scenes.map((scene, i) => {
          const [state, tracks, attempt] = senStates[i] ?? senStates[5]!;
          return { sceneIndex: scene.index, title: scene.title, state, tracks, attempt, dependsOn: scene.dependsOn };
        }),
        heldCredits: senQuote.total,
        usedCredits: 310,
        issues: [
          { id: "i-sen-1", sceneIndex: 2, severity: "info", category: "Tự sửa", message: "Lần 1 khung hình bị nhòe; Kiểm định đã yêu cầu tạo lại (lần 2 đạt).", resolved: true },
          { id: "i-sen-2", sceneIndex: 1, severity: "info", category: "Lời thoại", message: "Độ rõ lời thoại đạt ngưỡng tham khảo.", resolved: true },
        ],
        etaMinutes: 6,
        live: false,
      },
    };

    // 4. Paused for the owner's review.
    const giayTitle = "Hiệp sĩ giấy";
    const giayPlan = { ...templatePlan("du-an-hiep-si", "Một hiệp sĩ gấp bằng giấy báo phiêu lưu trên bàn học của một cậu bé.", "16:9", 30, 1), approved: true };
    const giay = add("du-an-hiep-si", giayTitle, "needs_review", giayPlan, 5 * HOUR, giayPlan.logline);
    const giayQuote = buildQuote(giayPlan, now - 6 * HOUR);
    event(now - 7 * HOUR, "hold", -preFee, giayTitle, "Tạm giữ cho tiền kỳ");
    event(now - 7 * HOUR, "charge", -preFee, giayTitle, "Trừ phí tiền kỳ từ khoản giữ");
    event(now - 6 * HOUR, "hold", -giayQuote.total, giayTitle, `Tạm giữ cho báo giá ${giayQuote.id}`);
    giay.production = {
      type: "frozen",
      value: {
        runId: "run-hiep-si",
        projectId: "du-an-hiep-si",
        quoteId: giayQuote.id,
        kind: "production",
        state: "needs_review",
        shots: giayPlan.scenes.map((scene) => {
          const state: JobState = scene.index < 4 ? "succeeded" : scene.index === 4 ? "needs_review" : "queued";
          const tracks: Record<TrackKind, JobState> =
            scene.index === 4
              ? { image: "succeeded", video: "needs_review", dialogue: "succeeded", sound: "succeeded" }
              : { image: state, video: state, dialogue: state, sound: state };
          return { sceneIndex: scene.index, title: scene.title, state, tracks, attempt: scene.index === 4 ? 3 : 1, dependsOn: scene.dependsOn };
        }),
        heldCredits: giayQuote.total,
        usedCredits: 470,
        issues: [
          { id: "i-giay-1", sceneIndex: 4, severity: "warning", category: "Tính liên tục", message: "Màu mũ của hiệp sĩ ở cảnh 4 khác cảnh 3 (đỏ → xanh) sau 2 lần sửa.", resolved: false },
          { id: "i-giay-2", sceneIndex: 2, severity: "info", category: "Thời lượng", message: "Cảnh 2 dài hơn kế hoạch 0,3 giây, nằm trong ngưỡng cho phép.", resolved: true },
        ],
        etaMinutes: null,
        live: false,
      },
    };

    // 5. Cancelled at the quote stage.
    const choTitle = "Phiên chợ nổi Cái Răng";
    add("du-an-cho-noi", choTitle, "cancelled", templatePlan("du-an-cho-noi", "Một ngày ở chợ nổi miền Tây qua mắt cô bán trái cây.", "9:16", 30, 1), 4 * DAY, "Một ngày ở chợ nổi miền Tây qua mắt cô bán trái cây.");
    event(now - 4 * DAY - HOUR, "hold", -preFee, choTitle, "Tạm giữ cho tiền kỳ");
    event(now - 4 * DAY - HOUR, "charge", -preFee, choTitle, "Trừ phí tiền kỳ từ khoản giữ");

    // 6. Awaiting approval: the quote (1.160) exceeds the available balance on purpose.
    const xeTitle = "Chuyến xe buýt cuối cùng";
    const xe = add("du-an-xe-buyt", xeTitle, "awaiting_approval", xeBuytPlan("du-an-xe-buyt", 3, false), 30 * MINUTE, "Bác tài xe buýt và cô nữ sinh trên chuyến xe cuối ngày.");
    event(now - 40 * MINUTE, "hold", -preFee, xeTitle, "Tạm giữ cho tiền kỳ");
    event(now - 40 * MINUTE, "charge", -preFee, xeTitle, "Trừ phí tiền kỳ từ khoản giữ");
    xe.quote = buildQuote(xe.plan!, now);

    // 7. Draft: uploaded script, preproduction not started.
    add("du-an-ngon-hai-dang", "Người gác hải đăng", "draft", null, 2 * HOUR, "Tệp tải lên: nguoi-gac-hai-dang.docx");

    // 8. Preproduction running live (simulated from server start).
    const dieuTitle = "Cậu bé thả diều";
    const dieu = add("du-an-tha-dieu", dieuTitle, "preproduction", null, 0, "Cậu bé miền biển làm con diều đầu tiên cùng ông nội.");
    this.startPreproduction(dieu, now - PRE_STEP_MS * 1.5, 1);
    dieu.detail.targetSeconds = 30;

    this.ledger.sort((a, b) => a.at - b.at);
  }
}

const GLOBAL_KEY = Symbol.for("phimai.web.mockStudioStore");

/** Process-wide singleton so Next.js dev reloads keep the same sample state. */
export function getMockStore(): MockStudioStore {
  const holder = globalThis as unknown as Record<symbol, MockStudioStore | undefined>;
  holder[GLOBAL_KEY] ??= new MockStudioStore();
  return holder[GLOBAL_KEY];
}
