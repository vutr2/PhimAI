import type { Metadata } from "next";

import { QuoteApproval, QuoteExpiry } from "@/components/client/quote-approval";
import { RewriteButton } from "@/components/client/project-actions";
import { BalanceFlow, QuoteLines, Storyboard, studioStyles as s } from "@/components/studio";
import { Banner, ButtonLink, EmptyState, Mono, Panel } from "@/components/ui";
import { requestTime } from "@/lib/studio/clock";
import { formatDateTime } from "@/lib/studio/format";
import { loadProject } from "@/lib/studio/page-data";
import { projectHref, projectPath } from "@/lib/studio/routes";

export const metadata: Metadata = { title: "Báo giá" };

export default async function QuotePage({ params }: { params: Promise<{ projectId: string }> }) {
  const serverNowMs = await requestTime();
  const { source, project } = await loadProject(params);
  const [quote, plan, balance, fee] = await Promise.all([
    source.getQuote(project.id),
    source.getPlan(project.id),
    source.getCreditBalance(),
    source.preproductionEstimate(),
  ]);

  if (project.status !== "awaiting_approval" || !quote || !plan) {
    return (
      <EmptyState
        icon="coins"
        title="Không có báo giá chờ duyệt"
        action={
          <ButtonLink href={projectHref(project)} variant="secondary">
            Đến bước hiện tại của dự án
          </ButtonLink>
        }
      >
        {project.status === "preproduction"
          ? "Báo giá sẽ có khi Đạo diễn hoàn tất kế hoạch."
          : "Báo giá của dự án này đã được duyệt, đã hủy hoặc chưa được lập."}
      </EmptyState>
    );
  }

  const expiresAtMs = Date.parse(quote.expiresAt);

  return (
    <div className={s.twoCol}>
      <div className={s.stack}>
        <Banner tone="info" title="Bạn duyệt đúng phiên bản bạn đang xem">
          Báo giá gắn với kế hoạch v{quote.planVersion}. Nếu kế hoạch thay đổi, báo giá cũ tự động
          không còn hiệu lực và bạn sẽ nhận báo giá mới.
        </Banner>
        <Panel
          title={`Storyboard kế hoạch v${plan.version}`}
          description="Đây là những gì sẽ được sản xuất."
          actions={
            <ButtonLink href={projectPath(project.id, "ke-hoach")} variant="secondary" size="sm">
              Xem toàn bộ kế hoạch
            </ButtonLink>
          }
        >
          <Storyboard plan={plan} />
        </Panel>
      </div>
      <aside className={`${s.stack} ${s.sticky}`}>
        <Panel title={`Báo giá cho kế hoạch v${quote.planVersion}`} headingLevel={2}>
          <div className={s.quote}>
            <div className={s.quoteMeta}>
              <span>
                <Mono>{quote.id}</Mono> · Bảng giá {quote.pricingVersion}
              </span>
              <QuoteExpiry expiresAtMs={expiresAtMs} serverNowMs={serverNowMs} />
            </div>
            <QuoteLines lines={quote.lines} retryReserve={quote.retryReserve} total={quote.total} />
            <BalanceFlow available={balance.available} hold={quote.total} />
            <p className={s.caption}>
              Credit được tạm giữ trước, chỉ trừ theo chi phí thực tế khi hoàn thành. Phần dư (gồm
              khoản dự phòng nếu không dùng) được hoàn lại vào số dư. Lập lúc{" "}
              {formatDateTime(quote.issuedAt)}. Giá mẫu trong chế độ mô phỏng.
            </p>
            <a className={s.caption} href="#chinh-sach" style={{ color: "var(--accent-primary)" }}>
              Chính sách hoàn credit
            </a>
            <QuoteApproval
              projectId={project.id}
              quoteId={quote.id}
              planVersion={quote.planVersion}
              total={quote.total}
              available={balance.available}
              expiresAtMs={expiresAtMs}
              serverNowMs={serverNowMs}
            />
            <RewriteButton projectId={project.id} fee={fee} />
          </div>
        </Panel>
        <Panel title="Chính sách hoàn credit" headingLevel={2} id="chinh-sach">
          <ul className={`${s.stackSm} ${s.small}`}>
            <li>• Phần tạm giữ không dùng đến được hoàn lại ngay khi phim hoàn thành.</li>
            <li>• Nếu sản xuất thất bại, bạn chỉ trả cho các tác vụ đã thực sự chạy.</li>
            <li>• Khi bạn hủy, tác vụ đang chạy dở với nhà cung cấp có thể vẫn được tính phí.</li>
            <li>• Lịch sử trừ và hoàn credit luôn xem được ở trang Credit.</li>
          </ul>
          <p className={s.caption} style={{ marginTop: 12 }}>
            Nội dung chính sách chính thức sẽ được chủ sản phẩm phê duyệt trước khi phát hành.
          </p>
        </Panel>
      </aside>
    </div>
  );
}
