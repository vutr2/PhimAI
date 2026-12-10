import Link from "next/link";
import type { ReactNode } from "react";

import { StudioNav } from "@/components/client/nav";
import { Icon } from "@/components/icons";
import styles from "@/components/shell.module.css";
import { StudioUnavailable } from "@/components/studio-unavailable";
import { formatNumber } from "@/lib/studio/format";
import { getStudioDataSource } from "@/lib/studio/source";

// Private, per-user data: always rendered per request, never cached.
export const dynamic = "force-dynamic";

export default async function StudioLayout({ children }: { children: ReactNode }) {
  const source = getStudioDataSource();
  if (!source) return <StudioUnavailable />;
  const [viewer, balance] = await Promise.all([source.getViewer(), source.getCreditBalance()]);

  return (
    <div className={styles.shell}>
      {viewer.isTestIdentity && (
        <div className={styles.mockBar} role="note">
          <div className={styles.mockBarInner}>
            <Icon name="info" size={16} />
            <span>
              Chế độ mô phỏng: tài khoản thử, dữ liệu mẫu, không gọi AI thật và không có giao dịch
              thật.
            </span>
          </div>
        </div>
      )}
      <header className={styles.header}>
        <div className={styles.headerInner}>
          <Link href="/studio" className={styles.brand}>
            <span className={styles.brandMark}>
              <Icon name="clapper" size={18} />
            </span>
            PhimAI
          </Link>
          <StudioNav variant="top" />
          <div className={styles.headerEnd}>
            <Link href="/credit" className={styles.credit}>
              <Icon name="coins" size={18} />
              <span>
                <span className="visually-hidden">Số dư khả dụng: </span>
                <span className={styles.creditValue}>{formatNumber(balance.available)}</span>{" "}
                credit
              </span>
              {balance.held > 0 && (
                <span className={styles.creditHeld}>· giữ {formatNumber(balance.held)}</span>
              )}
            </Link>
            <span className={styles.user}>
              <span className={styles.avatar}>
                <Icon name="user" size={16} />
              </span>
              {viewer.displayName}
            </span>
          </div>
        </div>
      </header>
      <main id="noi-dung" className={styles.main}>
        {children}
      </main>
      <StudioNav variant="tabs" />
    </div>
  );
}
