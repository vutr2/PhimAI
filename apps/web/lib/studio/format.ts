// Display formatting for Vietnamese UI. Pure functions; callers pass `now` so output is deterministic.

const integer = new Intl.NumberFormat("vi-VN", { maximumFractionDigits: 0 });

/** 1160 -> "1.160" */
export function formatNumber(value: number): string {
  return integer.format(value);
}

/** 1160 -> "1.160 credit" */
export function formatCredits(value: number): string {
  return `${formatNumber(value)} credit`;
}

/** Signed ledger amount: +1.200 / −1.160 (true minus sign for screen readers and alignment). */
export function formatSignedCredits(value: number): string {
  if (value === 0) return "0";
  return `${value > 0 ? "+" : "−"}${formatNumber(Math.abs(value))}`;
}

/** 99000 -> "99.000 ₫" */
export function formatVnd(value: number): string {
  return `${formatNumber(value)} ₫`;
}

/** 6.5 -> "6,5 giây" */
export function formatSeconds(value: number): string {
  const text = Number.isInteger(value) ? String(value) : value.toFixed(1).replace(".", ",");
  return `${text} giây`;
}

/** 42.4 -> "00:00:42:10" at 25 fps */
export function formatTimecode(totalSeconds: number, fps = 25): string {
  const whole = Math.floor(totalSeconds);
  const frames = Math.round((totalSeconds - whole) * fps);
  const h = Math.floor(whole / 3600);
  const m = Math.floor((whole % 3600) / 60);
  const s = whole % 60;
  return [h, m, s, frames].map((n) => String(n).padStart(2, "0")).join(":");
}

/** "mm:ss" countdown, clamped at zero. */
export function formatCountdown(msRemaining: number): string {
  const total = Math.max(0, Math.ceil(msRemaining / 1000));
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

const dateTime = new Intl.DateTimeFormat("vi-VN", {
  day: "2-digit",
  month: "2-digit",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  timeZone: "Asia/Ho_Chi_Minh",
});

export function formatDateTime(iso: string): string {
  return dateTime.format(new Date(iso));
}

export function formatRelative(iso: string, now: Date): string {
  const diffSeconds = Math.round((now.getTime() - new Date(iso).getTime()) / 1000);
  if (diffSeconds < 45) return "vừa xong";
  const minutes = Math.round(diffSeconds / 60);
  if (minutes < 60) return `${minutes} phút trước`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} giờ trước`;
  const days = Math.round(hours / 24);
  if (days < 7) return `${days} ngày trước`;
  return formatDateTime(iso);
}
