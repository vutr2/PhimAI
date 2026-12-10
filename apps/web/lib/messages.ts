// Vietnamese user-facing text for the system status page.
export const messages = {
  title: "PhimAI — Xưởng phim ngắn AI",
  tagline: "Tạo phim ngắn 30–60 giây từ ý tưởng hoặc kịch bản tiếng Việt.",
  devNotice:
    "Bản phát triển nội bộ. Hệ thống đang dùng nhà cung cấp mô phỏng; chưa gọi AI thật và chưa có giao dịch thật.",
  apiHeading: "Trạng thái máy chủ API",
  status: {
    ready: "Sẵn sàng",
    not_ready: "Chưa sẵn sàng",
    unreachable: "Không kết nối được",
    unconfigured: "Chưa cấu hình địa chỉ API",
  },
  components: {
    postgres: "Cơ sở dữ liệu",
    redis_cache: "Bộ nhớ đệm",
    redis_broker: "Hàng đợi tác vụ",
  } as Record<string, string>,
  check: { ok: "hoạt động", unavailable: "không khả dụng" },
} as const;
