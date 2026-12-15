import type { Metadata } from "next";

import { AccountName, LogoutButton, ProfileWidget } from "@/components/client/auth";
import { ConsentForm } from "@/components/client/consent-form";
import { Icon } from "@/components/icons";
import { studioStyles as s } from "@/components/studio";
import { Banner, Chip, PageHeader, Panel } from "@/components/ui";
import type { AccountResult } from "@/lib/api";
import { getAccount } from "@/lib/auth/account";
import { currentAuthConfig } from "@/lib/auth/config";
import { requireViewer } from "@/lib/auth/session";
import { formatDateTime } from "@/lib/studio/format";
import { getAuthorizedDataSource } from "@/lib/studio/authorized";

export const metadata: Metadata = { title: "Cài đặt" };

export default async function SettingsPage() {
  const signedIn = await requireViewer();
  const auth = currentAuthConfig();
  const source = await getAuthorizedDataSource();
  if (!source) return null;
  const [viewer, consent, account] = await Promise.all([
    source.getViewer(),
    source.getConsent(),
    getAccount(),
  ]);
  return (
    <>
      <PageHeader overline="Tài khoản" title="Cài đặt" />
      <div className={s.stack}>
        <Panel title="Tài khoản">
          <dl className={s.facts}>
            <dt>Tên hiển thị</dt>
            <dd>{signedIn.mode === "descope" ? <AccountName /> : viewer.displayName}</dd>
            <dt>Đăng nhập</dt>
            <dd>
              {signedIn.mode === "descope" ? (
                "Email, mật khẩu hoặc mạng xã hội"
              ) : (
                <Chip tone="warning" icon="info">
                  Tài khoản thử (chế độ mô phỏng)
                </Chip>
              )}
            </dd>
            <dt>Máy chủ</dt>
            <dd>
              <ServerChip account={account} />
            </dd>
            {account.kind === "ok" && (
              <>
                <dt>Mã tài khoản</dt>
                <dd>
                  <code data-testid="account-id">{account.account.user_id}</code>
                </dd>
                <dt>Tạo lúc</dt>
                <dd>{formatDateTime(account.account.created_at)}</dd>
              </>
            )}
            <dt>Giao diện</dt>
            <dd>Tối (giao diện sáng sẽ có sau)</dd>
            <dt>Ngôn ngữ</dt>
            <dd>Tiếng Việt</dd>
          </dl>
        </Panel>
        {signedIn.mode === "descope" && auth.mode === "descope" ? (
          <Panel
            title="Hồ sơ đăng nhập"
            description="Đổi tên, email, mật khẩu hoặc thêm passkey. Thông tin này do dịch vụ đăng nhập lưu giữ."
          >
            <ProfileWidget widgetId={auth.profileWidgetId} />
          </Panel>
        ) : (
          <Banner tone="neutral" title="Hồ sơ đăng nhập">
            Chế độ phát triển dùng tài khoản thử, nên không có hồ sơ đăng nhập để chỉnh sửa.
          </Banner>
        )}
        <Panel
          title="Quyền riêng tư & đồng ý"
          description="Bạn có thể thay đổi bất cứ lúc nào. Thay đổi áp dụng cho các lần tạo sau."
        >
          <ConsentForm consent={consent} />
        </Panel>
        <Panel title="Dữ liệu của bạn">
          <ul className={`${s.stackSm} ${s.small}`}>
            <li className={s.row}>
              <Icon name="lock" size={16} /> Mọi dự án, tệp tải lên và phim đều riêng tư; chỉ bạn
              truy cập được.
            </li>
            <li className={s.row}>
              <Icon name="trash" size={16} /> Xóa một dự án ở trang Kết quả của dự án đó. Lịch sử giao
              dịch credit được giữ theo quy định về hồ sơ tài chính.
            </li>
            <li className={s.row}>
              <Icon name="info" size={16} /> Thời gian lưu trữ và nơi xử lý dữ liệu sẽ được công bố
              trong Chính sách quyền riêng tư trước khi phát hành chính thức.
            </li>
          </ul>
        </Panel>
        {signedIn.mode === "descope" ? (
          <Panel title="Đăng xuất" description="Kết thúc phiên đăng nhập trên thiết bị này.">
            <LogoutButton />
          </Panel>
        ) : (
          <Banner tone="neutral" title="Đăng xuất">
            Chế độ phát triển dùng tài khoản thử, không có phiên đăng nhập để kết thúc.
          </Banner>
        )}
      </div>
    </>
  );
}

function ServerChip({ account }: { account: AccountResult }) {
  switch (account.kind) {
    case "ok":
      return (
        <Chip tone="success" icon="check">
          Đã kết nối
        </Chip>
      );
    case "unconfigured":
      return (
        <Chip tone="neutral" icon="info">
          Chưa kết nối (bản demo dữ liệu mẫu)
        </Chip>
      );
    default:
      return (
        <Chip tone="warning" icon="wifiOff">
          Không kết nối được
        </Chip>
      );
  }
}
