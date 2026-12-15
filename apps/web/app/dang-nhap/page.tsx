import type { Metadata } from "next";
import Link from "next/link";

import { DescopeAuthProvider, LoginFlow } from "@/components/client/auth";
import { Icon } from "@/components/icons";
import shell from "@/components/shell.module.css";
import { Banner, ButtonLink, Panel } from "@/components/ui";
import { currentAuthConfig } from "@/lib/auth/config";
import { NEXT_PARAM, safeNextPath } from "@/lib/auth/redirect";

import styles from "../landing.module.css";

export const metadata: Metadata = { title: "Đăng nhập" };
export const dynamic = "force-dynamic";

export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<{ [key: string]: string | string[] | undefined }>;
}) {
  const params = await searchParams;
  const expired = params["ly-do"] === "het-han";
  const nextPath = safeNextPath(params[NEXT_PARAM]);
  const auth = currentAuthConfig();

  return (
    <div className={styles.page}>
      <header className={styles.nav}>
        <Link href="/" className={shell.brand}>
          <span className={shell.brandMark}>
            <Icon name="clapper" size={18} />
          </span>
          PhimAI
        </Link>
      </header>
      <main
        id="noi-dung"
        style={{ maxWidth: 480, margin: "0 auto", padding: "24px 16px 64px", display: "grid", gap: 16 }}
      >
        {expired && (
          <Banner tone="warning" title="Phiên đăng nhập đã hết hạn" live="polite">
            Vui lòng đăng nhập lại để tiếp tục. Dự án của bạn vẫn được lưu an toàn.
          </Banner>
        )}
        <Panel
          title="Đăng nhập vào PhimAI"
          description="Đăng nhập hoặc tạo tài khoản bằng mật khẩu hoặc tài khoản mạng xã hội."
        >
          <div style={{ display: "grid", gap: 16 }}>
            {auth.mode === "descope" && (
              <DescopeAuthProvider projectId={auth.projectId}>
                <LoginFlow flowId={auth.flowId} nextPath={nextPath} />
              </DescopeAuthProvider>
            )}
            {auth.mode === "test" && (
              <>
                <Banner tone="info" title="Môi trường phát triển">
                  Chưa cấu hình Descope trên máy này, nên dùng tài khoản thử.
                </Banner>
                <ButtonLink href={nextPath} variant="secondary" icon="user" block>
                  Tiếp tục với tài khoản thử
                </ButtonLink>
              </>
            )}
            {auth.mode === "disabled" && (
              <Banner tone="warning" title="Chưa thể đăng nhập" live="polite">
                Hệ thống đăng nhập chưa được cấu hình. Vui lòng quay lại sau.
              </Banner>
            )}
            <p style={{ fontSize: "var(--text-caption)", color: "var(--text-muted)" }}>
              Khi tiếp tục, bạn đồng ý với Điều khoản sử dụng và Chính sách quyền riêng tư của PhimAI
              (sẽ được công bố trước khi phát hành).
            </p>
          </div>
        </Panel>
      </main>
    </div>
  );
}
