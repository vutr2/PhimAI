"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { formatNumber } from "@/lib/studio/format";
import type { Preproduction, ProductionRun } from "@/lib/studio/types";

import {
  CreditMeter,
  ShotCard,
  StepTimeline,
  studioStyles as s,
  VerifierIssues,
} from "../studio";
import { Banner, Panel, ProgressBar } from "../ui";

export type Connection = "connecting" | "open" | "reconnecting" | "recovered" | "closed";

/**
 * Subscribes to the project's SSE stream. EventSource reconnects on its own (server sends
 * `retry:`); the server re-authorizes each reconnect and replays the current snapshot, so a
 * reload or a dropped network never loses progress.
 */
export function useRunEvents<T>(
  projectId: string,
  kind: "tien-ky" | "san-xuat",
  initial: T,
  enabled: boolean,
): { data: T; connection: Connection } {
  const router = useRouter();
  const [data, setData] = useState(initial);
  const [connection, setConnection] = useState<Connection>(enabled ? "connecting" : "closed");

  useEffect(() => {
    if (!enabled) return;
    const url = `/api/du-an/${encodeURIComponent(projectId)}/su-kien?loai=${kind}`;
    const events = new EventSource(url);
    let dropped = false;
    events.onopen = () => {
      setConnection(dropped ? "recovered" : "open");
      dropped = false;
    };
    events.addEventListener("snapshot", (event) => {
      try {
        setData(JSON.parse((event as MessageEvent<string>).data) as T);
      } catch {
        // A malformed frame is ignored; the next snapshot replaces it.
      }
    });
    const finish = () => {
      events.close();
      setConnection("closed");
      router.refresh();
    };
    events.addEventListener("done", finish);
    events.addEventListener("gone", finish);
    events.onerror = () => {
      if (events.readyState === EventSource.CLOSED) {
        setConnection("closed");
      } else {
        dropped = true;
        setConnection("reconnecting");
      }
    };
    return () => events.close();
  }, [projectId, kind, enabled, router]);

  return { data, connection };
}

export function ConnectionBanner({ connection }: { connection: Connection }) {
  if (connection === "reconnecting") {
    return (
      <Banner tone="warning" icon="wifiOff" live="polite" title="Mất kết nối, đang kết nối lại…">
        Hệ thống vẫn chạy nền. Tiến độ sẽ được cập nhật ngay khi kết nối lại.
      </Banner>
    );
  }
  if (connection === "recovered") {
    return (
      <Banner tone="success" live="polite" title="Đã khôi phục tiến trình">
        Kết nối đã ổn định, tiến độ bên dưới là mới nhất.
      </Banner>
    );
  }
  return null;
}

export function LivePreproduction({
  projectId,
  initial,
}: {
  projectId: string;
  initial: Preproduction;
}) {
  const { data, connection } = useRunEvents(projectId, "tien-ky", initial, !initial.finished);
  const done = data.steps.filter((step) => step.state === "done").length;
  return (
    <div className={s.stack}>
      <ConnectionBanner connection={connection} />
      <Panel
        title="Tiền kỳ"
        description="Bạn có thể rời trang, hệ thống vẫn chạy nền. Tải lại trang không làm mất tiến độ."
      >
        <div className={s.stack}>
          <ProgressBar
            value={done / data.steps.length}
            label="Tiến độ tiền kỳ"
            valueText={`${done}/${data.steps.length} bước`}
          />
          <div aria-live="polite" aria-atomic="false">
            <StepTimeline steps={data.steps} />
          </div>
        </div>
      </Panel>
    </div>
  );
}

const ACTIVE = new Set(["running", "rendering"]);

export function LiveProduction({
  projectId,
  initial,
  live,
}: {
  projectId: string;
  initial: ProductionRun;
  /** False for static sample runs, which have no event stream to follow. */
  live: boolean;
}) {
  const { data, connection } = useRunEvents(
    projectId,
    "san-xuat",
    initial,
    live && ACTIVE.has(initial.state),
  );
  const working = data.shots.filter((shot) => shot.state !== "reused");
  const finished = working.filter((shot) => shot.state === "succeeded").length;
  const reused = data.shots.length - working.length;
  const progressText =
    data.state === "rendering"
      ? "Đang dựng phim"
      : `${finished}/${working.length} cảnh${reused ? ` · ${reused} dùng lại` : ""}`;
  return (
    <div className={s.twoCol}>
      <div className={s.stack}>
        <ConnectionBanner connection={connection} />
        <Panel
          title={data.kind === "revision" ? "Tạo lại các cảnh thay đổi" : "Tiến độ sản xuất"}
          description={
            data.etaMinutes !== null
              ? `Ước tính còn khoảng ${data.etaMinutes} phút (chỉ là ước tính).`
              : undefined
          }
        >
          <div className={s.stack}>
            <ProgressBar
              value={data.state === "rendering" ? 0.98 : working.length ? finished / working.length : 1}
              label="Tiến độ tổng thể"
              valueText={progressText}
            />
            <p className={s.caption}>
              Các cảnh độc lập chạy song song; cảnh cần khung hình tham chiếu sẽ chờ cảnh trước.
            </p>
          </div>
        </Panel>
        <section aria-labelledby="shots-title" className={s.stackSm}>
          <h2 id="shots-title" className="visually-hidden">
            Các cảnh
          </h2>
          <ul className={s.shotGrid} aria-live="polite" aria-relevant="text">
            {data.shots.map((shot) => (
              <ShotCard key={shot.sceneIndex} shot={shot} />
            ))}
          </ul>
        </section>
      </div>
      <aside className={`${s.stack} ${s.sticky}`}>
        <Panel title="Credit cho lần sản xuất này" headingLevel={2}>
          <div className={s.stack}>
            <CreditMeter held={data.heldCredits} used={data.usedCredits} />
            <p className={s.caption}>
              Báo giá {data.quoteId}. Chỉ trừ theo chi phí thực tế khi hoàn thành; phần còn lại (
              {formatNumber(Math.max(0, data.heldCredits - data.usedCredits))} credit) được hoàn về
              số dư.
            </p>
          </div>
        </Panel>
        <Panel title="Báo cáo Kiểm định" headingLevel={2} description="Điểm số AI chỉ mang tính tham khảo.">
          <VerifierIssues issues={data.issues} />
        </Panel>
      </aside>
    </div>
  );
}
