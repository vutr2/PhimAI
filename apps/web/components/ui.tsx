// Presentational primitives. Server-component safe (no hooks); interactive pieces live in
// components/client/*.
import Link from "next/link";
import type { ComponentProps, ReactNode } from "react";

import type { AgentRole } from "@/lib/studio/types";
import { agentMeta, type StatusMeta, type Tone } from "@/lib/studio/labels";

import { Icon, type IconId } from "./icons";
import styles from "./ui.module.css";

export function cx(...names: (string | false | null | undefined)[]): string {
  return names.filter(Boolean).join(" ");
}

type Variant = "primary" | "secondary" | "ghost" | "danger";

function buttonClass(variant: Variant, size: "md" | "sm", block: boolean, extra?: string) {
  return cx(
    styles.button,
    styles[variant],
    size === "sm" && styles.small,
    block && styles.block,
    extra,
  );
}

export function Button({
  variant = "primary",
  size = "md",
  block = false,
  icon,
  className,
  children,
  ...rest
}: {
  variant?: Variant;
  size?: "md" | "sm";
  block?: boolean;
  icon?: IconId;
} & ComponentProps<"button">) {
  return (
    <button type="button" className={buttonClass(variant, size, block, className)} {...rest}>
      {icon && <Icon name={icon} size={18} />}
      {children}
    </button>
  );
}

export function ButtonLink({
  variant = "primary",
  size = "md",
  block = false,
  icon,
  className,
  children,
  ...rest
}: {
  variant?: Variant;
  size?: "md" | "sm";
  block?: boolean;
  icon?: IconId;
} & ComponentProps<typeof Link>) {
  return (
    <Link className={buttonClass(variant, size, block, className)} {...rest}>
      {icon && <Icon name={icon} size={18} />}
      {children}
    </Link>
  );
}

export function toneClass(tone: Tone): string {
  return styles[`tone-${tone}`] ?? "";
}

/** Status chip: icon + text + tone, never colour alone. */
export function StatusBadge({ meta, className }: { meta: StatusMeta; className?: string }) {
  return (
    <span className={cx(styles.chip, toneClass(meta.tone), className)}>
      <Icon
        name={meta.icon}
        size={14}
        className={meta.icon === "loader" ? styles.spin : undefined}
      />
      {meta.label}
    </span>
  );
}

const agentIcon: Record<AgentRole, IconId> = {
  director: "clapper",
  producer: "film",
  verifier: "shield",
};

export function AgentChip({ role }: { role: AgentRole }) {
  return (
    <span className={cx(styles.chip, styles[`agent-${role}`])}>
      <Icon name={agentIcon[role]} size={14} />
      {agentMeta[role].label}
    </span>
  );
}

export function AgentIcon({ role, size = 20 }: { role: AgentRole; size?: number }) {
  return <Icon name={agentIcon[role]} size={size} />;
}

export function agentClass(role: AgentRole): string {
  return styles[`agent-${role}`] ?? "";
}

export function Chip({
  tone = "neutral",
  icon,
  children,
}: {
  tone?: Tone;
  icon?: IconId;
  children: ReactNode;
}) {
  return (
    <span className={cx(styles.chip, toneClass(tone))}>
      {icon && <Icon name={icon} size={14} />}
      {children}
    </span>
  );
}

export function Panel({
  title,
  description,
  actions,
  headingLevel = 2,
  className,
  children,
  id,
}: {
  title?: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  headingLevel?: 2 | 3;
  className?: string;
  children: ReactNode;
  id?: string;
}) {
  const Heading = headingLevel === 2 ? "h2" : "h3";
  const headingId = id ? `${id}-title` : undefined;
  return (
    <section className={cx(styles.panel, className)} aria-labelledby={headingId} id={id}>
      {(title || actions) && (
        <div className={styles.panelHeader}>
          <div>
            {title && (
              <Heading className={styles.panelTitle} id={headingId}>
                {title}
              </Heading>
            )}
            {description && <p className={styles.panelDescription}>{description}</p>}
          </div>
          {actions}
        </div>
      )}
      {children}
    </section>
  );
}

export function Overline({ children }: { children: ReactNode }) {
  return <p className={styles.overline}>{children}</p>;
}

export function Mono({ children, className }: { children: ReactNode; className?: string }) {
  return <span className={cx(styles.mono, className)}>{children}</span>;
}

const bannerIcon: Record<Tone, IconId> = {
  neutral: "info",
  ai: "loader",
  success: "check",
  warning: "alert",
  error: "alert",
  info: "info",
  primary: "info",
};

export function Banner({
  tone = "info",
  title,
  icon,
  children,
  actions,
  live,
}: {
  tone?: Tone;
  title?: ReactNode;
  icon?: IconId;
  children?: ReactNode;
  actions?: ReactNode;
  /** polite for progress/status, assertive only for blocking errors. */
  live?: "polite" | "assertive";
}) {
  const iconName = icon ?? bannerIcon[tone];
  return (
    <div
      className={cx(styles.banner, toneClass(tone))}
      role={live === "assertive" ? "alert" : live === "polite" ? "status" : undefined}
    >
      <Icon name={iconName} size={18} className={iconName === "loader" ? styles.spin : undefined} />
      <div className={styles.bannerBody}>
        {title && <p className={styles.bannerTitle}>{title}</p>}
        {children && <div>{children}</div>}
        {actions && <div className={styles.bannerActions}>{actions}</div>}
      </div>
    </div>
  );
}

export function PageHeader({
  overline,
  title,
  description,
  actions,
}: {
  overline?: ReactNode;
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <header className={styles.pageHeader}>
      <div className={styles.pageHeaderText}>
        {overline && <Overline>{overline}</Overline>}
        <h1 className={styles.pageTitle}>{title}</h1>
        {description && <p className={styles.pageDescription}>{description}</p>}
      </div>
      {actions && <div className={styles.pageActions}>{actions}</div>}
    </header>
  );
}

export function EmptyState({
  icon = "film",
  title,
  children,
  action,
}: {
  icon?: IconId;
  title: ReactNode;
  children?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className={styles.empty}>
      <span className={styles.emptyIcon}>
        <Icon name={icon} size={26} />
      </span>
      <h2 className={styles.panelTitle}>{title}</h2>
      {children && <div className={styles.emptyText}>{children}</div>}
      {action}
    </div>
  );
}

export function Skeleton({
  width = "100%",
  height = 16,
  className,
}: {
  width?: number | string;
  height?: number | string;
  className?: string;
}) {
  return <div className={cx(styles.skeleton, className)} style={{ width, height }} aria-hidden />;
}

export function ProgressBar({
  value,
  label,
  valueText,
}: {
  value: number;
  label: string;
  valueText: string;
}) {
  const percent = Math.round(Math.min(1, Math.max(0, value)) * 100);
  return (
    <div className={styles.progress}>
      <div className={styles.progressLabel}>
        <span>{label}</span>
        <Mono>{valueText}</Mono>
      </div>
      <div
        className={styles.progressTrack}
        role="progressbar"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
        aria-valuetext={valueText}
      >
        <div className={styles.progressFill} style={{ width: `${percent}%` }} />
      </div>
    </div>
  );
}

export { styles as uiStyles };
