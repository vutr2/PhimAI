"use client";

import { useSelectedLayoutSegment } from "next/navigation";

import type { ProjectStage } from "@/lib/studio/routes";
import type { ProjectStatus } from "@/lib/studio/types";

import { ProjectStepper } from "../studio";

const STAGES = new Set<ProjectStage>(["ke-hoach", "tien-ky", "bao-gia", "san-xuat", "ket-qua", "chinh-sua"]);

export function ProjectStepperNav({
  projectId,
  status,
  published,
}: {
  projectId: string;
  status: ProjectStatus;
  published: boolean;
}) {
  const segment = useSelectedLayoutSegment();
  const current = segment && STAGES.has(segment as ProjectStage) ? (segment as ProjectStage) : "ke-hoach";
  return (
    <ProjectStepper projectId={projectId} status={status} published={published} current={current} />
  );
}
