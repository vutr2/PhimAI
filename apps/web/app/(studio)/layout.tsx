import Link from "next/link";
import type { ReactNode } from "react";

import { AccountBlocked, AccountUnavailableBanner } from "@/components/account-status";
import { DescopeAuthProvider, SessionKeeper, UserMenu } from "@/components/client/auth";
import { StudioNav } from "@/components/client/nav";
import { Icon } from "@/components/icons";
import styles from "@/components/shell.module.css";
import { StudioUnavailable } from "@/components/studio-unavailable";
import { getAccount } from "@/lib/auth/account";
import { currentAuthConfig } from "@/lib/auth/config";
import { requireViewer } from "@/lib/auth/session";
import { formatNumber } from "@/lib/studio/format";
import { getAuthorizedDataSource, isAccountBlocked } from "@/lib/studio/authorized";

// Private, per-user data: always rendered per request, never cached.
export const dynamic = "force-dynamic";

export default async function StudioLayout({ children }: { children: ReactNode }) {
  const viewer = await requireViewer();
  const auth = currentAuthConfig();
  const account = await getAccount();
  // The API is the authority for the account: if it refuses the session, no Studio data loads
  // (pages get no data source either, see getAuthorizedDataSource).
  if (await isAccountBlocked()) {
    const reason = account.kind === "forbidden" ? "forbidden" : "unauthenticated";
    const view = (
      <main id="noi-dung" className={styles.main}>
        <AccountBlocked reason={reason} canSignOut={auth.mode === "descope"} />
      </main>
    );
    return auth.mode === "descope" ? (
      <DescopeAuthProvider projectId={auth.projectId}>{view}</DescopeAuthProvider>
    ) : (
      view
    );
  }
  const source = await getAuthorizedDataSource();
  if (!source) return <StudioUnavailable />;
  const [sample, balance] = await Promise.all([source.getViewer(), source.getCreditBalance()]);

  const shell = (
    <div className={styles.shell}>
      {auth.mode === "descope" && <SessionKeeper />}
      {sample.isTestIdentity && (
        <div className={styles.mockBar} role="note">
          <div className={styles.mockBarInner}>
            <Icon name="info" size={16} />
            <span>
              {viewer.mode === "test"
                ? "Chế độ mô phỏng: tài khoản thử, dữ liệu mẫu, không gọi AI thật và không có giao dịch thật."
                : "Chế độ mô phỏng: bạn đã đăng nhập thật, nhưng dữ liệu là mẫu chung, không gọi AI thật và không có giao dịch thật."}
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
            {auth.mode === "descope" ? (
              <UserMenu />
            ) : (
              <span className={styles.user}>
                <span className={styles.avatar}>
                  <Icon name="user" size={16} />
                </span>
                {sample.displayName}
              </span>
            )}
          </div>
        </div>
      </header>
      <main id="noi-dung" className={styles.main}>
        {account.kind === "unavailable" && <AccountUnavailableBanner />}
        {children}
      </main>
      <StudioNav variant="tabs" />
    </div>
  );

  return auth.mode === "descope" ? (
    <DescopeAuthProvider projectId={auth.projectId}>{shell}</DescopeAuthProvider>
  ) : (
    shell
  );
}
