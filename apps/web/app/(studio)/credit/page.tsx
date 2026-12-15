import type { Metadata } from "next";
import Link from "next/link";

import { PackagePicker } from "@/components/client/payments";
import { BalanceSummary, LedgerTable, studioStyles as s } from "@/components/studio";
import { Banner, ButtonLink, EmptyState, PageHeader, Panel } from "@/components/ui";
import { formatCredits } from "@/lib/studio/format";
import { ledgerKindMeta } from "@/lib/studio/labels";
import { isValidId, projectPath } from "@/lib/studio/routes";
import { getAuthorizedDataSource } from "@/lib/studio/authorized";
import type { LedgerKind } from "@/lib/studio/types";

export const metadata: Metadata = { title: "Credit & thanh toán" };

const FILTERS: (LedgerKind | "tat-ca")[] = ["tat-ca", "topup", "hold", "charge", "release", "refund"];

export default async function CreditPage({
  searchParams,
}: {
  searchParams: Promise<{ [key: string]: string | string[] | undefined }>;
}) {
  const source = await getAuthorizedDataSource();
  if (!source) return null;
  const query = await searchParams;
  const [balance, packages, ledger] = await Promise.all([
    source.getCreditBalance(),
    source.listPackages(),
    source.listLedger(),
  ]);
  const need = Number(query.can);
  const needed = Number.isInteger(need) && need > 0 && need < 1_000_000 ? need : null;
  const projectId = isValidId(query["du-an"]) ? query["du-an"] : null;
  const suggested = needed ? packages.find((p) => p.credits >= needed) ?? packages.at(-1) : null;
  const filter = typeof query.loai === "string" && FILTERS.includes(query.loai as LedgerKind) ? query.loai : "tat-ca";
  const entries = filter === "tat-ca" ? ledger : ledger.filter((e) => e.kind === filter);

  return (
    <>
      <PageHeader
        overline="Tài khoản"
        title="Credit & thanh toán"
        description="Credit là đơn vị nội bộ của PhimAI. Mọi khoản giữ, trừ và hoàn đều được ghi lại bên dưới."
      />
      <div className={s.stack}>
        {needed && (
          <Banner
            tone="warning"
            title={`Bạn cần thêm ${formatCredits(needed)}`}
            actions={
              projectId && (
                <ButtonLink href={projectPath(projectId, "bao-gia")} variant="secondary" size="sm">
                  Quay lại báo giá
                </ButtonLink>
              )
            }
          >
            Gói được gợi ý bên dưới đủ cho khoản tạm giữ của bạn.
          </Banner>
        )}
        <div className={s.twoCol}>
          <Panel title="Nạp credit" description="Giá mẫu trong chế độ mô phỏng, chưa phải bảng giá chính thức.">
            <PackagePicker packages={packages} suggestedId={suggested?.id ?? null} />
          </Panel>
          <Panel title="Số dư" headingLevel={2}>
            <BalanceSummary balance={balance} />
          </Panel>
        </div>
        <Panel title="Lịch sử giao dịch">
          <div className={s.stack}>
            <nav aria-label="Lọc theo loại giao dịch" className={s.tabs}>
              {FILTERS.map((item) => (
                <Link
                  key={item}
                  href={item === "tat-ca" ? "/credit" : `/credit?loai=${item}`}
                  className={s.filterLink}
                  aria-current={filter === item ? "page" : undefined}
                >
                  {item === "tat-ca" ? "Tất cả" : ledgerKindMeta[item].label}
                </Link>
              ))}
            </nav>
            {entries.length ? (
              <LedgerTable entries={entries} />
            ) : (
              <EmptyState icon="coins" title="Chưa có giao dịch loại này" />
            )}
          </div>
        </Panel>
      </div>
    </>
  );
}
