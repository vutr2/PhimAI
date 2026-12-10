import type { Metadata } from "next";

import { DeleteProjectForm } from "@/components/client/project-actions";
import { DownloadButton, StoryboardPlayer } from "@/components/client/video-player";
import { studioStyles as s, VersionList } from "@/components/studio";
import { ButtonLink, EmptyState, Mono, Panel } from "@/components/ui";
import { formatCredits, formatDateTime, formatSeconds } from "@/lib/studio/format";
import { loadProject } from "@/lib/studio/page-data";
import { projectHref, projectPath } from "@/lib/studio/routes";

export const metadata: Metadata = { title: "Kết quả" };

export default async function ResultPage({
  params,
  searchParams,
}: {
  params: Promise<{ projectId: string }>;
  searchParams: Promise<{ [key: string]: string | string[] | undefined }>;
}) {
  const { source, project } = await loadProject(params);
  const [versions, plan] = await Promise.all([
    source.listFilmVersions(project.id),
    source.getPlan(project.id),
  ]);
  const latest = versions[0];
  if (!latest || !plan) {
    return (
      <EmptyState
        icon="play"
        title="Chưa có phim nào được xuất bản"
        action={
          <ButtonLink href={projectHref(project)} variant="secondary">
            Đến bước hiện tại của dự án
          </ButtonLink>
        }
      >
        Phim chỉ xuất hiện ở đây sau khi dựng xong và qua kiểm tra cuối cùng. Bản dựng dở không thể
        tải về.
      </EmptyState>
    );
  }

  const requested = Number((await searchParams).ban);
  const shown = versions.find((v) => v.version === requested) ?? latest;
  const isLatest = shown.version === latest.version;

  return (
    <div className={s.twoCol}>
      <div className={s.stack}>
        <StoryboardPlayer
          seed={`${project.id}-v${shown.version}`}
          aspectRatio={shown.aspectRatio}
          scenes={plan.scenes}
          subtitlesDefault={project.subtitles}
        />
        <Panel
          title={`Phiên bản v${shown.version}${isLatest ? " (mới nhất)" : ""}`}
          description={shown.changeSummary}
          actions={
            project.status === "completed" && (
              <ButtonLink href={projectPath(project.id, "chinh-sua")} icon="pencil" variant="secondary">
                Chỉnh sửa cảnh
              </ButtonLink>
            )
          }
        >
          <dl className={s.facts}>
            <dt>Ngày tạo</dt>
            <dd>{formatDateTime(shown.createdAt)}</dd>
            <dt>Thời lượng</dt>
            <dd>{formatSeconds(shown.durationSeconds)}</dd>
            <dt>Khung hình</dt>
            <dd>{shown.aspectRatio}</dd>
            <dt>Chi phí</dt>
            <dd>
              Giữ <Mono>{formatCredits(shown.heldCredits)}</Mono> · trừ{" "}
              <Mono>{formatCredits(shown.chargedCredits)}</Mono> · hoàn{" "}
              <Mono>{formatCredits(shown.refundedCredits)}</Mono>
            </dd>
          </dl>
        </Panel>
      </div>
      <aside className={`${s.stack} ${s.sticky}`}>
        <Panel title="Tải phim" headingLevel={2}>
          <DownloadButton version={shown.version} available={false} />
        </Panel>
        <Panel
          title="Các phiên bản"
          headingLevel={2}
          description="Phiên bản cũ luôn được giữ lại; bản sửa thất bại không ghi đè phim đã có."
        >
          <VersionList
            versions={versions}
            current={shown.version}
            hrefFor={(v) => `${projectPath(project.id, "ket-qua")}?ban=${v}`}
          />
        </Panel>
        <Panel title="Vùng nguy hiểm" headingLevel={2}>
          <div className={s.stackSm}>
            <p className={s.caption}>Xóa dự án và mọi tài sản liên quan. Không thể hoàn tác.</p>
            <DeleteProjectForm projectId={project.id} title={project.title} />
          </div>
        </Panel>
      </aside>
    </div>
  );
}
