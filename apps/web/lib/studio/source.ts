// The Studio's only data entry point. Pages and server actions call `getStudioDataSource()`;
// they never import an implementation directly.
//
// Fail closed (ADR 0004, ADR 0005): the mock source is a test identity with sample data, so it is
// served only when PHIMAI_ENV is local or test AND PHIMAI_WEB_DATA_SOURCE=mock. Any other
// combination returns null and the Studio renders "chưa sẵn sàng" instead of fake data.
import "server-only";

import { getMockStore } from "./mock/store";
import type {
  ActionResult,
  CreditBalance,
  CreditPackage,
  ConsentSettings,
  FilmVersion,
  LedgerEntry,
  PaymentOrder,
  Plan,
  Preproduction,
  ProductionRun,
  ProjectDetail,
  ProjectSummary,
  Quote,
  RevisionChange,
  RevisionImpact,
  AspectRatio,
  FilmStyle,
  Viewer,
} from "./types";

export interface NewProjectInput {
  title: string;
  source: "idea" | "upload";
  idea: string;
  uploadName: string | null;
  aspectRatio: AspectRatio;
  targetSeconds: number;
  style: FilmStyle;
  subtitles: boolean;
  voice: boolean;
}

export interface StudioDataSource {
  readonly mode: "mock";
  getViewer(): Promise<Viewer>;
  getCreditBalance(): Promise<CreditBalance>;
  listProjects(): Promise<ProjectSummary[]>;
  getProject(projectId: string): Promise<ProjectDetail | null>;
  getPlan(projectId: string): Promise<Plan | null>;
  getPreproduction(projectId: string): Promise<Preproduction | null>;
  getQuote(projectId: string): Promise<Quote | null>;
  getProduction(projectId: string): Promise<ProductionRun | null>;
  listFilmVersions(projectId: string): Promise<FilmVersion[]>;
  previewRevision(projectId: string, change: RevisionChange): Promise<RevisionImpact | null>;
  listLedger(): Promise<LedgerEntry[]>;
  listPackages(): Promise<CreditPackage[]>;
  getOrder(orderId: string): Promise<PaymentOrder | null>;
  getConsent(): Promise<ConsentSettings>;
  preproductionEstimate(): Promise<number>;

  createProject(input: NewProjectInput): Promise<ActionResult<{ projectId: string }>>;
  requestRewrite(projectId: string, note: string): Promise<ActionResult>;
  refreshQuote(projectId: string): Promise<ActionResult>;
  approveQuote(projectId: string, quoteId: string, planVersion: number): Promise<ActionResult>;
  cancelRun(projectId: string): Promise<ActionResult>;
  resolveReview(projectId: string, decision: "retry" | "accept"): Promise<ActionResult>;
  approveRevision(
    projectId: string,
    change: RevisionChange,
    expectedTotal: number,
  ): Promise<ActionResult>;
  deleteProject(projectId: string): Promise<ActionResult>;
  startDraft(projectId: string): Promise<ActionResult>;
  createOrder(packageId: string): Promise<ActionResult<{ orderId: string }>>;
  /** User says they transferred: shows "đang xác nhận". Never grants credit (handouts §5). */
  markTransferred(orderId: string): Promise<ActionResult>;
  /** Mock-only stand-in for a verified IPN. Real sources leave it undefined, hiding the controls. */
  simulateIpn?(orderId: string, outcome: "paid" | "failed"): Promise<ActionResult>;
  setConsent(consent: ConsentSettings): Promise<ActionResult>;
}

export type DataSourceConfig =
  | { kind: "mock" }
  | { kind: "unavailable"; reason: "not_configured" | "mock_forbidden" };

const MOCK_ENVIRONMENTS = new Set(["local", "test"]);

export function resolveDataSourceConfig(env: {
  PHIMAI_ENV?: string | undefined;
  PHIMAI_WEB_DATA_SOURCE?: string | undefined;
}): DataSourceConfig {
  if (env.PHIMAI_WEB_DATA_SOURCE !== "mock") return { kind: "unavailable", reason: "not_configured" };
  if (!env.PHIMAI_ENV || !MOCK_ENVIRONMENTS.has(env.PHIMAI_ENV)) {
    return { kind: "unavailable", reason: "mock_forbidden" };
  }
  return { kind: "mock" };
}

export function getStudioDataSource(): StudioDataSource | null {
  const config = resolveDataSourceConfig({
    PHIMAI_ENV: process.env.PHIMAI_ENV,
    PHIMAI_WEB_DATA_SOURCE: process.env.PHIMAI_WEB_DATA_SOURCE,
  });
  return config.kind === "mock" ? getMockStore() : null;
}
