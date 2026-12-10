import type { Metadata } from "next";
import Link from "next/link";

import { Icon } from "@/components/icons";
import shell from "@/components/shell.module.css";
import { Banner, ButtonLink, Panel } from "@/components/ui";
import { resolveDataSourceConfig } from "@/lib/studio/source";

import styles from "../landing.module.css";

export const metadata: Metadata = { title: "Đăng nhập" };
export const dynamic = "force-dynamic";

export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<{ [key: string]: string | string[] | undefined }>;
}) {
  const expired = (await searchParams)["ly-do"] === "het-han";
  const mock =
    resolveDataSourceConfig({
      PHIMAI_ENV: process.env.PHIMAI_ENV,
      PHIMAI_WEB_DATA_SOURCE: process.env.PHIMAI_WEB_DATA_SOURCE,
    }).kind === "mock";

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
      <main id="noi-dung" style={{ maxWidth: 480, margin: "0 auto", padding: "24px 16px 64px", display: "grid", gap: 16 }}>
        {expired && (
          <Banner tone="warning" title="Phiên đăng nhập đã hết hạn" live="polite">
            Vui lòng đăng nhập lại để tiếp tục. Dự án của bạn vẫn được lưu an toàn.
          </Banner>
        )}
        <Panel title="Đăng nhập vào PhimAI" description="Dùng email (mã OTP) hoặc tài khoản Google.">
          <div style={{ display: "grid", gap: 16 }}>
            <div
              role="region"
              aria-label="Khung đăng nhập"
              style={{
                display: "grid",
                placeItems: "center",
                minHeight: 220,
                border: "1px dashed var(--border-strong)",
                borderRadius: "var(--radius-lg)",
                color: "var(--text-muted)",
                textAlign: "center",
                padding: 24,
              }}
            >
              <div style={{ display: "grid", gap: 8, justifyItems: "center" }}>
                <Icon name="lock" size={28} />
                <span>Khung đăng nhập Descope sẽ hiển thị ở đây (giai đoạn P01).</span>
              </div>
            </div>
            {mock && (
              <ButtonLink href="/studio" variant="secondary" icon="user" block>
                Tiếp tục với tài khoản thử (môi trường phát triển)
              </ButtonLink>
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
