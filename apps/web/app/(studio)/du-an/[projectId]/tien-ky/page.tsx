import type { Metadata } from "next";

import { LivePreproduction } from "@/components/client/live";
import { studioStyles as s } from "@/components/studio";
import { Banner, ButtonLink, EmptyState } from "@/components/ui";
import { loadProject } from "@/lib/studio/page-data";
import { projectPath } from "@/lib/studio/routes";

export const metadata: Metadata = { title: "Tiền kỳ" };

export default async function PreproductionPage({
  params,
}: {
  params: Promise<{ projectId: string }>;
}) {
  const { source, project } = await loadProject(params);
  const pre = await source.getPreproduction(project.id);

  if (!pre) {
    return (
      <EmptyState
        icon="clapper"
        title="Chưa bắt đầu tiền kỳ"
        action={
          <ButtonLink href={projectPath(project.id, "ke-hoach")} variant="secondary">
            Về kế hoạch
          </ButtonLink>
        }
      >
        Dự án này chưa có lượt tiền kỳ nào đang chạy.
      </EmptyState>
    );
  }

  return (
    <div className={s.twoCol}>
      <LivePreproduction key={String(pre.finished)} projectId={project.id} initial={pre} />
      <aside className={`${s.stack} ${s.sticky}`}>
        {pre.finished ? (
          <Banner
            tone="success"
            title="Kế hoạch đã sẵn sàng"
            actions={
              <>
                <ButtonLink href={projectPath(project.id, "ke-hoach")} size="sm" icon="eye">
                  Xem kế hoạch
                </ButtonLink>
                <ButtonLink href={projectPath(project.id, "bao-gia")} size="sm" variant="secondary">
                  Xem báo giá
                </ButtonLink>
              </>
            }
          >
            Đạo diễn đã viết xong kịch bản, hồ sơ nhân vật và storyboard. Đây là bản nháp, bạn duyệt
            trước khi sản xuất.
          </Banner>
        ) : (
          <Banner tone="info" title="Bạn chưa bị trừ thêm credit">
            Phí tiền kỳ đang được tạm giữ. Báo giá sản xuất sẽ hiện ra để bạn duyệt trước khi bất kỳ
            hình ảnh hay video nào được tạo.
          </Banner>
        )}
        <Banner tone="neutral" title="Ý tưởng của bạn">
          {project.idea}
        </Banner>
      </aside>
    </div>
  );
}
