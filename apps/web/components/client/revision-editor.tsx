"use client";

import { useActionState, useId, useMemo, useState } from "react";

import { approveRevisionAction } from "@/app/(studio)/actions";
import { formatCredits } from "@/lib/studio/format";
import { analyzeRevision } from "@/lib/studio/pricing";
import type { DialogueLine, Plan, RevisionChange } from "@/lib/studio/types";

import { Icon } from "../icons";
import { BalanceFlow, ImpactList, QuoteLines } from "../studio";
import studio from "../studio.module.css";
import { Banner, Button, ButtonLink, Panel, uiStyles as ui } from "../ui";
import { FormError, INITIAL_FORM_STATE, SubmitButton } from "./forms";

type Kind = RevisionChange["kind"];

const KINDS: { kind: Kind; label: string; hint: string }[] = [
  { kind: "dialogue", label: "Sửa lời thoại", hint: "Chỉ tạo lại giọng nói và phụ đề của cảnh." },
  { kind: "appearance", label: "Đổi ngoại hình nhân vật", hint: "Tạo lại các cảnh có nhân vật đó." },
  { kind: "reorder", label: "Đổi thứ tự cảnh", hint: "Chỉ dựng lại phim, không tạo lại cảnh." },
  { kind: "regenerate", label: "Tạo lại cảnh", hint: "Tạo biến thể mới cho cảnh và cảnh phụ thuộc." },
];

