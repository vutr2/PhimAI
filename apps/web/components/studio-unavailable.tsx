import { Banner, ButtonLink, PageHeader } from "./ui";
import styles from "./shell.module.css";

/**
 * Shown when no data source is configured, or when mock data is requested outside local/test.
 * Fails closed: no sample data and no test identity outside development. The configuration hint
 * is shown only in local/test environments.
 */
export function StudioUnavailable() {
  const env = process.env.PHIMAI_ENV;
  const showDevHint = env === "local" || env === "test";
  return (
    <main id="noi-dung" className={styles.main}>
      <PageHeader
        overline="Studio"
        title="Studio chưa sẵn sàng"
        description="Máy chủ chưa được cấu hình nguồn dữ liệu cho Studio. Vui lòng quay lại sau."
        actions={
          <ButtonLink href="/" variant="secondary">
            Về trang chủ
          </ButtonLink>
        }
      />
      {showDevHint && (
        <Banner tone="info" title="Dành cho nhà phát triển">
          Đặt PHIMAI_WEB_DATA_SOURCE=mock để chạy Studio với dữ liệu mẫu trên máy của bạn. Chế độ mô
          phỏng chỉ được bật khi PHIMAI_ENV là local hoặc test.
        </Banner>
      )}
    </main>
  );
}
