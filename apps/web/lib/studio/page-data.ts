import "server-only";

import { notFound } from "next/navigation";

import { isValidId } from "./routes";
import { getAuthorizedDataSource } from "./authorized";
import type { StudioDataSource } from "./source";
import type { ProjectDetail } from "./types";

/** Resolves the data source and the owner's project, or renders the shared 404. */
export async function loadProject(
  params: Promise<{ projectId: string }>,
): Promise<{ source: StudioDataSource; project: ProjectDetail }> {
  const { projectId } = await params;
  const source = await getAuthorizedDataSource();
  if (!source || !isValidId(projectId)) notFound();
  const project = await source.getProject(projectId);
  if (!project) notFound();
  return { source, project };
}
