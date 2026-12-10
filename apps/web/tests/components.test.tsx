import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { Poster } from "@/components/poster";
import { BalanceFlow, LedgerTable, QuoteLines, ShotCard } from "@/components/studio";
import { StatusBadge } from "@/components/ui";
import { jobStateMeta, projectStatusMeta } from "@/lib/studio/labels";

describe("rendering contracts", () => {
  it("every status badge carries visible text, not colour alone", () => {
    for (const meta of Object.values(projectStatusMeta)) {
      const html = renderToStaticMarkup(<StatusBadge meta={meta} />);
      expect(html).toContain(meta.label);
      expect(html).toContain('aria-hidden="true"');
    }
  });

  it("quote lines show the retry reserve and the total to hold", () => {
    const html = renderToStaticMarkup(
      <QuoteLines
        lines={[{ key: "image", label: "Hình ảnh", detail: "8 cảnh", credits: 320 }]}
        retryReserve={100}
        total={420}
      />,
    );
    expect(html).toContain("Dự phòng cho lần thử lại");
    expect(html).toContain("420 credit");
  });

  it("balance flow flags a shortfall", () => {
    const html = renderToStaticMarkup(<BalanceFlow available={695} hold={1160} />);
    expect(html).toContain("−465");
  });

  it("shot tracks expose their state to assistive technology", () => {
    const html = renderToStaticMarkup(
      <ShotCard
        shot={{
          sceneIndex: 3,
          title: "Mướp nhảy lên quầy",
          state: "waiting_provider",
          dependsOn: 2,
          attempt: 2,
          tracks: { image: "succeeded", video: "waiting_provider", dialogue: "succeeded", sound: "queued" },
        }}
      />,
    );
    expect(html).toContain(jobStateMeta.waiting_provider.label);
    expect(html).toContain("cần khung hình của cảnh 2");
    expect(html).toContain("Lần thử 2");
  });

  it("ledger charges are shown as settled from the hold, not a second deduction", () => {
    const html = renderToStaticMarkup(
      <LedgerTable
        entries={[
          { id: "1", at: "2026-12-09T10:00:00Z", kind: "charge", amount: -1060, balanceAfter: 940, projectTitle: "P", note: "Trừ" },
          { id: "2", at: "2026-12-09T09:00:00Z", kind: "hold", amount: -1160, balanceAfter: 940, projectTitle: "P", note: "Giữ" },
        ]}
      />,
    );
    expect(html).toContain("từ khoản giữ");
    expect(html).toContain("−1.160");
  });
});

describe("Poster", () => {
  it("keeps the sun inside the frame and building heights positive for any seed", () => {
    const seeds = ["du-an-banh-mi", "du-an-vuon-sen", "du-an-xe-buyt", "a", "zz-999", "du-an-tha-dieu"];
    for (const seed of seeds) {
      for (const aspectRatio of ["9:16", "16:9"] as const) {
        const html = renderToStaticMarkup(<Poster seed={seed} aspectRatio={aspectRatio} />);
        const width = aspectRatio === "9:16" ? 90 : 160;
        const circle = /<circle cx="([-\d.]+)" cy="[-\d.]+" r="([-\d.]+)"/.exec(html);
        expect(circle).not.toBeNull();
        const cx = Number(circle?.[1]);
        const r = Number(circle?.[2]);
        expect(cx - r).toBeGreaterThanOrEqual(0);
        expect(cx + r).toBeLessThanOrEqual(width);
        for (const match of html.matchAll(/height="([-\d.]+)"/g)) {
          expect(Number(match[1])).toBeGreaterThan(0);
        }
      }
    }
  });
});