export function RevisionEditor({
  projectId,
  plan,
  available,
}: {
  projectId: string;
  plan: Plan;
  available: number;
}) {
  const [kind, setKind] = useState<Kind>("dialogue");
  const [sceneIndex, setSceneIndex] = useState(plan.scenes.find((s) => s.dialogue.length)?.index ?? 1);
  const scene = plan.scenes.find((s) => s.index === sceneIndex) ?? plan.scenes[0];
  const [lines, setLines] = useState<Record<number, DialogueLine[]>>({});
  const [characterId, setCharacterId] = useState(plan.characters[0]?.id ?? "");
  const [appearance, setAppearance] = useState<Record<string, string>>({});
  const [order, setOrder] = useState(plan.scenes.map((s) => s.index));
  const [state, action] = useActionState(approveRevisionAction, INITIAL_FORM_STATE);
  const ids = { appearance: useId(), character: useId() };

  const currentLines = useMemo(
    () =>
      lines[sceneIndex] ??
      (scene?.dialogue.length
        ? scene.dialogue
        : [{ speaker: plan.characters[0]?.name ?? "Nhân vật", text: "" }]),
    [lines, sceneIndex, scene, plan.characters],
  );
  const currentAppearance =
    appearance[characterId] ?? plan.characters.find((c) => c.id === characterId)?.appearance ?? "";

  const change: RevisionChange = useMemo(() => {
    switch (kind) {
      case "dialogue":
        return { kind, sceneIndex, lines: currentLines };
      case "appearance":
        return { kind, characterId, appearance: currentAppearance };
      case "reorder":
        return { kind, order };
      case "regenerate":
        return { kind, sceneIndex };
    }
  }, [kind, sceneIndex, currentLines, characterId, currentAppearance, order]);

  const original = plan.scenes.find((s) => s.index === sceneIndex);
  const unchanged =
    kind !== "regenerate" &&
    ((kind === "dialogue" &&
      JSON.stringify(currentLines) === JSON.stringify(original?.dialogue ?? [])) ||
    (kind === "appearance" &&
      currentAppearance === plan.characters.find((c) => c.id === characterId)?.appearance) ||
      (kind === "reorder" && order.every((value, i) => value === plan.scenes[i]?.index)));
  const invalid =
    (kind === "dialogue" && currentLines.some((l) => !l.text.trim())) ||
    (kind === "appearance" && !currentAppearance.trim());

  const impact = useMemo(() => analyzeRevision(plan, change), [plan, change]);
  const shortfall = impact.total - available;

  const move = (from: number, delta: number) => {
    setOrder((prev) => {
      const next = [...prev];
      const to = from + delta;
      if (to < 0 || to >= next.length) return prev;
      const a = next[from];
      const b = next[to];
      if (a === undefined || b === undefined) return prev;
      next[from] = b;
      next[to] = a;
      return next;
    });
  };

  const sceneTitle = (index: number) => plan.scenes.find((s) => s.index === index)?.title ?? "";

  return (
    <div className={studio.twoCol}>
      <div className={studio.stack}>
        <Panel title="1. Bạn muốn thay đổi gì?">
          <div className={studio.segmented} style={{ gridAutoFlow: "row", gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))" }}>
            {KINDS.map((item) => (
              <label key={item.kind} className={studio.option}>
                <input
                  type="radio"
                  name="kind-choice"
                  checked={kind === item.kind}
                  onChange={() => setKind(item.kind)}
                />
                <span className={studio.optionTitle}>{item.label}</span>
                <span className={studio.caption}>{item.hint}</span>
              </label>
            ))}
          </div>
        </Panel>

        <Panel title="2. Chỉnh sửa">
          {(kind === "dialogue" || kind === "regenerate") && (
            <div className={studio.stack}>
              <p className={ui.label}>Chọn cảnh</p>
              <ul className={studio.impact}>
                {plan.scenes.map((s) => (
                  <li key={s.id}>
                    <button
                      type="button"
                      className={studio.sceneButton}
                      aria-pressed={s.index === sceneIndex}
                      onClick={() => setSceneIndex(s.index)}
                    >
                      <span className={studio.caption} style={{ fontFamily: "var(--font-mono)" }}>
                        CẢNH {String(s.index).padStart(2, "0")}
                      </span>
                      <span>{s.title}</span>
                      <span className={studio.caption}>
                        {s.dialogue.length ? `${s.dialogue.length} lời thoại` : "Không thoại"}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
              {kind === "dialogue" && (
                <fieldset className={studio.stackSm} style={{ border: 0, padding: 0, margin: 0 }}>
                  <legend className={ui.label}>Lời thoại cảnh {sceneIndex}</legend>
                  {currentLines.map((line, i) => (
                    <div key={`${sceneIndex}-${i}`} className={ui.field}>
                      <label className={ui.hint} htmlFor={`line-${sceneIndex}-${i}`}>
                        {line.speaker}
                      </label>
                      <textarea
                        id={`line-${sceneIndex}-${i}`}
                        className={ui.textarea}
                        style={{ minHeight: 80 }}
                        maxLength={240}
                        value={line.text}
                        onChange={(e) => {
                          const next = currentLines.map((l, j) =>
                            j === i ? { ...l, text: e.target.value } : l,
                          );
                          setLines((prev) => ({ ...prev, [sceneIndex]: next }));
                        }}
                      />
                    </div>
                  ))}
                </fieldset>
              )}
              {kind === "regenerate" && (
                <Banner tone="info">
                  Tạo biến thể mới cho cảnh {sceneIndex} ({sceneTitle(sceneIndex)}), bỏ qua tài sản
                  đã có. Các cảnh cần khung hình của cảnh này cũng được tạo lại để giữ liên tục.
                </Banner>
              )}
            </div>
          )}

          {kind === "appearance" && (
            <div className={studio.stack}>
              <div className={ui.field}>
                <label htmlFor={ids.character} className={ui.label}>
                  Nhân vật
                </label>
                <select
                  id={ids.character}
                  className={ui.input}
                  value={characterId}
                  onChange={(e) => setCharacterId(e.target.value)}
                >
                  {plan.characters.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </select>
              </div>
              <div className={ui.field}>
                <label htmlFor={ids.appearance} className={ui.label}>
                  Ngoại hình mới
                </label>
                <textarea
                  id={ids.appearance}
                  className={ui.textarea}
                  style={{ minHeight: 100 }}
                  maxLength={400}
                  value={currentAppearance}
                  onChange={(e) =>
                    setAppearance((prev) => ({ ...prev, [characterId]: e.target.value }))
                  }
                />
              </div>
            </div>
          )}

          {kind === "reorder" && (
            <ol className={studio.impact}>
              {order.map((index, position) => (
                <li key={index} className={studio.impactRow}>
                  <span className={studio.caption} style={{ fontFamily: "var(--font-mono)" }}>
                    {String(position + 1).padStart(2, "0")}
                  </span>
                  <span>
                    {sceneTitle(index)}
                    {index !== position + 1 && (
                      <span className={studio.caption}> (trước đây cảnh {index})</span>
                    )}
                  </span>
                  <span className={studio.row}>
                    <Button
                      variant="ghost"
                      size="sm"
                      aria-label={`Đưa "${sceneTitle(index)}" lên`}
                      disabled={position === 0}
                      onClick={() => move(position, -1)}
                    >
                      ↑
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      aria-label={`Đưa "${sceneTitle(index)}" xuống`}
                      disabled={position === order.length - 1}
                      onClick={() => move(position, 1)}
                    >
                      ↓
                    </Button>
                  </span>
                </li>
              ))}
            </ol>
          )}
        </Panel>

        <Panel
          title="3. Phân tích ảnh hưởng"
          description="Những phần không bị ảnh hưởng được dùng lại miễn phí."
        >
          <ImpactList plan={plan} impact={impact} />
        </Panel>
      </div>

      <aside className={`${studio.stack} ${studio.sticky}`}>
        <Panel title="Báo giá phần thay đổi" headingLevel={2}>
          <form action={action} className={studio.quote}>
            <input type="hidden" name="projectId" value={projectId} />
            <input type="hidden" name="kind" value={kind} />
            <input type="hidden" name="expectedTotal" value={impact.total} />
            {(kind === "dialogue" || kind === "regenerate") && (
              <input type="hidden" name="sceneIndex" value={sceneIndex} />
            )}
            {kind === "dialogue" &&
              currentLines.map((line, i) => (
                <span key={i}>
                  <input type="hidden" name="speaker" value={line.speaker} />
                  <input type="hidden" name="line" value={line.text} />
                </span>
              ))}
            {kind === "appearance" && (
              <>
                <input type="hidden" name="characterId" value={characterId} />
                <input type="hidden" name="appearance" value={currentAppearance} />
              </>
            )}
            {kind === "reorder" && <input type="hidden" name="order" value={order.join(",")} />}

            <QuoteLines lines={impact.lines} retryReserve={impact.retryReserve} total={impact.total} />
            <BalanceFlow available={available} hold={impact.total} />
            <p className={studio.caption}>
              <Icon name="lock" size={14} /> Phiên bản hiện tại được giữ nguyên nếu bản sửa thất bại.
              Máy chủ tính lại báo giá khi bạn duyệt.
            </p>
            <FormError state={state} />
            {unchanged ? (
              <Banner tone="neutral">Chưa có thay đổi nào để báo giá.</Banner>
            ) : shortfall > 0 ? (
              <>
                <Banner tone="warning" title="Không đủ credit">
                  Cần thêm {formatCredits(shortfall)}.
                </Banner>
                <ButtonLink href={`/credit?can=${shortfall}`} icon="coins" block>
                  Nạp thêm credit
                </ButtonLink>
              </>
            ) : (
              <SubmitButton pendingLabel="Đang tạm giữ credit…" icon="check" block disabled={invalid}>
                Duyệt {formatCredits(impact.total)} và tạo phiên bản mới
              </SubmitButton>
            )}
          </form>
        </Panel>
      </aside>
    </div>
  );
}
