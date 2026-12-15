import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { IpnSimulator, OrderPoller, TransferredButton } from "@/components/client/payments";
import { QuoteExpiry } from "@/components/client/quote-approval";
import { Icon } from "@/components/icons";
import { studioStyles as s } from "@/components/studio";
import { Banner, ButtonLink, Mono, PageHeader, Panel, StatusBadge } from "@/components/ui";
import { requestTime } from "@/lib/studio/clock";
import { formatCredits, formatDateTime, formatVnd } from "@/lib/studio/format";
import { orderStatusMeta } from "@/lib/studio/labels";
import { isValidId } from "@/lib/studio/routes";
import { getAuthorizedDataSource } from "@/lib/studio/authorized";

export const metadata: Metadata = { title: "Đơn nạp credit" };

const STEPS = ["Tạo đơn", "Chuyển khoản", "Ngân hàng xác nhận", "Cộng credit"];

export default async function OrderPage({
  params,
  searchParams,
}: {
  params: Promise<{ orderId: string }>;
  searchParams: Promise<{ [key: string]: string | string[] | undefined }>;
}) {
  const serverNowMs = await requestTime();
  const { orderId } = await params;
  const source = await getAuthorizedDataSource();
  if (!source || !isValidId(orderId)) notFound();
  const order = await source.getOrder(orderId);
  if (!order) notFound();
  const fromGateway = (await searchParams)["tu-cong"] === "1";
  const waiting = order.status === "pending" || order.status === "confirming";
  const reached =
    order.status === "paid" ? 4 : order.status === "confirming" ? 2 : order.status === "pending" ? 1 : 0;

  return (
    <>
      <OrderPoller active={waiting} />
      <PageHeader
        overline={`Đơn ${order.code}`}
        title={`Nạp ${formatCredits(order.credits)}`}
        description={`Tạo lúc ${formatDateTime(order.createdAt)}`}
        actions={<StatusBadge meta={orderStatusMeta[order.status]} />}
      />
      <div className={s.stack}>
        {fromGateway && waiting && (
          <Banner tone="ai" live="polite" title="Đang chờ ngân hàng xác nhận">
            Việc quay lại từ cổng thanh toán chưa phải là xác nhận. Credit sẽ được cộng ngay khi hệ
            thống nhận thông báo đã xác thực từ ngân hàng. Trang tự cập nhật.
          </Banner>
        )}
        {order.status === "paid" && (
          <Banner
            tone="success"
            live="polite"
            title={`Đã cộng ${formatCredits(order.credits)}`}
            actions={
              <ButtonLink href="/studio" size="sm">
                Về Studio
              </ButtonLink>
            }
          >
            Thanh toán đã được xác nhận. Cảm ơn bạn!
          </Banner>
        )}
        {order.status === "failed" && (
          <Banner tone="error" title="Thanh toán không thành công" actions={<ButtonLink href="/credit" size="sm" variant="secondary">Tạo đơn mới</ButtonLink>}>
            Không có khoản tiền nào được ghi nhận cho đơn này. Nếu tài khoản của bạn đã bị trừ tiền,
            hệ thống sẽ đối soát với ngân hàng và cập nhật trạng thái.
          </Banner>
        )}
        {order.status === "expired" && (
          <Banner tone="neutral" icon="ban" title="Đơn đã hết hạn" actions={<ButtonLink href="/credit" size="sm" variant="secondary">Tạo đơn mới</ButtonLink>}>
            Vui lòng không chuyển khoản cho đơn này.
          </Banner>
        )}

        <ol className={s.orderSteps} aria-label="Tiến trình đơn">
          {STEPS.map((step, i) => (
            <li key={step} className={s.stepperItem} data-state={i < reached ? "done" : undefined} aria-current={i === reached && waiting ? "step" : undefined}>
              <Icon name={i < reached ? "check" : "clock"} size={16} />
              {step}
            </li>
          ))}
        </ol>

        {waiting && (
          <div className={s.twoCol}>
            <Panel title="Thông tin chuyển khoản">
              <div className={s.orderGrid}>
                <div className={s.qr} role="img" aria-label="Mã QR mô phỏng, không dùng để chuyển khoản">
                  <div className={s.stackSm} style={{ justifyItems: "center" }}>
                    <Icon name="qr" size={64} />
                    <strong>Mã QR mô phỏng</strong>
                    <span className={s.caption}>Không quét, không chuyển khoản thật.</span>
                  </div>
                </div>
                <dl className={s.facts}>
                  <dt>Số tiền</dt>
                  <dd>
                    <Mono>{formatVnd(order.amountVnd)}</Mono>
                  </dd>
                  <dt>Nội dung</dt>
                  <dd>
                    <Mono>{order.transferNote}</Mono>
                  </dd>
                  <dt>Mã đơn</dt>
                  <dd>
                    <Mono>{order.code}</Mono>
                  </dd>
                  <dt>Ngân hàng</dt>
                  <dd>(Mô phỏng — cổng thanh toán chưa được kích hoạt)</dd>
                  <dt>Hiệu lực</dt>
                  <dd>
                    <QuoteExpiry expiresAtMs={Date.parse(order.expiresAt)} serverNowMs={serverNowMs} />
                  </dd>
                </dl>
              </div>
            </Panel>
            <aside className={s.stack}>
              {order.status === "pending" ? (
                <TransferredButton orderId={order.id} />
              ) : (
                <Banner tone="ai" live="polite" title="Đang xác nhận">
                  Hệ thống đang chờ ngân hàng xác nhận giao dịch. Bạn có thể rời trang.
                </Banner>
              )}
              {source.simulateIpn && <IpnSimulator orderId={order.id} />}
            </aside>
          </div>
        )}
      </div>
    </>
  );
}
