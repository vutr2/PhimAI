import { ButtonLink, EmptyState } from "@/components/ui";
import shell from "@/components/shell.module.css";

/** One message for "missing" and "not yours", so ids cannot be probed (handouts §16). */
export default function NotFound() {
  return (
    <main id="noi-dung" className={shell.main}>
      <EmptyState
        icon="eye"
        title="Không tìm thấy trang"
        action={
          <ButtonLink href="/studio" variant="secondary">
            Về Studio
          </ButtonLink>
        }
      >
        Trang không tồn tại hoặc bạn không có quyền truy cập.
      </EmptyState>
    </main>
  );
}
