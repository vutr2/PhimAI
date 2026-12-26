"use client";

import { useRouter } from "next/navigation";
import { useActionState, useEffect } from "react";

import {
  createOrderAction,
  markTransferredAction,
  simulateIpnAction,
} from "@/app/(studio)/actions";
import { formatNumber, formatVnd } from "@/lib/studio/format";
import type { CreditPackage } from "@/lib/studio/types";

import studio from "../studio.module.css";
import { Banner, Chip } from "../ui";
import { FormError, INITIAL_FORM_STATE, SubmitButton } from "./forms";

export function PackagePicker({
  packages,
  suggestedId,
}: {
  packages: CreditPackage[];
  suggestedId: string | null;
}) {
  const [state, action] = useActionState(createOrderAction, INITIAL_FORM_STATE);
  return (
    <div className={studio.stackSm}>
      <FormError state={state} />
      <ul className={studio.packages}>
        {packages.map((pkg) => {
          const highlight = suggestedId ? pkg.id === suggestedId : pkg.highlight;
          return (
            <li key={pkg.id} className={studio.package} data-highlight={highlight}>
              {highlight && (
                <Chip tone="primary" icon="sparkles">
                  {suggestedId ? "Đủ cho dự án của bạn" : "Phổ biến"}
                </Chip>
              )}
              <span className={studio.packageCredits}>{formatNumber(pkg.credits)}</span>
              <span className={studio.caption}>
                credit
                {pkg.bonusCredits > 0 && ` · tặng thêm ${formatNumber(pkg.bonusCredits)}`}
              </span>
              <span className={studio.packagePrice}>{formatVnd(pkg.priceVnd)}</span>
              <form action={action}>
                <input type="hidden" name="packageId" value={pkg.id} />
                <SubmitButton
                  variant={highlight ? "primary" : "secondary"}
                  block
                  pendingLabel="Đang tạo đơn…"
                >
                  Chọn gói
                </SubmitButton>
              </form>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/** Refreshes server data while an order waits for the bank. Status comes only from the server. */
export function OrderPoller({ active, intervalMs = 3000 }: { active: boolean; intervalMs?: number }) {
  const router = useRouter();
  useEffect(() => {
    if (!active) return;
    const id = setInterval(() => router.refresh(), intervalMs);
    return () => clearInterval(id);
  }, [active, intervalMs, router]);
  return null;
}

export function TransferredButton({ orderId }: { orderId: string }) {
  const [state, action] = useActionState(markTransferredAction, INITIAL_FORM_STATE);
  return (
    <form action={action} className={studio.stackSm}>
      <input type="hidden" name="orderId" value={orderId} />
      <FormError state={state} />
      <SubmitButton pendingLabel="Đang ghi nhận…" icon="check" block>
        Tôi đã chuyển khoản
      </SubmitButton>
      <p className={studio.caption}>
        Credit chỉ được cộng khi ngân hàng/cổng thanh toán xác nhận, không dựa vào nút này.
      </p>
    </form>
  );
}

export function IpnSimulator({ orderId }: { orderId: string }) {
  const [state, action] = useActionState(simulateIpnAction, INITIAL_FORM_STATE);
  return (
    <form action={action} className={studio.stackSm}>
      <input type="hidden" name="orderId" value={orderId} />
      <Banner tone="warning" title="Công cụ mô phỏng (chỉ có ở môi trường local)">
        Giả lập thông báo IPN đã xác thực từ cổng thanh toán. Gửi lại nhiều lần vẫn chỉ cộng credit
        một lần.
      </Banner>
      <FormError state={state} />
      <div className={studio.row}>
        <SubmitButton name="outcome" value="paid" size="sm" pendingLabel="Đang gửi…">
          IPN: thanh toán thành công
        </SubmitButton>
        <SubmitButton name="outcome" value="failed" size="sm" variant="danger" pendingLabel="Đang gửi…">
          IPN: thất bại
        </SubmitButton>
      </div>
    </form>
  );
}
