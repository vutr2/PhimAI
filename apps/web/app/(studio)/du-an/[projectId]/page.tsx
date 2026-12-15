import { notFound, redirect } from "next/navigation";

import { isValidId, projectHref } from "@/lib/studio/routes";
import { getAuthorizedDataSource } from "@/lib/studio/authorized";

/** /du-an/[id] lands on the stage that needs the owner's attention. */
export default async function ProjectIndex({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = await params;
  const source = await getAuthorizedDataSource();
  if (!source || !isValidId(projectId)) notFound();
  const project = await source.getProject(projectId);
  if (!project) notFound();
  redirect(projectHref(project));
}
