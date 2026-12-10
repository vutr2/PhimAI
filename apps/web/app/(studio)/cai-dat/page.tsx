import type { Metadata } from "next";

import { ConsentForm } from "@/components/client/consent-form";
import { Icon } from "@/components/icons";
import { studioStyles as s } from "@/components/studio";
import { Banner, Chip, PageHeader, Panel } from "@/components/ui";
import { getStudioDataSource } from "@/lib/studio/source";

export const metadata: Metadata = { title: "Cài đặt" };

export default async function SettingsPage() {
  const source = getStudioDataSource();
  if (!source) return null;
  const [viewer, consent] = await Promise.all([source.getViewer(), source.getConsent()]);
  return (
    <>
      <PageHeader overline="Tài khoản" title="Cài đặt" />
      <div className={s.stack}>
        <Panel title="Tài khoản">
          <dl className={s.facts}>
            <dt>Tên hiển thị</dt>
            <dd>{viewer.displayName}</dd>
            <dt>Đăng nhập</dt>
            <dd>
              {viewer.isTestIdentity ? (
                <Chip tone="warning" icon="info">
                  Tài khoản thử (chế độ mô phỏng)
                </Chip>
              ) : (
                "Descope"
              )}
            </dd>
            <dt>Giao diện</dt>
            <dd>Tối (giao diện sáng sẽ có sau)</dd>
            <dt>Ngôn ngữ</dt>
            <dd>Tiếng Việt</dd>
          </dl>
        </Panel>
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
        <Banner tone="neutral" title="Đăng xuất">
          Đăng nhập thật (Descope) sẽ có ở giai đoạn P01. Chế độ mô phỏng không có phiên đăng nhập.
        </Banner>
      </div>
    </>
  );
}
