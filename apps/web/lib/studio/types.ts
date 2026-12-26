// UI view models for the Studio. These describe what screens render, not the wire contract.
// When the /v1 endpoints exist (P02–P09), the API data source maps generated OpenAPI types
// (@phimai/contracts) onto these models; no second hand-written copy of the wire schema is kept
// (ADR 0005).

export type AspectRatio = "9:16" | "16:9";
export type FilmStyle = "story" | "animation";
export type AgentRole = "director" | "producer" | "verifier";

export type ProjectStatus =
  | "draft"
  | "preproduction"
  | "awaiting_approval"
  | "producing"
  | "completed"
  | "needs_review"
  | "failed"
  | "cancelled";

export type StepState = "pending" | "running" | "done" | "failed";

export type JobState =
  | "queued"
  | "running"
  | "waiting_provider"
  | "succeeded"
  | "failed"
  | "needs_review"
  | "reused"
  | "cancelled";

export type TrackKind = "image" | "video" | "dialogue" | "sound";

export interface Viewer {
  displayName: string;
  isTestIdentity: boolean;
}

export interface CreditBalance {
  /** Spendable credits. */
  available: number;
  /** Credits held for approved, unsettled work. */
  held: number;
}

export interface ProjectSummary {
  id: string;
  title: string;
  status: ProjectStatus;
  aspectRatio: AspectRatio;
  targetSeconds: number;
  sceneCount: number;
  updatedAt: string;
  /** Latest published film version, if any. A failed revision never removes it. */
  publishedVersion: number | null;
}

export interface ProjectDetail extends ProjectSummary {
  idea: string;
  style: FilmStyle;
  subtitles: boolean;
  voice: boolean;
  createdAt: string;
  /** Plain-language reason shown when a run failed; never provider internals. */
  failureNote: string | null;
}

export interface DialogueLine {
  speaker: string;
  text: string;
}

export interface Scene {
  id: string;
  index: number;
  title: string;
  description: string;
  seconds: number;
  camera: string;
  characterIds: string[];
  dialogue: DialogueLine[];
  /** Scene whose reference frame this scene needs before it can start. */
  dependsOn: number | null;
}

export interface Character {
  id: string;
  name: string;
  role: string;
  appearance: string;
  voice: string;
}

export interface Plan {
  projectId: string;
  version: number;
  /** Draft plans are AI output not yet approved by the owner. */
  approved: boolean;
  aspectRatio: AspectRatio;
  targetSeconds: number;
  logline: string;
  characters: Character[];
  scenes: Scene[];
}

export interface QuoteLine {
  key: string;
  label: string;
  detail: string;
  credits: number;
}

export interface Quote {
  id: string;
  kind: "production" | "revision";
  projectId: string;
  planVersion: number;
  pricingVersion: string;
  issuedAt: string;
  expiresAt: string;
  lines: QuoteLine[];
  retryReserve: number;
  total: number;
}

export interface RunStep {
  id: string;
  label: string;
  agent: AgentRole | null;
  state: StepState;
  detail: string;
}

export interface Preproduction {
  runId: string;
  projectId: string;
  steps: RunStep[];
  finished: boolean;
}

export interface ShotJob {
  sceneIndex: number;
  title: string;
  state: JobState;
  tracks: Record<TrackKind, JobState>;
  dependsOn: number | null;
  attempt: number;
}

export interface VerifierIssue {
  id: string;
  sceneIndex: number | null;
  severity: "info" | "warning" | "error";
  category: string;
  message: string;
  resolved: boolean;
}

export interface ProductionRun {
  runId: string;
  projectId: string;
  quoteId: string;
  kind: "production" | "revision";
  state: "running" | "rendering" | "succeeded" | "failed" | "needs_review" | "cancelled";
  shots: ShotJob[];
  heldCredits: number;
  usedCredits: number;
  issues: VerifierIssue[];
  etaMinutes: number | null;
  /** False for static sample runs that will not emit progress events. */
  live: boolean;
}

export interface FilmVersion {
  version: number;
  createdAt: string;
  durationSeconds: number;
  aspectRatio: AspectRatio;
  changeSummary: string;
  chargedCredits: number;
  heldCredits: number;
  refundedCredits: number;
}

export type LedgerKind = "topup" | "hold" | "charge" | "release" | "refund" | "adjustment";

export interface LedgerEntry {
  id: string;
  at: string;
  kind: LedgerKind;
  /** Signed change in available credits. */
  amount: number;
  balanceAfter: number;
  projectTitle: string | null;
  note: string;
}

export interface CreditPackage {
  id: string;
  /** Credited on payment, bonus included. */
  credits: number;
  bonusCredits: number;
  priceVnd: number;
  highlight: boolean;
}

export type OrderStatus =
  | "pending"
  | "confirming"
  | "paid"
  | "failed"
  | "expired"
  | "refunded";

export interface PaymentOrder {
  id: string;
  code: string;
  packageId: string;
  credits: number;
  amountVnd: number;
  status: OrderStatus;
  createdAt: string;
  expiresAt: string;
  transferNote: string;
}

export type RevisionChange =
  | { kind: "dialogue"; sceneIndex: number; lines: DialogueLine[] }
  | { kind: "appearance"; characterId: string; appearance: string }
  | { kind: "reorder"; order: number[] }
  | { kind: "regenerate"; sceneIndex: number };

export interface RevisionImpact {
  change: RevisionChange;
  regenerate: { sceneIndex: number; tracks: TrackKind[] }[];
  reused: number[];
  rerender: boolean;
  lines: QuoteLine[];
  retryReserve: number;
  total: number;
}

export interface ConsentSettings {
  voiceProcessing: boolean;
  imageReferences: boolean;
}

export type ActionResult<T = undefined> =
  | { ok: true; value: T }
  | { ok: false; code: ActionErrorCode };

export type ActionErrorCode =
  | "not_found"
  | "invalid_input"
  | "quote_expired"
  | "plan_changed"
  | "insufficient_credit"
  | "invalid_state"
  | "overloaded";
