"use client";

import { useActionState, useEffect, useState } from "react";

import { approveQuoteAction, refreshQuoteAction } from "@/app/(studio)/actions";
import { formatCountdown, formatCredits } from "@/lib/studio/format";

import { Icon } from "../icons";
import studio from "../studio.module.css";
import { Banner, Button, ButtonLink, Chip } from "../ui";
import { ConfirmDialog, FormError, INITIAL_FORM_STATE, SubmitButton } from "./forms";

/** Counts down to the quote expiry. Starts from the server's clock to avoid hydration drift. */
export function useCountdown(expiresAtMs: number, serverNowMs: number): number {
  const [remaining, setRemaining] = useState(expiresAtMs - serverNowMs);
  useEffect(() => {
    const offset = serverNowMs - Date.now();
    const id = setInterval(() => setRemaining(expiresAtMs - (Date.now() + offset)), 1000);
    return () => clearInterval(id);
  }, [expiresAtMs, serverNowMs]);
  return remaining;
}

export function QuoteExpiry({ expiresAtMs, serverNowMs }: { expiresAtMs: number; serverNowMs: number }) {
  const remaining = useCountdown(expiresAtMs, serverNowMs);
  return remaining > 0 ? (
    <Chip tone="warning" icon="clock">
      Còn hiệu lực <span className="visually-hidden">trong</span> {formatCountdown(remaining)}
    </Chip>
  ) : (
    <Chip tone="error" icon="clock">
      Đã hết hạn
    </Chip>
  );
}

export function QuoteApproval({
  projectId,
  quoteId,
  planVersion,
  total,
  available,
  expiresAtMs,
  serverNowMs,
}: {
  projectId: string;
  quoteId: string;
  planVersion: number;
  total: number;
  available: number;
  expiresAtMs: number;
  serverNowMs: number;
}) {
  const remaining = useCountdown(expiresAtMs, serverNowMs);
  const [confirming, setConfirming] = useState(false);
  const [state, approve] = useActionState(approveQuoteAction, INITIAL_FORM_STATE);
  const [refreshState, refresh] = useActionState(refreshQuoteAction, INITIAL_FORM_STATE);
  const expired = remaining <= 0;
  const shortfall = total - available;

  if (expired || state.code === "quote_expired") {
    return (
      <form action={refresh} className={studio.stackSm}>
        <input type="hidden" name="projectId" value={projectId} />
        <Banner tone="warning" title="Báo giá đã hết hạn" live="polite">
          Giá có thể đã thay đổi. Làm mới để nhận báo giá mới cho đúng kế hoạch v{planVersion}.
        </Banner>
        <FormError state={refreshState} />
        <SubmitButton pendingLabel="Đang làm mới…" icon="refresh" block>
          Làm mới báo giá
        </SubmitButton>
      </form>
    );
  }

  if (state.code === "plan_changed") {
    return (
      <Banner tone="warning" title="Kế hoạch đã thay đổi sau khi báo giá" live="assertive">
        Trang đã được cập nhật theo kế hoạch mới nhất. Hãy kiểm tra lại báo giá trước khi duyệt.
      </Banner>
    );
  }

  if (shortfall > 0) {
    return (
      <div className={studio.stackSm}>
        <Banner tone="warning" title="Không đủ credit" live="polite">
          Bạn cần thêm <strong>{formatCredits(shortfall)}</strong> để tạm giữ cho báo giá này.
        </Banner>
        <ButtonLink href={`/credit?can=${shortfall}&du-an=${encodeURIComponent(projectId)}`} icon="coins" block>
          Nạp thêm credit
        </ButtonLink>
      </div>
    );
  }

  return (
    <>
      <FormError state={state} />
      <Button block icon="check" onClick={() => setConfirming(true)}>
        Duyệt và bắt đầu sản xuất
      </Button>
      <ConfirmDialog
        open={confirming}
        onClose={() => setConfirming(false)}
        title="Xác nhận duyệt báo giá"
        actions={null}
      >
        <form action={approve} className={studio.stack}>
          <input type="hidden" name="projectId" value={projectId} />
          <input type="hidden" name="quoteId" value={quoteId} />
          <input type="hidden" name="planVersion" value={planVersion} />
          <p className={studio.small}>
            <Icon name="lock" size={16} /> Hệ thống sẽ tạm giữ <strong>{formatCredits(total)}</strong>{" "}
            cho báo giá <strong>{quoteId}</strong> của kế hoạch v{planVersion}. Credit chỉ bị trừ theo
            chi phí thực tế; phần dư được hoàn lại khi hoàn thành.
          </p>
          <FormError state={state} />
          <div className={studio.dialogActions}>
            <Button variant="ghost" onClick={() => setConfirming(false)}>
              Xem lại
            </Button>
            <SubmitButton pendingLabel="Đang tạm giữ credit…" icon="check">
              Duyệt {formatCredits(total)}
            </SubmitButton>
          </div>
        </form>
      </ConfirmDialog>
    </>
  );
}
