// Studio composites. Server-component safe; they receive view models and render markup only.
import Link from "next/link";
import type { ReactNode } from "react";

import {
  formatCredits,
  formatDateTime,
  formatNumber,
  formatRelative,
  formatSeconds,
  formatSignedCredits,
} from "@/lib/studio/format";
import {
  jobStateMeta,
  ledgerKindMeta,
  projectStatusMeta,
  stepStateMeta,
  trackLabel,
} from "@/lib/studio/labels";
import { projectHref, projectPath, type ProjectStage } from "@/lib/studio/routes";
import type {
  Character,
  CreditBalance,
  FilmVersion,
  JobState,
  LedgerEntry,
  Plan,
  ProjectStatus,
  ProjectSummary,
  QuoteLine,
  RevisionImpact,
  RunStep,
  ShotJob,
  TrackKind,
  VerifierIssue,
} from "@/lib/studio/types";

import { Icon, type IconId } from "./icons";
import { Poster } from "./poster";
import styles from "./studio.module.css";
import { AgentChip, Chip, cx, Mono, StatusBadge } from "./ui";

export { styles as studioStyles };

// ----------------------------------------------------------------- Projects

export function ProjectCard({ project, now }: { project: ProjectSummary; now: Date }) {
  const meta = projectStatusMeta[project.status];
  return (
    <article className={styles.projectCard}>
      <div className={styles.projectThumb}>
        <Poster
          seed={project.id}
          aspectRatio={project.aspectRatio}
          className={project.aspectRatio === "9:16" ? styles.thumbPortrait : styles.thumbLandscape}
        />
        <span className={styles.thumbMeta}>
          {project.aspectRatio} · {project.targetSeconds}s
        </span>
      </div>
      <div className={styles.projectBody}>
        <h3 className={styles.projectTitle}>
          <Link href={projectHref(project)} className={styles.projectLink}>
            {project.title}
          </Link>
        </h3>
        <div className={styles.row}>
          <StatusBadge meta={meta} />
          {project.publishedVersion !== null && (
            <Chip tone="neutral" icon="film">
              Bản v{project.publishedVersion}
            </Chip>
          )}
        </div>
        <p className={styles.projectMeta}>
          {project.sceneCount > 0 && <span>{project.sceneCount} cảnh</span>}
          <span>Cập nhật {formatRelative(project.updatedAt, now)}</span>
        </p>
      </div>
    </article>
  );
}

const STAGES: { stage: ProjectStage; label: string; icon: IconId }[] = [
  { stage: "ke-hoach", label: "Kế hoạch", icon: "pencil" },
  { stage: "bao-gia", label: "Báo giá", icon: "coins" },
  { stage: "san-xuat", label: "Sản xuất", icon: "film" },
  { stage: "ket-qua", label: "Kết quả", icon: "play" },
];

function stageReached(status: ProjectStatus, published: boolean): Record<ProjectStage, "done" | "open" | "locked"> {
  const order: Record<ProjectStatus, number> = {
    draft: 0,
    preproduction: 0,
    cancelled: 0,
    awaiting_approval: 1,
    producing: 2,
    needs_review: 2,
    failed: 2,
    completed: 3,
  };
  const reached = order[status];
  const state = (i: number): "done" | "open" | "locked" =>
    i < reached ? "done" : i === reached ? "open" : "locked";
  return {
    "ke-hoach": state(0),
    "tien-ky": state(0),
    "bao-gia": state(1),
    "san-xuat": state(2),
    "ket-qua": published ? "done" : state(3),
    "chinh-sua": published ? "open" : "locked",
  };
}

