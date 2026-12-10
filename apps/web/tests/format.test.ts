import { describe, expect, it } from "vitest";

import {
  formatCountdown,
  formatCredits,
  formatRelative,
  formatSeconds,
  formatSignedCredits,
  formatTimecode,
  formatVnd,
} from "@/lib/studio/format";

describe("Vietnamese formatting", () => {
  it("groups thousands with dots", () => {
    expect(formatCredits(1160)).toBe("1.160 credit");
    expect(formatVnd(99000)).toBe("99.000 ₫");
  });

  it("signs ledger amounts with a true minus", () => {
    expect(formatSignedCredits(1200)).toBe("+1.200");
    expect(formatSignedCredits(-1160)).toBe("−1.160");
    expect(formatSignedCredits(0)).toBe("0");
  });

  it("uses a decimal comma for seconds", () => {
    expect(formatSeconds(6.5)).toBe("6,5 giây");
    expect(formatSeconds(4)).toBe("4 giây");
  });

  it("formats timecode at 25 fps and clamps countdowns", () => {
    expect(formatTimecode(42.4)).toBe("00:00:42:10");
    expect(formatCountdown(14 * 60_000 + 32_000)).toBe("14:32");
    expect(formatCountdown(-5)).toBe("00:00");
  });

  it("describes relative time against an injected clock", () => {
    const now = new Date("2026-12-09T10:00:00Z");
    expect(formatRelative("2026-12-09T09:59:50Z", now)).toBe("vừa xong");
    expect(formatRelative("2026-12-09T09:58:00Z", now)).toBe("2 phút trước");
    expect(formatRelative("2026-12-09T07:00:00Z", now)).toBe("3 giờ trước");
    expect(formatRelative("2026-12-06T10:00:00Z", now)).toBe("3 ngày trước");
  });
});
