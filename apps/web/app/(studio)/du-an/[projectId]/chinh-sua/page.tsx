import type { Metadata } from "next";

import { RevisionEditor } from "@/components/client/revision-editor";
import { ButtonLink, EmptyState } from "@/components/ui";
import { loadProject } from "@/lib/studio/page-data";
import { projectHref } from "@/lib/studio/routes";

export const metadata: Metadata = { title: "Chỉnh sửa cảnh" };

export default async function RevisionPage({ params }: { params: Promise<{ projectId: string }> }) {
  const { source, project } = await loadProject(params);
  const [plan, balance] = await Promise.all([
    source.getPlan(project.id),
    source.getCreditBalance(),
  ]);

  if (!plan || project.status !== "completed" || project.publishedVersion === null) {
    return (
      <EmptyState
        icon="pencil"
        title="Chưa thể chỉnh sửa"
        action={
          <ButtonLink href={projectHref(project)} variant="secondary">
            Đến bước hiện tại của dự án
          </ButtonLink>
        }
      >
        Bạn có thể sửa từng cảnh sau khi phim đầu tiên hoàn thành và khi không có lượt sản xuất nào
        đang chạy.
      </EmptyState>
    );
  }

  return <RevisionEditor projectId={project.id} plan={plan} available={balance.available} />;
}
