import { notFound, redirect } from "next/navigation";

import { isValidId, projectHref } from "@/lib/studio/routes";
import { getStudioDataSource } from "@/lib/studio/source";

/** /du-an/[id] lands on the stage that needs the owner's attention. */
export default async function ProjectIndex({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = await params;
  const source = getStudioDataSource();
  if (!source || !isValidId(projectId)) notFound();
  const project = await source.getProject(projectId);
  if (!project) notFound();
  redirect(projectHref(project));
}
