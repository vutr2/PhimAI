"use client";

import { Banner, Button, PageHeader } from "@/components/ui";
import shell from "@/components/shell.module.css";

function digestOf(error: unknown): string | null {
  if (typeof error === "object" && error !== null && "digest" in error) {
    const digest = (error as { digest?: unknown }).digest;
    return typeof digest === "string" ? digest : null;
  }
  return null;
}

/** Never shows the error message itself: only an opaque request code for support. */
export default function ErrorPage({ error, retry }: { error: unknown; retry: () => void }) {
  const digest = digestOf(error);
  return (
    <main id="noi-dung" className={shell.main}>
      <PageHeader
        overline="Lỗi"
        title="Đã có lỗi xảy ra"
        description="Hệ thống chưa xử lý được yêu cầu này. Dữ liệu và credit của bạn không bị ảnh hưởng."
        actions={<Button onClick={() => retry()}>Thử lại</Button>}
      />
      {digest && (
        <Banner tone="neutral" title="Mã yêu cầu">
          Gửi mã <code>{digest}</code> cho bộ phận hỗ trợ nếu lỗi lặp lại.
        </Banner>
      )}
    </main>
  );
}
