import type { ProjectStatus, ProjectSummary } from "./types";

export type ProjectStage = "ke-hoach" | "tien-ky" | "bao-gia" | "san-xuat" | "ket-qua" | "chinh-sua";

/** Where a project's card and /du-an/[id] land, based on what the owner needs to do next. */
export function stageForStatus(status: ProjectStatus): ProjectStage {
  switch (status) {
    case "preproduction":
      return "tien-ky";
    case "producing":
    case "needs_review":
    case "failed":
      return "san-xuat";
    case "completed":
      return "ket-qua";
    case "draft":
    case "awaiting_approval":
    case "cancelled":
      return "ke-hoach";
  }
}

export function projectPath(projectId: string, stage?: ProjectStage): string {
  const base = `/du-an/${encodeURIComponent(projectId)}`;
  return stage ? `${base}/${stage}` : base;
}

export function projectHref(project: Pick<ProjectSummary, "id" | "status">): string {
  return projectPath(project.id, stageForStatus(project.status));
}

const ID_PATTERN = /^[A-Za-z0-9-]{1,64}$/;

/** Route and form ids are opaque; reject anything else before it reaches a data source. */
export function isValidId(value: unknown): value is string {
  return typeof value === "string" && ID_PATTERN.test(value);
}
