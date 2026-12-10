import type { Metadata } from "next";
import { notFound } from "next/navigation";

import shell from "@/components/shell.module.css";
import {
  BalanceFlow,
  CreditMeter,
  QuoteLines,
  ShotCard,
  StepTimeline,
  studioStyles as s,
} from "@/components/studio";
import {
  AgentChip,
  Banner,
  Button,
  EmptyState,
  Overline,
  PageHeader,
  Panel,
  ProgressBar,
  Skeleton,
  StatusBadge,
  uiStyles as ui,
} from "@/components/ui";
import {
  jobStateMeta,
  ledgerKindMeta,
  orderStatusMeta,
  projectStatusMeta,
} from "@/lib/studio/labels";
import type { AgentRole } from "@/lib/studio/types";

export const metadata: Metadata = { title: "Hệ thống thiết kế" };
export const dynamic = "force-dynamic";

const COLOR_GROUPS: { title: string; tokens: [string, string][] }[] = [
  {
    title: "Nền, bề mặt & chữ",
    tokens: [
      ["bg/canvas", "--bg-canvas"],
      ["bg/inset", "--bg-inset"],
      ["bg/surface-1", "--bg-surface-1"],
      ["bg/surface-2", "--bg-surface-2"],
      ["border/subtle", "--border-subtle"],
      ["border/strong", "--border-strong"],
      ["text/primary", "--text-primary"],
      ["text/muted", "--text-muted"],
    ],
  },
  {
    title: "Nhấn & trạng thái",
    tokens: [
      ["accent/primary", "--accent-primary"],
      ["accent/ai-running", "--accent-ai-running"],
      ["status/success", "--status-success"],
      ["status/warning", "--status-warning"],
      ["status/error", "--status-error"],
      ["status/info", "--status-info"],
    ],
  },
  {
    title: "Nhận diện agent",
    tokens: [
      ["agent/director", "--agent-director"],
      ["agent/producer", "--agent-producer"],
      ["agent/verifier", "--agent-verifier"],
    ],
  },
];

const TYPE_SCALE: [string, string, string][] = [
  ["Display · 48/56 · Fraunces SemiBold", "var(--font-display)", "var(--text-display)"],
  ["H1 · 32/40 · Inter SemiBold", "var(--font-ui)", "var(--text-h1)"],
  ["H2 · 24/32 · Inter SemiBold", "var(--font-ui)", "var(--text-h2)"],
  ["Body · 16/24 · Inter Regular", "var(--font-ui)", "var(--text-body)"],
  ["Caption · 13/20 · Inter Regular", "var(--font-ui)", "var(--text-caption)"],
];

