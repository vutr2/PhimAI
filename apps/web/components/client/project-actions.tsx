"use client";

import { useActionState, useId, useState } from "react";

import {
  type FormState,
  cancelProjectAction,
  deleteProjectAction,
  requestRewriteAction,
  resolveReviewAction,
  startDraftAction,
} from "@/app/(studio)/actions";
import { formatCredits } from "@/lib/studio/format";
import { NOTE_MAX } from "@/lib/studio/limits";

import studio from "../studio.module.css";
import { Banner, Button, uiStyles as ui } from "../ui";
import { ConfirmDialog, FormError, INITIAL_FORM_STATE, SubmitButton } from "./forms";

export function StartDraftButton({ projectId, fee }: { projectId: string; fee: number }) {
  const [state, action] = useActionState(startDraftAction, INITIAL_FORM_STATE);
  return (
    <form action={action} className={studio.stackSm}>
      <input type="hidden" name="projectId" value={projectId} />
      <FormError state={state} />
      <SubmitButton pendingLabel="Đang bắt đầu…" icon="clapper">
        Bắt đầu lên kịch bản ({formatCredits(fee)})
      </SubmitButton>
    </form>
  );
}

export function RewriteButton({ projectId, fee }: { projectId: string; fee: number }) {
  const [open, setOpen] = useState(false);
  const [state, action] = useActionState(requestRewriteAction, INITIAL_FORM_STATE);
  const noteId = useId();
  return (
    <>
      <Button variant="secondary" icon="refresh" onClick={() => setOpen(true)}>
        Yêu cầu Đạo diễn viết lại
      </Button>
      <ConfirmDialog
        open={open}
        onClose={() => setOpen(false)}
        title="Yêu cầu Đạo diễn viết lại"
        actions={null}
      >
        <form action={action} className={studio.stack}>
          <input type="hidden" name="projectId" value={projectId} />
          <div className={ui.field}>
            <label htmlFor={noteId} className={ui.label}>
              Bạn muốn thay đổi điều gì?
            </label>
            <textarea
              id={noteId}
              name="note"
              className={ui.textarea}
              maxLength={NOTE_MAX}
              placeholder="Ví dụ: Thêm một cảnh mở đầu ở chợ, giọng kể vui hơn…"
            />
            <span className={ui.hint}>
              Ghi chú của bạn được lưu cùng dự án để Đạo diễn dùng cho các lần viết sau.
            </span>
          </div>
          <Banner tone="info">
            Viết lại là một lượt tiền kỳ mới ({formatCredits(fee)}). Báo giá hiện tại sẽ hết hiệu lực
            và kế hoạch được tăng phiên bản.
          </Banner>
          <FormError state={state} />
          <div className={studio.dialogActions}>
            <Button variant="ghost" onClick={() => setOpen(false)}>
              Để sau
            </Button>
            <SubmitButton pendingLabel="Đang gửi…">Gửi yêu cầu</SubmitButton>
          </div>
        </form>
      </ConfirmDialog>
    </>
  );
}

