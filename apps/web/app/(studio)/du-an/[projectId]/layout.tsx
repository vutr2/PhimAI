import Link from "next/link";
import { notFound } from "next/navigation";
import type { ReactNode } from "react";

import { ProjectStepperNav } from "@/components/client/project-stepper";
import { Icon } from "@/components/icons";
import { studioStyles as s } from "@/components/studio";
import { Mono, StatusBadge, uiStyles as ui } from "@/components/ui";
import { projectStatusMeta } from "@/lib/studio/labels";
import { isValidId } from "@/lib/studio/routes";
import { getAuthorizedDataSource } from "@/lib/studio/authorized";

export default async function ProjectLayout({
  children,
  params,
}: {
  children: ReactNode;
  params: Promise<{ projectId: string }>;
}) {
  const { projectId } = await params;
  const source = await getAuthorizedDataSource();
  if (!source || !isValidId(projectId)) notFound();
  const project = await source.getProject(projectId);
  if (!project) notFound();

  return (
    <>
      <header className={s.projectHeader}>
        <Link href="/studio" className={s.backLink}>
          <Icon name="chevronLeft" size={16} /> Tất cả dự án
        </Link>
        <div className={s.spread}>
          <div className={s.stackSm}>
            <h1 className={ui.pageTitle}>{project.title}</h1>
            <div className={s.row}>
              <StatusBadge meta={projectStatusMeta[project.status]} />
              <Mono className={s.caption}>
                {project.aspectRatio} · {project.targetSeconds} giây
                {project.sceneCount > 0 && ` · ${project.sceneCount} cảnh`}
              </Mono>
            </div>
          </div>
        </div>
        <ProjectStepperNav
          projectId={project.id}
          status={project.status}
          published={project.publishedVersion !== null}
        />
      </header>
      {children}
    </>
  );
}
