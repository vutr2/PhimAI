import type { Metadata } from "next";

import { ProjectCard, studioStyles as s } from "@/components/studio";
import { Banner, ButtonLink, EmptyState, PageHeader } from "@/components/ui";
import { requestTime } from "@/lib/studio/clock";
import { projectHref } from "@/lib/studio/routes";
import { getAuthorizedDataSource } from "@/lib/studio/authorized";

export const metadata: Metadata = { title: "Dự án của tôi" };

export default async function StudioHome() {
  const now = new Date(await requestTime());
  const source = await getAuthorizedDataSource();
  if (!source) return null;
  const projects = await source.listProjects();
  const needsAction = projects.filter(
    (p) => p.status === "awaiting_approval" || p.status === "needs_review",
  );

  return (
    <>
      <PageHeader
        overline="Studio"
        title="Dự án của tôi"
        description="Mỗi dự án là một phim ngắn 30–60 giây. Dự án luôn ở chế độ riêng tư."
        actions={
          <ButtonLink href="/studio/tao-moi" icon="plus">
            Tạo phim mới
          </ButtonLink>
        }
      />

      {projects.length === 0 ? (
        <EmptyState
          icon="clapper"
          title="Chưa có dự án nào"
          action={
            <ButtonLink href="/studio/tao-moi" icon="plus">
              Tạo phim đầu tiên
            </ButtonLink>
          }
        >
          <p>Từ một ý tưởng tiếng Việt, PhimAI giúp bạn có phim ngắn chỉ sau ba bước.</p>
          <ol className={s.steps3}>
            <li className={s.stepCard}>
              <span className={s.stepNumber}>BƯỚC 01</span>
              <strong>Nhập ý tưởng</strong>
              <span className={s.muted}>Hoặc tải lên kịch bản, truyện ngắn của bạn.</span>
            </li>
            <li className={s.stepCard}>
              <span className={s.stepNumber}>BƯỚC 02</span>
              <strong>Duyệt kịch bản & báo giá</strong>
              <span className={s.muted}>Xem trước storyboard, biết rõ số credit trước khi làm.</span>
            </li>
            <li className={s.stepCard}>
              <span className={s.stepNumber}>BƯỚC 03</span>
              <strong>Nhận phim MP4</strong>
              <span className={s.muted}>Sửa từng cảnh mà không phải làm lại từ đầu.</span>
            </li>
          </ol>
        </EmptyState>
      ) : (
        <div className={s.stack}>
          {needsAction.length > 0 && (
            <Banner
              tone="warning"
              title={`${needsAction.length} dự án đang chờ bạn`}
              actions={needsAction.map((p) => (
                <ButtonLink key={p.id} href={projectHref(p)} variant="secondary" size="sm">
                  {p.title}
                </ButtonLink>
              ))}
            >
              Duyệt báo giá hoặc xem lại các cảnh được Kiểm định đánh dấu để tiếp tục.
            </Banner>
          )}
          <section aria-labelledby="ds-du-an">
            <h2 id="ds-du-an" className="visually-hidden">
              Danh sách dự án
            </h2>
            <ul className={s.projectGrid}>
              {projects.map((project) => (
                <li key={project.id}>
                  <ProjectCard project={project} now={now} />
                </li>
              ))}
            </ul>
          </section>
        </div>
      )}
    </>
  );
}
