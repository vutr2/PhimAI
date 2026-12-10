"use client";

import { useActionState, useId, useState, type ChangeEvent, type DragEvent } from "react";

import { createProjectAction } from "@/app/(studio)/actions";
import { formatCredits, formatNumber } from "@/lib/studio/format";
import {
  IDEA_MAX,
  IDEA_MIN,
  TITLE_MAX,
  UPLOAD_EXTENSIONS,
  UPLOAD_MAX_BYTES,
} from "@/lib/studio/limits";

import { Icon } from "../icons";
import studio from "../studio.module.css";
import { Banner, Panel, uiStyles as ui } from "../ui";
import { FormError, INITIAL_FORM_STATE, SubmitButton } from "./forms";

const IDEA_EXAMPLES = [
  "Cô bé bán bánh mì ở phố cổ Hà Nội phát hiện chú mèo của mình biết nói và biết kể chuyện cho khách.",
  "Một bác tài xe buýt sắp nghỉ hưu và cô nữ sinh trên chuyến xe cuối cùng của ngày mưa.",
  "Cậu bé miền biển cùng ông nội làm con diều đầu tiên để thả trong mùa gió chướng.",
];

type UploadState =
  | { kind: "empty" }
  | { kind: "ready"; name: string; size: number }
  | { kind: "invalid"; message: string };

function checkFile(file: File): UploadState {
  const lower = file.name.toLowerCase();
  if (!UPLOAD_EXTENSIONS.some((ext) => lower.endsWith(ext))) {
    return { kind: "invalid", message: "Tệp không hợp lệ. Chỉ nhận .txt, .md, .docx hoặc .pdf." };
  }
  if (file.size > UPLOAD_MAX_BYTES) {
    return {
      kind: "invalid",
      message: `Tệp quá lớn (${formatNumber(Math.ceil(file.size / 1024))} KB). Giới hạn ${UPLOAD_MAX_BYTES / 1024 / 1024} MB.`,
    };
  }
  if (file.size === 0) return { kind: "invalid", message: "Tệp rỗng." };
  return { kind: "ready", name: file.name, size: file.size };
}