export default function DesignSystemPage() {
  const env = process.env.PHIMAI_ENV;
  if (env !== "local" && env !== "test") notFound();

  return (
    <main id="noi-dung" className={shell.main}>
      <PageHeader
        overline="Hướng B · Màn chiếu giờ xanh"
        title="Hệ thống thiết kế PhimAI"
        description="Tokens và component dùng trong Studio. Giá trị lấy từ file Figma Make đã được chủ sản phẩm chọn."
      />
      <div className={s.stack}>
        {COLOR_GROUPS.map((group) => (
          <Panel key={group.title} title={group.title}>
            <ul className={s.swatches}>
              {group.tokens.map(([name, variable]) => (
                <li key={name} className={s.swatch}>
                  <span className={s.swatchColor} style={{ background: `var(${variable})` }} />
                  <strong>{name}</strong>
                  <code className={s.caption}>{variable}</code>
                </li>
              ))}
            </ul>
          </Panel>
        ))}

        <Panel title="Typography" description="Fraunces chỉ dùng cho tiêu đề từ 28px; số liệu dùng IBM Plex Mono.">
          <div className={s.twoCol}>
            <div className={s.stack}>
              {TYPE_SCALE.map(([label, family, size]) => (
                <div key={label} className={s.specimen}>
                  <span className={s.caption}>{label}</span>
                  <span style={{ fontFamily: family, fontSize: size, lineHeight: 1.25, fontWeight: size === "var(--text-body)" || size === "var(--text-caption)" ? 400 : 600 }}>
                    Cô bé bán bánh mì và chú mèo biết nói
                  </span>
                </div>
              ))}
              <div className={s.specimen}>
                <span className={s.caption}>Mono · 14/20 · IBM Plex Mono Medium</span>
                <span className={ui.mono}>MÃ BG-24A7 · 1.160 credit · 00:00:42:10 · 99.000 ₫</span>
              </div>
            </div>
            <div className={s.stackSm}>
              <Overline>Kiểm tra dấu chồng</Overline>
              <span className={s.diacritics}>Ặ Ỗ Ữ Ẫ Ỹ</span>
              <p>ặ ỗ ữ ẫ ỹ ẩ ở ợ — Những con phố cũ ở Hà Nội vẫn thức khi đèn đã lên.</p>
            </div>
          </div>
        </Panel>

        <Panel title="Nút">
          <div className={s.stack}>
            <div className={s.row}>
              <Button>Duyệt và bắt đầu sản xuất</Button>
              <Button variant="secondary">Yêu cầu Đạo diễn viết lại</Button>
              <Button variant="ghost">Để sau</Button>
              <Button variant="danger" icon="ban">
                Hủy sản xuất
              </Button>
              <Button disabled>Đang xử lý…</Button>
            </div>
            <div className={s.row}>
              <Button size="sm" icon="plus">
                Nhỏ
              </Button>
              <Button size="sm" variant="secondary">
                Nhỏ phụ
              </Button>
            </div>
          </div>
        </Panel>

        <Panel title="Trạng thái" description="Luôn có icon và chữ; màu không bao giờ là tín hiệu duy nhất.">
          <div className={s.stack}>
            {[
              ["Dự án", projectStatusMeta],
              ["Tác vụ cảnh", jobStateMeta],
              ["Đơn nạp", orderStatusMeta],
              ["Sổ cái", ledgerKindMeta],
            ].map(([label, metas]) => (
              <div key={label as string} className={s.stackSm}>
                <span className={s.caption}>{label as string}</span>
                <div className={s.row}>
                  {Object.entries(metas as Record<string, Parameters<typeof StatusBadge>[0]["meta"]>).map(
                    ([key, meta]) => (
                      <StatusBadge key={key} meta={meta} />
                    ),
                  )}
                </div>
              </div>
            ))}
            <div className={s.stackSm}>
              <span className={s.caption}>Agent</span>
              <div className={s.row}>
                {(["director", "producer", "verifier"] as AgentRole[]).map((role) => (
                  <AgentChip key={role} role={role} />
                ))}
              </div>
            </div>
          </div>
        </Panel>

        <Panel title="Thông báo">
          <div className={s.stack}>
            <Banner tone="warning" icon="wifiOff" title="Mất kết nối, đang kết nối lại…">
              Hệ thống vẫn chạy nền.
            </Banner>
            <Banner tone="error" title="Hệ thống đang quá tải">
              Vui lòng thử lại sau khoảng 2 phút. Yêu cầu của bạn chưa được tạo và chưa có credit nào
              bị giữ.
            </Banner>
            <Banner tone="warning" title="Phiên đăng nhập đã hết hạn">
              Vui lòng đăng nhập lại để tiếp tục.
            </Banner>
            <Banner tone="success" title="Đã khôi phục tiến trình">
              Kết nối đã ổn định.
            </Banner>
            <Banner tone="info" title="Bạn chưa bị trừ thêm credit">
              Phí tiền kỳ đang được tạm giữ.
            </Banner>
          </div>
        </Panel>

        <div className={s.twoCol}>
          <Panel title="Tiền trình & sản xuất">
            <div className={s.stack}>
              <ProgressBar value={0.42} label="Tiến độ tổng thể" valueText="3/8 cảnh" />
              <StepTimeline
                steps={[
                  { id: "a", label: "Kiểm tra nội dung", agent: null, state: "done", detail: "Xong · 3 giây" },
                  { id: "b", label: "Đạo diễn viết kịch bản", agent: "director", state: "running", detail: "Đang chạy · 0:42" },
                  { id: "c", label: "Kiểm định duyệt kế hoạch", agent: "verifier", state: "pending", detail: "Đang chờ" },
                  { id: "d", label: "Lập báo giá", agent: null, state: "failed", detail: "Lỗi, đang thử lại" },
                ]}
              />
              <ul className={s.shotGrid}>
                <ShotCard
                  shot={{
                    sceneIndex: 3,
                    title: "Mướp nhảy lên quầy",
                    state: "waiting_provider",
                    dependsOn: 2,
                    attempt: 2,
                    tracks: { image: "succeeded", video: "waiting_provider", dialogue: "succeeded", sound: "running" },
                  }}
                />
                <ShotCard
                  shot={{
                    sceneIndex: 4,
                    title: "Cận mặt: mèo cất tiếng",
                    state: "needs_review",
                    dependsOn: 3,
                    attempt: 3,
                    tracks: { image: "succeeded", video: "needs_review", dialogue: "reused", sound: "reused" },
                  }}
                />
              </ul>
            </div>
          </Panel>
          <Panel title="Báo giá cho kế hoạch v3" headingLevel={2}>
            <div className={s.quote}>
              <QuoteLines
                lines={[
                  { key: "image", label: "Hình ảnh", detail: "8 cảnh", credits: 320 },
                  { key: "video", label: "Video", detail: "8 cảnh", credits: 480 },
                  { key: "voice", label: "Lồng tiếng", detail: "2 giọng", credits: 120 },
                  { key: "sound", label: "Âm thanh & nhạc nền", detail: "", credits: 60 },
                  { key: "render", label: "Dựng phim & phụ đề", detail: "", credits: 80 },
                ]}
                retryReserve={100}
                total={1160}
              />
              <BalanceFlow available={2000} hold={1160} />
              <CreditMeter held={1160} used={470} />
            </div>
          </Panel>
        </div>

        <Panel title="Trống & đang tải">
          <div className={s.twoCol}>
            <EmptyState icon="clapper" title="Chưa có dự án nào">
              Từ một ý tưởng tiếng Việt, PhimAI giúp bạn có phim ngắn chỉ sau ba bước.
            </EmptyState>
            <div className={s.stackSm}>
              <Skeleton width="40%" />
              <Skeleton height={120} />
              <Skeleton width="70%" />
            </div>
          </div>
        </Panel>
      </div>
    </main>
  );
}
