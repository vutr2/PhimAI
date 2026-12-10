"use client";

import { useActionState } from "react";

import { saveConsentAction } from "@/app/(studio)/actions";
import type { ConsentSettings } from "@/lib/studio/types";

import studio from "../studio.module.css";
import { Banner } from "../ui";
import { FormError, INITIAL_FORM_STATE, SubmitButton } from "./forms";

export function ConsentForm({ consent }: { consent: ConsentSettings }) {
  const [state, action] = useActionState(saveConsentAction, INITIAL_FORM_STATE);
  return (
    <form action={action} className={studio.stack}>
      <div>
        <label className={studio.toggle}>
          <span>
            <strong className={studio.small}>Xử lý giọng nói</strong>
            <br />
            <span className={studio.caption}>
              Cho phép tạo lời thoại bằng giọng AI có sẵn. PhimAI không nhân bản giọng của người thật
              nếu chưa có văn bản đồng ý của chính người đó.
            </span>
          </span>
          <input
            type="checkbox"
            role="switch"
            name="voiceProcessing"
            className={studio.switch}
            defaultChecked={consent.voiceProcessing}
          />
        </label>
        <label className={studio.toggle}>
          <span>
            <strong className={studio.small}>Ảnh tham chiếu nhân vật</strong>
            <br />
            <span className={studio.caption}>
              Cho phép dùng ảnh bạn tải lên làm tham chiếu ngoại hình. Chỉ tải ảnh bạn có quyền sử
              dụng; không dùng ảnh người khác khi chưa được đồng ý.
            </span>
          </span>
          <input
            type="checkbox"
            role="switch"
            name="imageReferences"
            className={studio.switch}
            defaultChecked={consent.imageReferences}
          />
        </label>
      </div>
      <FormError state={state} />
      {state.saved && (
        <Banner tone="success" live="polite">
          Đã lưu lựa chọn của bạn.
        </Banner>
      )}
      <div>
        <SubmitButton pendingLabel="Đang lưu…" variant="secondary">
          Lưu lựa chọn
        </SubmitButton>
      </div>
    </form>
  );
}