export function CreateProjectForm({
  preproductionFee,
  available,
}: {
  preproductionFee: number;
  available: number;
}) {
  const [state, action] = useActionState(createProjectAction, INITIAL_FORM_STATE);
  const [source, setSource] = useState<"idea" | "upload">("idea");
  const [idea, setIdea] = useState("");
  const [seconds, setSeconds] = useState(45);
  const [upload, setUpload] = useState<UploadState>({ kind: "empty" });
  const [dragging, setDragging] = useState(false);
  const ids = { idea: useId(), title: useId(), file: useId(), seconds: useId() };
  const enough = available >= preproductionFee;

  const pick = (files: FileList | null) => {
    const file = files?.[0];
    setUpload(file ? checkFile(file) : { kind: "empty" });
  };
  const onDrop = (event: DragEvent<HTMLLabelElement>) => {
    event.preventDefault();
    setDragging(false);
    pick(event.dataTransfer.files);
  };

  const ideaError = state.fieldErrors?.idea;
  const uploadError =
    upload.kind === "invalid" ? upload.message : state.fieldErrors?.upload;

  return (
    <form action={action} className={studio.twoCol} noValidate>
      <div className={studio.stack}>
        <Panel title="1. Bắt đầu từ đâu?" description="Chọn một trong hai cách.">
          <div className={studio.stack}>
            <div className={studio.segmented} role="radiogroup" aria-label="Nguồn nội dung">
              <label className={studio.option}>
                <input
                  type="radio"
                  name="source"
                  value="idea"
                  checked={source === "idea"}
                  onChange={() => setSource("idea")}
                />
                <span className={studio.optionTitle}>
                  <Icon name="sparkles" size={18} /> Nhập ý tưởng
                </span>
                <span className={studio.caption}>Vài câu mô tả câu chuyện bạn muốn kể.</span>
              </label>
              <label className={studio.option}>
                <input
                  type="radio"
                  name="source"
                  value="upload"
                  checked={source === "upload"}
                  onChange={() => setSource("upload")}
                />
                <span className={studio.optionTitle}>
                  <Icon name="upload" size={18} /> Tải lên kịch bản / truyện
                </span>
                <span className={studio.caption}>.txt, .md, .docx hoặc .pdf</span>
              </label>
            </div>

            {source === "idea" ? (
              <div className={ui.field}>
                <label htmlFor={ids.idea} className={ui.label}>
                  Ý tưởng phim
                </label>
                <textarea
                  id={ids.idea}
                  name="idea"
                  className={ui.textarea}
                  value={idea}
                  onChange={(e: ChangeEvent<HTMLTextAreaElement>) => setIdea(e.target.value)}
                  maxLength={IDEA_MAX}
                  placeholder="Ví dụ: Cô bé bán bánh mì ở phố cổ Hà Nội và chú mèo biết nói…"
                  aria-invalid={ideaError ? true : undefined}
                  aria-describedby={`${ids.idea}-hint${ideaError ? ` ${ids.idea}-err` : ""}`}
                />
                <div className={studio.spread}>
                  <span id={`${ids.idea}-hint`} className={ui.hint}>
                    Tối thiểu {IDEA_MIN} ký tự. Nội dung của bạn chỉ dùng cho dự án này.
                  </span>
                  <span className={ui.counter} aria-live="polite">
                    {idea.length}/{IDEA_MAX}
                  </span>
                </div>
                {ideaError && (
                  <p id={`${ids.idea}-err`} className={ui.error}>
                    {ideaError}
                  </p>
                )}
                <div className={studio.stackSm}>
                  <span className={ui.hint}>Gợi ý:</span>
                  <div className={studio.row}>
                    {IDEA_EXAMPLES.map((example) => (
                      <button
                        key={example}
                        type="button"
                        className={studio.suggestion}
                        onClick={() => setIdea(example)}
                        aria-label={`Dùng gợi ý: ${example}`}
                      >
                        {example.slice(0, 48)}…
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            ) : (
              <div className={ui.field}>
                <label
                  className={studio.dropzone}
                  data-dragging={dragging}
                  onDragOver={(e) => {
                    e.preventDefault();
                    setDragging(true);
                  }}
                  onDragLeave={() => setDragging(false)}
                  onDrop={onDrop}
                >
                  <Icon name="upload" size={28} />
                  <strong>Kéo thả tệp vào đây hoặc bấm để chọn</strong>
                  <span className={studio.caption}>
                    .txt, .md, .docx, .pdf · tối đa {UPLOAD_MAX_BYTES / 1024 / 1024} MB
                  </span>
                  <input
                    id={ids.file}
                    type="file"
                    accept={UPLOAD_EXTENSIONS.join(",")}
                    className="visually-hidden"
                    onChange={(e) => pick(e.target.files)}
                    aria-invalid={uploadError ? true : undefined}
                    aria-describedby={uploadError ? `${ids.file}-err` : undefined}
                  />
                </label>
                {/* Only the name is submitted here; bytes go to a private upload URL (P02). */}
                <input
                  type="hidden"
                  name="uploadName"
                  value={upload.kind === "ready" ? upload.name : ""}
                />
                {upload.kind === "ready" && (
                  <div className={studio.fileRow}>
                    <Icon name="film" size={18} />
                    <span style={{ flex: 1 }}>{upload.name}</span>
                    <span className={studio.caption}>
                      {formatNumber(Math.ceil(upload.size / 1024))} KB
                    </span>
                  </div>
                )}
                {uploadError && (
                  <p id={`${ids.file}-err`} className={ui.error} role="alert">
                    {uploadError}
                  </p>
                )}
                <p className={ui.hint}>
                  Tệp được lưu riêng tư và quét an toàn trên máy chủ trước khi Đạo diễn đọc. Nếu
                  quét không đạt, dự án sẽ dừng và bạn không bị trừ credit.
                </p>
              </div>
            )}

            <div className={ui.field}>
              <label htmlFor={ids.title} className={ui.label}>
                Tên dự án <span className={ui.hint}>(không bắt buộc)</span>
              </label>
              <input
                id={ids.title}
                name="title"
                className={ui.input}
                maxLength={TITLE_MAX}
                placeholder="Để trống, PhimAI sẽ đặt tên theo ý tưởng"
              />
            </div>
          </div>
        </Panel>

        <Panel title="2. Định dạng phim">
          <div className={studio.stack}>
            <fieldset className={ui.field} style={{ border: 0, padding: 0, margin: 0 }}>
              <legend className={ui.label} style={{ marginBottom: 8 }}>
                Tỉ lệ khung hình
              </legend>
              <div className={studio.segmented}>
                <label className={studio.option}>
                  <input type="radio" name="aspectRatio" value="9:16" defaultChecked />
                  <span className={studio.optionTitle}>
                    <span className={studio.ratioPreview} style={{ width: 14, height: 24 }} />
                    9:16 dọc
                  </span>
                  <span className={studio.caption}>TikTok, Reels, Shorts</span>
                </label>
                <label className={studio.option}>
                  <input type="radio" name="aspectRatio" value="16:9" />
                  <span className={studio.optionTitle}>
                    <span className={studio.ratioPreview} style={{ width: 28, height: 16 }} />
                    16:9 ngang
                  </span>
                  <span className={studio.caption}>YouTube, trình chiếu</span>
                </label>
              </div>
            </fieldset>

            <div className={ui.field}>
              <div className={studio.spread}>
                <label htmlFor={ids.seconds} className={ui.label}>
                  Thời lượng mục tiêu
                </label>
                <output htmlFor={ids.seconds} className={ui.counter} style={{ fontSize: 14 }}>
                  {seconds} giây
                </output>
              </div>
              <input
                id={ids.seconds}
                type="range"
                name="targetSeconds"
                min={30}
                max={60}
                step={5}
                value={seconds}
                onChange={(e) => setSeconds(Number(e.target.value))}
                className={studio.range}
                aria-valuetext={`${seconds} giây`}
              />
              <span className={ui.hint}>Bản đầu tiên hỗ trợ 30–60 giây, 5–10 cảnh, tối đa 2 nhân vật.</span>
            </div>

            <fieldset className={ui.field} style={{ border: 0, padding: 0, margin: 0 }}>
              <legend className={ui.label} style={{ marginBottom: 8 }}>
                Phong cách
              </legend>
              <div className={studio.segmented}>
                <label className={studio.option}>
                  <input type="radio" name="style" value="story" defaultChecked />
                  <span className={studio.optionTitle}>
                    <Icon name="film" size={18} /> Kể chuyện
                  </span>
                </label>
                <label className={studio.option}>
                  <input type="radio" name="style" value="animation" />
                  <span className={studio.optionTitle}>
                    <Icon name="sparkles" size={18} /> Hoạt hình
                  </span>
                </label>
              </div>
            </fieldset>

            <div>
              <label className={studio.toggle}>
                <span>
                  <strong className={studio.small}>Phụ đề tiếng Việt</strong>
                  <br />
                  <span className={studio.caption}>Hiển thị lời thoại trên video.</span>
                </span>
                <input type="checkbox" role="switch" name="subtitles" className={studio.switch} defaultChecked />
              </label>
              <label className={studio.toggle}>
                <span>
                  <strong className={studio.small}>Lồng tiếng nhân vật</strong>
                  <br />
                  <span className={studio.caption}>Giọng AI có sẵn. Không nhân bản giọng người thật.</span>
                </span>
                <input type="checkbox" role="switch" name="voice" className={studio.switch} defaultChecked />
              </label>
            </div>
          </div>
        </Panel>
      </div>

      <aside className={studio.sticky}>
        <Panel title="Chi phí bước tiền kỳ" headingLevel={2}>
          <div className={studio.stack}>
            <p className={studio.small}>
              Đạo diễn sẽ viết kịch bản, hồ sơ nhân vật và storyboard. Bạn xem trước toàn bộ và
              nhận báo giá sản xuất <strong>trước khi</strong> chi thêm credit.
            </p>
            <dl className={studio.quoteLines}>
              <div className={studio.quoteLine}>
                <dt>Tiền kỳ (kịch bản, storyboard)</dt>
                <dd>{formatNumber(preproductionFee)}</dd>
              </div>
              <div className={`${studio.quoteLine} ${studio.quoteLineMuted}`}>
                <dt>Số dư khả dụng</dt>
                <dd>{formatNumber(available)}</dd>
              </div>
            </dl>
            <p className={studio.caption}>
              {formatCredits(preproductionFee)} được tạm giữ, chỉ trừ khi kế hoạch hoàn thành. Giá
              là giá mẫu trong chế độ mô phỏng.
            </p>
            {!enough && (
              <Banner tone="warning" title="Không đủ credit">
                Bạn cần thêm {formatCredits(preproductionFee - available)} để bắt đầu.
              </Banner>
            )}
            <FormError state={state} />
            <SubmitButton pendingLabel="Đang tạo dự án…" icon="clapper" block disabled={!enough}>
              Bắt đầu lên kịch bản
            </SubmitButton>
          </div>
        </Panel>
      </aside>
    </form>
  );
}