export function CancelProjectButton({
  projectId,
  producing,
  heldCredits,
}: {
  projectId: string;
  producing: boolean;
  heldCredits?: number;
}) {
  const [open, setOpen] = useState(false);
  const [state, action] = useActionState(
    async (previous: FormState, data: FormData): Promise<FormState> => {
      const result = await cancelProjectAction(previous, data);
      if (!result.error) setOpen(false);
      return result;
    },
    INITIAL_FORM_STATE,
  );
  return (
    <>
      <Button variant="danger" icon="ban" onClick={() => setOpen(true)}>
        {producing ? "Hủy sản xuất" : "Hủy dự án"}
      </Button>
      <ConfirmDialog
        open={open}
        onClose={() => setOpen(false)}
        title={producing ? "Hủy sản xuất?" : "Hủy dự án?"}
        actions={null}
      >
        <form action={action} className={studio.stack}>
          <input type="hidden" name="projectId" value={projectId} />
          {producing ? (
            <p className={studio.small}>
              Các cảnh chưa bắt đầu sẽ dừng ngay. Những tác vụ đang chạy dở với nhà cung cấp có thể
              vẫn hoàn tất và bị tính phí theo chính sách. Phần credit chưa dùng
              {heldCredits !== undefined && ` trong khoản giữ ${formatCredits(heldCredits)}`} sẽ được
              hoàn về số dư. Phim đã xuất bản trước đó (nếu có) được giữ nguyên.
            </p>
          ) : (
            <p className={studio.small}>
              Báo giá sẽ bị hủy và không có credit nào bị trừ thêm. Kịch bản vẫn được lưu để bạn
              xem lại.
            </p>
          )}
          <FormError state={state} />
          <div className={studio.dialogActions}>
            <Button variant="ghost" onClick={() => setOpen(false)}>
              Không hủy
            </Button>
            <SubmitButton variant="danger" pendingLabel="Đang hủy…">
              {producing ? "Xác nhận hủy sản xuất" : "Xác nhận hủy"}
            </SubmitButton>
          </div>
        </form>
      </ConfirmDialog>
    </>
  );
}

export function ResolveReviewButtons({ projectId }: { projectId: string }) {
  const [state, action] = useActionState(resolveReviewAction, INITIAL_FORM_STATE);
  return (
    <form action={action} className={studio.stackSm}>
      <input type="hidden" name="projectId" value={projectId} />
      <FormError state={state} />
      <div className={studio.row}>
        <SubmitButton name="decision" value="retry" pendingLabel="Đang gửi…" icon="refresh">
          Tạo lại cảnh bị đánh dấu
        </SubmitButton>
        <SubmitButton name="decision" value="accept" variant="secondary" pendingLabel="Đang gửi…">
          Chấp nhận và tiếp tục
        </SubmitButton>
      </div>
      <p className={studio.caption}>
        Tạo lại dùng khoản dự phòng đã tạm giữ; nếu vượt quá, hệ thống sẽ hỏi lại bạn trước.
      </p>
    </form>
  );
}

export function DeleteProjectForm({ projectId, title }: { projectId: string; title: string }) {
  const [open, setOpen] = useState(false);
  const [state, action] = useActionState(deleteProjectAction, INITIAL_FORM_STATE);
  const inputId = useId();
  const error = state.fieldErrors?.confirmTitle;
  return (
    <>
      <Button variant="danger" icon="trash" size="sm" onClick={() => setOpen(true)}>
        Xóa dự án
      </Button>
      <ConfirmDialog open={open} onClose={() => setOpen(false)} title="Xóa vĩnh viễn dự án?" actions={null}>
        <form action={action} className={studio.stack}>
          <input type="hidden" name="projectId" value={projectId} />
          <p className={studio.small}>
            Kịch bản, storyboard, ảnh, video, phim đã xuất bản và dữ liệu ngữ cảnh của dự án sẽ bị
            xóa; mọi tác vụ đang chạy sẽ dừng. Lịch sử giao dịch credit được giữ lại theo quy định
            về hồ sơ tài chính.
          </p>
          <div className={ui.field}>
            <label htmlFor={inputId} className={ui.label}>
              Nhập chính xác tên dự án để xác nhận: <strong>{title}</strong>
            </label>
            <input
              id={inputId}
              name="confirmTitle"
              className={ui.input}
              autoComplete="off"
              aria-invalid={error ? true : undefined}
            />
            {error && <p className={ui.error}>{error}</p>}
          </div>
          <FormError state={state} />
          <div className={studio.dialogActions}>
            <Button variant="ghost" onClick={() => setOpen(false)}>
              Giữ lại
            </Button>
            <SubmitButton variant="danger" pendingLabel="Đang xóa…" icon="trash">
              Xóa vĩnh viễn
            </SubmitButton>
          </div>
        </form>
      </ConfirmDialog>
    </>
  );
}
