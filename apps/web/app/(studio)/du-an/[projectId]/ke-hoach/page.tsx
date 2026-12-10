import type { Metadata } from "next";

import {
  CancelProjectButton,
  RewriteButton,
  StartDraftButton,
} from "@/components/client/project-actions";
import { Tabs } from "@/components/client/tabs";
import { CastList, SceneList, Storyboard, studioStyles as s } from "@/components/studio";
import { Banner, ButtonLink, Chip, EmptyState, Panel } from "@/components/ui";
import { formatSeconds } from "@/lib/studio/format";
import { loadProject } from "@/lib/studio/page-data";
import { projectPath } from "@/lib/studio/routes";

export const metadata: Metadata = { title: "Kế hoạch phim" };

export default async function PlanPage({ params }: { params: Promise<{ projectId: string }> }) {
  const { source, project } = await loadProject(params);
  const [plan, fee] = await Promise.all([
    source.getPlan(project.id),
    source.preproductionEstimate(),
  ]);

  if (project.status === "draft") {
    return (
      <EmptyState
        icon="upload"
        title="Chưa bắt đầu lên kịch bản"
        action={<StartDraftButton projectId={project.id} fee={fee} />}
      >
        <p>{project.idea}</p>
        <p>
          Khi bắt đầu, Đạo diễn sẽ đọc nội dung của bạn và viết kịch bản, hồ sơ nhân vật và
          storyboard. Bạn duyệt báo giá sản xuất sau bước này.
        </p>
      </EmptyState>
    );
  }

  if (!plan) {
    return (
      <EmptyState
        icon="clapper"
        title="Đạo diễn đang viết kế hoạch"
        action={
          <ButtonLink href={projectPath(project.id, "tien-ky")} icon="eye">
            Theo dõi tiền kỳ
          </ButtonLink>
        }
      >
        Kịch bản và storyboard sẽ xuất hiện ở đây khi tiền kỳ hoàn tất.
      </EmptyState>
    );
  }

  const total = plan.scenes.reduce((sum, scene) => sum + scene.seconds, 0);
  const awaiting = project.status === "awaiting_approval";

  return (
    <div className={s.stack}>
      {project.status === "cancelled" && (
        <Banner tone="neutral" icon="ban" title="Dự án đã hủy">
          Kế hoạch được lưu để bạn tham khảo. Không có credit nào bị trừ thêm.
        </Banner>
      )}
      <Panel
        title="Kế hoạch phim"
        description={plan.logline}
        actions={
          <div className={s.row}>
            <Chip tone="neutral" icon="layers">
              Kế hoạch v{plan.version}
            </Chip>
            {plan.approved ? (
              <Chip tone="success" icon="check">
                Đã duyệt
              </Chip>
            ) : (
              <Chip tone="warning" icon="pencil">
                Bản nháp do AI tạo, chưa duyệt
              </Chip>
            )}
          </div>
        }
      >
        <div className={s.row}>
          <Chip icon="film">{plan.scenes.length} cảnh</Chip>
          <Chip icon="clock">
            Tổng {formatSeconds(total)} / mục tiêu {formatSeconds(plan.targetSeconds)}
          </Chip>
          <Chip icon="user">{plan.characters.length} nhân vật</Chip>
        </div>
      </Panel>

      <Tabs
        label="Nội dung kế hoạch"
        items={[
          { id: "storyboard", label: "Storyboard", content: <Storyboard plan={plan} /> },
          { id: "kich-ban", label: "Kịch bản", content: <SceneList plan={plan} /> },
          { id: "nhan-vat", label: "Hồ sơ nhân vật", content: <CastList characters={plan.characters} /> },
        ]}
      />

      {awaiting && (
        <Panel title="Bước tiếp theo" description="Bạn chưa bị trừ credit sản xuất cho tới khi duyệt báo giá.">
          <div className={s.row}>
            <ButtonLink href={projectPath(project.id, "bao-gia")} icon="coins">
              Xem báo giá
            </ButtonLink>
            <RewriteButton projectId={project.id} fee={fee} />
            <CancelProjectButton projectId={project.id} producing={false} />
          </div>
        </Panel>
      )}
    </div>
  );
}
