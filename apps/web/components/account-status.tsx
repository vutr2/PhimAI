import { LogoutButton } from "./client/auth";
import { Banner, ButtonLink, PageHeader } from "./ui";

/**
 * Shown in place of Studio content when the API refuses the signed-in session (fail closed): the
 * web's own check passed, but the backend is the authority for the account. No redirect to the
 * sign-in page here, because that page would send a still-valid session straight back (a loop).
 */
export function AccountBlocked({
  reason,
  canSignOut,
}: {
  reason: "unauthenticated" | "forbidden";
  canSignOut: boolean;
}) {
  const env = process.env.PHIMAI_ENV;
  const showDevHint = reason === "unauthenticated" && (env === "local" || env === "test");
  const action = canSignOut ? (
    <LogoutButton />
  ) : (
    <ButtonLink href="/" variant="secondary">
      Về trang chủ
    </ButtonLink>
  );
  return (
    <>
      {reason === "forbidden" ? (
        <PageHeader
          overline="Tài khoản"
          title="Tài khoản đang bị tạm khóa"
          description="Tài khoản này hiện không dùng được Studio. Nếu bạn nghĩ đây là nhầm lẫn, hãy liên hệ bộ phận hỗ trợ."
          actions={action}
        />
      ) : (
        <PageHeader
          overline="Tài khoản"
          title="Máy chủ chưa chấp nhận phiên đăng nhập"
          description="Phiên của bạn có thể đã hết hạn. Hãy đăng xuất rồi đăng nhập lại."
          actions={action}
        />
      )}
      {showDevHint && (
        <Banner tone="info" title="Dành cho nhà phát triển">
          Kiểm tra PHIMAI_AUTH_MODE và PHIMAI_DESCOPE_PROJECT_ID của API có khớp với chế độ đăng
          nhập của web không (web dùng Descope thì API phải ở chế độ descope cùng Project ID).
        </Banner>
      )}
    </>
  );
}

export function AccountUnavailableBanner() {
  return (
    <Banner tone="warning" title="Chưa kết nối được máy chủ PhimAI">
      Bạn vẫn xem được dữ liệu mẫu. Thông tin tài khoản sẽ hiện lại khi máy chủ hoạt động.
    </Banner>
  );
}
