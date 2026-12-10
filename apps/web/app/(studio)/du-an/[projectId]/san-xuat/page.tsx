import type { Metadata } from "next";

import { LiveProduction } from "@/components/client/live";
import { CancelProjectButton, ResolveReviewButtons } from "@/components/client/project-actions";
import { studioStyles as s } from "@/components/studio";
import { Banner, ButtonLink, EmptyState } from "@/components/ui";
import { formatCredits } from "@/lib/studio/format";
import { loadProject } from "@/lib/studio/page-data";
import { projectHref, projectPath } from "@/lib/studio/routes";

export const metadata: Metadata = { title: "Sản xuất" };

export default async function ProductionPage({ params }: { params: Promise<{ projectId: string }> }) {
  const { source, project } = await loadProject(params);
  const run = await source.getProduction(project.id);

  if (!run) {
    return (
      <EmptyState
        icon="film"
        title="Chưa bắt đầu sản xuất"
        action={
          <ButtonLink href={projectHref(project)} variant="secondary">
            Đến bước hiện tại của dự án
          </ButtonLink>
        }
      >
        Sản xuất bắt đầu sau khi bạn duyệt báo giá.
      </EmptyState>
    );
  }

  const active = run.state === "running" || run.state === "rendering";
  const released = Math.max(0, run.heldCredits - run.usedCredits);

  return (
    <div className={s.stack}>
      {run.state === "needs_review" && (
        <Banner tone="warning" title="Cần bạn xem lại" live="polite" actions={<ResolveReviewButtons projectId={project.id} />}>
          Kiểm định phát hiện vấn đề chưa tự sửa được sau số lần thử cho phép. Hệ thống đã tạm dừng
          để bạn quyết định, không có credit nào bị trừ thêm trong lúc chờ.
        </Banner>
      )}
      {run.state === "failed" && (
        <Banner
          tone="error"
          title="Sản xuất thất bại"
          actions={
            <ButtonLink href={projectPath(project.id, "ke-hoach")} variant="secondary" size="sm">
              Xem lại kế hoạch
            </ButtonLink>
          }
        >
          {project.failureNote ?? "Một số cảnh không thể hoàn thành."} Bạn chỉ trả{" "}
          {formatCredits(run.usedCredits)} cho các tác vụ đã chạy; {formatCredits(released)} đã được
          hoàn về số dư.
          {project.publishedVersion !== null && " Phiên bản phim trước đó vẫn được giữ nguyên."}
        </Banner>
      )}
      {run.state === "cancelled" && (
        <Banner tone="neutral" icon="ban" title="Đã hủy sản xuất">
          Đã hoàn {formatCredits(released)} về số dư.
          {project.publishedVersion !== null && " Phiên bản phim trước đó vẫn được giữ nguyên."}
        </Banner>
      )}
      {run.state === "succeeded" && (
        <Banner
          tone="success"
          title="Phim đã hoàn thành"
          live="polite"
          actions={
            <ButtonLink href={projectPath(project.id, "ket-qua")} icon="play" size="sm">
              Xem phim
            </ButtonLink>
          }
        >
          Đã trừ {formatCredits(run.usedCredits)}, hoàn {formatCredits(released)} về số dư.
        </Banner>
      )}
      {!run.live && active && (
        <Banner tone="info" title="Dữ liệu mẫu tĩnh">
          Dự án mẫu này minh họa các trạng thái sản xuất và không tự cập nhật. Tạo dự án mới để xem
          tiến trình chạy thật trong chế độ mô phỏng.
        </Banner>
      )}
      <LiveProduction key={run.state} projectId={project.id} initial={run} live={run.live} />
      {active && (
        <div className={s.row}>
          <CancelProjectButton projectId={project.id} producing heldCredits={run.heldCredits} />
        </div>
      )}
    </div>
  );
}