export function ProjectStepper({
  projectId,
  status,
  published,
  current,
}: {
  projectId: string;
  status: ProjectStatus;
  published: boolean;
  current: ProjectStage;
}) {
  const reached = stageReached(status, published);
  const currentStage = current === "tien-ky" ? "ke-hoach" : current === "chinh-sua" ? "ket-qua" : current;
  return (
    <nav aria-label="Các bước của dự án">
      <ol className={styles.stepper}>
        {STAGES.map((item, i) => {
          const state = reached[item.stage];
          const isCurrent = currentStage === item.stage;
          const locked = state === "locked";
          return (
            <li key={item.stage}>
              <Link
                href={projectPath(projectId, item.stage)}
                className={styles.stepperItem}
                aria-current={isCurrent ? "page" : undefined}
                aria-disabled={locked ? true : undefined}
                tabIndex={locked ? -1 : undefined}
                data-state={state}
              >
                <span className={styles.stepperNumber}>{String(i + 1).padStart(2, "0")}</span>
                <Icon name={state === "done" ? "check" : item.icon} size={16} />
                {item.label}
                {locked && <span className="visually-hidden">(chưa mở)</span>}
              </Link>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}

// ------------------------------------------------------------ Step timeline

export function StepTimeline({ steps }: { steps: RunStep[] }) {
  return (
    <ol className={styles.timeline}>
      {steps.map((step) => {
        const meta = stepStateMeta[step.state];
        return (
          <li key={step.id} className={styles.timelineItem} data-state={step.state}>
            <span className={styles.timelineDot}>
              <Icon
                name={meta.icon}
                size={16}
                className={step.state === "running" ? "phimai-spin" : undefined}
              />
            </span>
            <div className={styles.timelineBody}>
              <p className={styles.timelineLabel}>
                {step.label}
                {step.agent && <AgentChip role={step.agent} />}
              </p>
              <p className={styles.timelineDetail}>
                <span className="visually-hidden">{meta.label}. </span>
                {step.detail}
              </p>
            </div>
          </li>
        );
      })}
    </ol>
  );
}

// -------------------------------------------------------------------- Quote

export function QuoteLines({
  lines,
  retryReserve,
  total,
  totalLabel = "Tạm giữ",
}: {
  lines: QuoteLine[];
  retryReserve: number;
  total: number;
  totalLabel?: string;
}) {
  return (
    <>
      <dl className={styles.quoteLines}>
        {lines.map((line) => (
          <div key={line.key} className={styles.quoteLine}>
            <dt>
              {line.label}
              {line.detail && <span className={styles.quoteLineMuted}> · {line.detail}</span>}
            </dt>
            <dd>{formatNumber(line.credits)}</dd>
          </div>
        ))}
        <div className={cx(styles.quoteLine, styles.quoteLineMuted)}>
          <dt>Dự phòng cho lần thử lại</dt>
          <dd>{formatNumber(retryReserve)}</dd>
        </div>
      </dl>
      <p className={styles.quoteTotal}>
        <span>{totalLabel}</span>
        <span className={styles.quoteTotalValue}>{formatCredits(total)}</span>
      </p>
    </>
  );
}

export function BalanceFlow({ available, hold }: { available: number; hold: number }) {
  const after = available - hold;
  return (
    <div className={styles.balanceFlow}>
      <div className={styles.balanceCell}>
        <span className={styles.balanceLabel}>Số dư</span>
        <span className={styles.balanceValue}>{formatNumber(available)}</span>
      </div>
      <Icon name="arrowRight" size={16} className={styles.balanceArrow} />
      <div className={styles.balanceCell}>
        <span className={styles.balanceLabel}>Tạm giữ</span>
        <span className={styles.balanceValue}>−{formatNumber(hold)}</span>
      </div>
      <Icon name="arrowRight" size={16} className={styles.balanceArrow} />
      <div className={styles.balanceCell}>
        <span className={styles.balanceLabel}>Khả dụng</span>
        <span className={cx(styles.balanceValue, after < 0 && styles.balanceNegative)}>
          {after < 0 ? `−${formatNumber(-after)}` : formatNumber(after)}
        </span>
      </div>
    </div>
  );
}

// ------------------------------------------------------------- Credit meter

export function CreditMeter({ held, used }: { held: number; used: number }) {
  const remaining = Math.max(0, held - used);
  const usedPct = held > 0 ? (used / held) * 100 : 0;
  return (
    <div className={styles.meter}>
      <div
        className={styles.meterBar}
        role="img"
        aria-label={`Đã dùng ${formatNumber(used)} trên ${formatNumber(held)} credit tạm giữ`}
      >
        <div className={styles.meterUsed} style={{ width: `${usedPct}%` }} />
        <div className={styles.meterHeld} style={{ width: `${100 - usedPct}%` }} />
      </div>
      <dl className={styles.meterLegend}>
        <div className={styles.legendItem}>
          <dt className={styles.caption}>Tạm giữ</dt>
          <dd>
            <Mono>{formatNumber(held)}</Mono>
          </dd>
        </div>
        <div className={styles.legendItem}>
          <dt className={styles.caption}>
            <span className={styles.legendSwatch} style={{ background: "var(--accent-primary)" }} />
            Đã dùng
          </dt>
          <dd>
            <Mono>{formatNumber(used)}</Mono>
          </dd>
        </div>
        <div className={styles.legendItem}>
          <dt className={styles.caption}>
            <span className={styles.legendSwatch} style={{ background: "var(--tint-warning-line)" }} />
            Còn trong khoản giữ
          </dt>
          <dd>
            <Mono>{formatNumber(remaining)}</Mono>
          </dd>
        </div>
      </dl>
    </div>
  );
}

// -------------------------------------------------------------------- Shots

const trackIcon: Record<TrackKind, IconId> = {
  image: "image",
  video: "video",
  dialogue: "mic",
  sound: "music",
};

const fillFor: Record<JobState, { width: string; color: string }> = {
  queued: { width: "0%", color: "transparent" },
  running: { width: "55%", color: "var(--accent-ai-running)" },
  waiting_provider: { width: "40%", color: "var(--status-info)" },
  succeeded: { width: "100%", color: "var(--status-success)" },
  failed: { width: "100%", color: "var(--status-error)" },
  needs_review: { width: "100%", color: "var(--status-warning)" },
  reused: { width: "100%", color: "var(--tint-info-line)" },
  cancelled: { width: "100%", color: "var(--border-strong)" },
};

export function ShotCard({ shot }: { shot: ShotJob }) {
  return (
    <li className={styles.shot} data-state={shot.state}>
      <div className={styles.shotHead}>
        <p className={styles.shotTitle}>
          <span className={styles.shotIndex}>CẢNH {String(shot.sceneIndex).padStart(2, "0")}</span>
          {shot.title}
        </p>
        <StatusBadge meta={jobStateMeta[shot.state]} />
      </div>
      <ul className={styles.tracks} aria-label={`Các phần của cảnh ${shot.sceneIndex}`}>
        {(Object.keys(trackLabel) as TrackKind[]).map((track) => {
          const state = shot.tracks[track];
          const fill = fillFor[state];
          return (
            <li key={track} className={styles.track}>
              <Icon name={trackIcon[track]} size={16} className={styles.trackIcon} />
              <span>{trackLabel[track]}</span>
              <span className={styles.trackLane} title={jobStateMeta[state].label}>
                <span
                  className={styles.trackFill}
                  style={{ width: fill.width, background: fill.color, display: "block" }}
                />
                <span className="visually-hidden">{jobStateMeta[state].label}</span>
              </span>
            </li>
          );
        })}
      </ul>
      <div className={styles.spread}>
        {shot.dependsOn !== null ? (
          <span className={styles.dependency}>
            ↳ cần khung hình của cảnh {shot.dependsOn}
          </span>
        ) : (
          <span className={styles.caption}>Chạy độc lập</span>
        )}
        {shot.attempt > 1 && <span className={styles.caption}>Lần thử {shot.attempt}</span>}
      </div>
    </li>
  );
}

const severityIcon: Record<VerifierIssue["severity"], { icon: IconId; color: string; label: string }> = {
  info: { icon: "info", color: "var(--status-info)", label: "Thông tin" },
  warning: { icon: "alert", color: "var(--status-warning)", label: "Cảnh báo" },
  error: { icon: "x", color: "var(--status-error)", label: "Lỗi" },
};

export function VerifierIssues({ issues }: { issues: VerifierIssue[] }) {
  if (issues.length === 0) {
    return <p className={styles.caption}>Chưa có ghi nhận nào. Kiểm định chạy sau mỗi cảnh.</p>;
  }
  return (
    <ul className={styles.issues}>
      {issues.map((issue) => {
        const sev = severityIcon[issue.severity];
        return (
          <li key={issue.id} className={styles.issue}>
            <Icon name={sev.icon} size={18} className={styles.issueIcon} style={{ color: sev.color }} />
            <div>
              <p>
                <strong>
                  {sev.label} · {issue.category}
                  {issue.sceneIndex !== null && ` · Cảnh ${issue.sceneIndex}`}
                </strong>
              </p>
              <p className={styles.muted}>{issue.message}</p>
              {issue.resolved && <p className={styles.caption}>Đã xử lý</p>}
            </div>
          </li>
        );
      })}
    </ul>
  );
}

// ---------------------------------------------------------------- Planning

export function Storyboard({ plan }: { plan: Plan }) {
  return (
    <ol className={styles.storyboard}>
      {plan.scenes.map((scene) => (
        <li key={scene.id} className={styles.frame}>
          <div className={styles.frameArt} data-aspect={plan.aspectRatio}>
            <span className={styles.frameNumber}>{String(scene.index).padStart(2, "0")}</span>
            <FrameSketch seed={scene.index} />
          </div>
          <p className={styles.frameTitle}>
            Cảnh {scene.index} · {formatSeconds(scene.seconds)}
          </p>
          <p className={styles.caption}>{scene.description}</p>
          <p className={styles.caption}>Góc máy: {scene.camera}</p>
          {scene.dependsOn !== null && (
            <span className={styles.dependency}>↳ cần khung hình của cảnh {scene.dependsOn}</span>
          )}
        </li>
      ))}
    </ol>
  );
}

/** Line-drawn storyboard thumbnail, like the design's sketch frames. */
function FrameSketch({ seed }: { seed: number }) {
  const x = 30 + ((seed * 37) % 40);
  return (
    <svg viewBox="0 0 160 90" width="100%" height="100%" aria-hidden="true" focusable="false">
      <line x1="0" y1="62" x2="160" y2="62" stroke="var(--border-strong)" strokeWidth="1" />
      <circle cx={x} cy={46} r={seed % 2 ? 7 : 11} fill="none" stroke="var(--border-strong)" strokeWidth="1.2" />
      <rect x={x + 30} y={30} width={22} height={32} fill="none" stroke="var(--border-strong)" strokeWidth="1.2" />
    </svg>
  );
}

export function SceneList({ plan }: { plan: Plan }) {
  return (
    <ol className={styles.sceneList}>
      {plan.scenes.map((scene) => (
        <li key={scene.id} className={styles.sceneItem}>
          <div className={styles.spread}>
            <h3 className={styles.frameTitle}>
              Cảnh {scene.index}: {scene.title}
            </h3>
            <Mono className={styles.caption}>{formatSeconds(scene.seconds)}</Mono>
          </div>
          <p className={styles.small}>{scene.description}</p>
          {scene.dialogue.length > 0 && (
            <div className={styles.dialogue}>
              {scene.dialogue.map((line, i) => (
                <p key={i}>
                  <span className={styles.speaker}>{line.speaker}:</span> “{line.text}”
                </p>
              ))}
            </div>
          )}
        </li>
      ))}
    </ol>
  );
}

export function CastList({ characters }: { characters: Character[] }) {
  return (
    <ul className={styles.cast}>
      {characters.map((character) => (
        <li key={character.id} className={styles.castCard}>
          <div className={styles.castPortrait}>
            <Icon name="user" size={28} />
          </div>
          <div className={styles.stackSm}>
            <div>
              <h3 className={styles.frameTitle}>{character.name}</h3>
              <p className={styles.caption}>{character.role}</p>
            </div>
            <dl className={styles.facts}>
              <dt>Ngoại hình</dt>
              <dd>{character.appearance}</dd>
              <dt>Giọng nói</dt>
              <dd>{character.voice}</dd>
            </dl>
          </div>
        </li>
      ))}
    </ul>
  );
}

// ---------------------------------------------------------------- Results

export function VersionList({
  versions,
  current,
  hrefFor,
}: {
  versions: FilmVersion[];
  current: number;
  hrefFor: (version: number) => string;
}) {
  return (
    <ul className={styles.versions}>
      {versions.map((version) => (
        <li key={version.version}>
          <Link
            href={hrefFor(version.version)}
            className={styles.version}
            aria-current={version.version === current ? "true" : undefined}
          >
            <span className={styles.versionNumber}>v{version.version}</span>
            <span>
              <span className={styles.small}>{version.changeSummary}</span>
              <br />
              <span className={styles.caption}>{formatDateTime(version.createdAt)}</span>
            </span>
            <Mono className={styles.caption}>{formatSeconds(version.durationSeconds)}</Mono>
          </Link>
        </li>
      ))}
    </ul>
  );
}

export function ImpactList({
  plan,
  impact,
}: {
  plan: Plan;
  impact: Pick<RevisionImpact, "regenerate" | "reused">;
}) {
  const byScene = new Map(impact.regenerate.map((r) => [r.sceneIndex, r.tracks]));
  return (
    <ul className={styles.impact} aria-label="Ảnh hưởng của thay đổi theo từng cảnh">
      {plan.scenes.map((scene) => {
        const tracks = byScene.get(scene.index);
        return (
          <li
            key={scene.id}
            className={styles.impactRow}
            data-impact={tracks ? "regenerate" : "reused"}
          >
            <Mono className={styles.caption}>CẢNH {String(scene.index).padStart(2, "0")}</Mono>
            <span>{scene.title}</span>
            {tracks ? (
              <Chip tone="primary" icon="refresh">
                Tạo lại: {tracks.map((t) => trackLabel[t].toLowerCase()).join(", ")}
              </Chip>
            ) : (
              <Chip tone="info" icon="check">
                Dùng lại
              </Chip>
            )}
          </li>
        );
      })}
    </ul>
  );
}

// ------------------------------------------------------------------ Ledger

export function LedgerTable({ entries }: { entries: LedgerEntry[] }) {
  return (
    <div className={styles.tableWrap}>
      <table className={styles.table}>
        <caption className="visually-hidden">Lịch sử giao dịch credit</caption>
        <thead>
          <tr>
            <th scope="col">Thời gian</th>
            <th scope="col">Loại</th>
            <th scope="col">Nội dung</th>
            <th scope="col" className={styles.num}>
              Thay đổi
            </th>
            <th scope="col" className={styles.num}>
              Số dư sau
            </th>
          </tr>
        </thead>
        <tbody>
          {entries.map((entry) => (
            <tr key={entry.id}>
              <td className={styles.caption}>{formatDateTime(entry.at)}</td>
              <td>
                <StatusBadge meta={ledgerKindMeta[entry.kind]} />
              </td>
              <td>
                {entry.note}
                {entry.projectTitle && <p className={styles.caption}>{entry.projectTitle}</p>}
              </td>
              <td className={cx(styles.num, entry.amount > 0 ? styles.positive : styles.negative)}>
                {entry.kind === "charge" ? (
                  <>
                    {formatNumber(-entry.amount)}
                    <p className={styles.caption}>từ khoản giữ</p>
                  </>
                ) : (
                  formatSignedCredits(entry.amount)
                )}
              </td>
              <td className={styles.num}>{formatNumber(entry.balanceAfter)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function BalanceSummary({ balance }: { balance: CreditBalance }) {
  return (
    <div className={styles.balanceHero}>
      <span className={styles.caption}>Số dư khả dụng</span>
      <span className={styles.balanceHeroValue}>{formatNumber(balance.available)}</span>
      <span className={styles.muted}>
        credit · đang tạm giữ <Mono>{formatNumber(balance.held)}</Mono> cho các dự án đang chạy
      </span>
    </div>
  );
}

export function Section({ children }: { children: ReactNode }) {
  return <div className={styles.stack}>{children}</div>;
}
