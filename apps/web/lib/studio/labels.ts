// Vietnamese labels for every enumerated state. Each status maps to a tone (colour token family)
// and an icon so colour is never the only signal (WCAG 1.4.1).
import type {
  ActionErrorCode,
  AgentRole,
  JobState,
  LedgerKind,
  OrderStatus,
  ProjectStatus,
  StepState,
  TrackKind,
} from "./types";

export type Tone = "neutral" | "ai" | "success" | "warning" | "error" | "info" | "primary";
export type IconName =
  | "pencil"
  | "loader"
  | "clock"
  | "check"
  | "alert"
  | "x"
  | "ban"
  | "refresh"
  | "coins"
  | "pause";

export interface StatusMeta {
  label: string;
  tone: Tone;
  icon: IconName;
}

export const projectStatusMeta: Record<ProjectStatus, StatusMeta> = {
  draft: { label: "Nháp", tone: "neutral", icon: "pencil" },
  preproduction: { label: "Đang tiền kỳ", tone: "ai", icon: "loader" },
  awaiting_approval: { label: "Chờ duyệt báo giá", tone: "warning", icon: "clock" },
  producing: { label: "Đang sản xuất", tone: "ai", icon: "loader" },
  completed: { label: "Hoàn thành", tone: "success", icon: "check" },
  needs_review: { label: "Cần xem lại", tone: "warning", icon: "alert" },
  failed: { label: "Thất bại", tone: "error", icon: "x" },
  cancelled: { label: "Đã hủy", tone: "neutral", icon: "ban" },
};

export const stepStateMeta: Record<StepState, StatusMeta> = {
  pending: { label: "Đang chờ", tone: "neutral", icon: "clock" },
  running: { label: "Đang chạy", tone: "ai", icon: "loader" },
  done: { label: "Xong", tone: "success", icon: "check" },
  failed: { label: "Lỗi", tone: "error", icon: "x" },
};

export const jobStateMeta: Record<JobState, StatusMeta> = {
  queued: { label: "Đang chờ", tone: "neutral", icon: "clock" },
  running: { label: "Đang chạy", tone: "ai", icon: "loader" },
  waiting_provider: { label: "Chờ nhà cung cấp", tone: "info", icon: "pause" },
  succeeded: { label: "Xong", tone: "success", icon: "check" },
  failed: { label: "Lỗi", tone: "error", icon: "x" },
  needs_review: { label: "Cần xem lại", tone: "warning", icon: "alert" },
  reused: { label: "Dùng lại", tone: "info", icon: "refresh" },
  cancelled: { label: "Đã hủy", tone: "neutral", icon: "ban" },
};

export const orderStatusMeta: Record<OrderStatus, StatusMeta> = {
  pending: { label: "Đang chờ thanh toán", tone: "warning", icon: "clock" },
  confirming: { label: "Đang xác nhận", tone: "ai", icon: "loader" },
  paid: { label: "Đã thanh toán", tone: "success", icon: "check" },
  failed: { label: "Thất bại", tone: "error", icon: "x" },
  expired: { label: "Hết hạn", tone: "neutral", icon: "ban" },
  refunded: { label: "Đã hoàn tiền", tone: "info", icon: "refresh" },
};

export const ledgerKindMeta: Record<LedgerKind, StatusMeta> = {
  topup: { label: "Nạp", tone: "success", icon: "coins" },
  hold: { label: "Tạm giữ", tone: "warning", icon: "pause" },
  charge: { label: "Trừ", tone: "primary", icon: "check" },
  release: { label: "Hoàn giữ", tone: "info", icon: "refresh" },
  refund: { label: "Hoàn tiền", tone: "info", icon: "refresh" },
  adjustment: { label: "Điều chỉnh", tone: "neutral", icon: "pencil" },
};

export const agentMeta: Record<AgentRole, { label: string; description: string }> = {
  director: { label: "Đạo diễn", description: "Kịch bản, hồ sơ nhân vật, storyboard" },
  producer: { label: "Sản xuất", description: "Hình ảnh, video, lồng tiếng, dựng phim" },
  verifier: { label: "Kiểm định", description: "Chất lượng và tính liên tục" },
};

export const trackLabel: Record<TrackKind, string> = {
  image: "Hình ảnh",
  video: "Video",
  dialogue: "Lời thoại",
  sound: "Âm thanh",
};

export const actionErrorMessage: Record<ActionErrorCode, string> = {
  not_found: "Không tìm thấy dự án hoặc bạn không có quyền truy cập.",
  invalid_input: "Thông tin chưa hợp lệ. Vui lòng kiểm tra lại.",
  quote_expired: "Báo giá đã hết hạn. Hãy làm mới báo giá trước khi duyệt.",
  plan_changed: "Kế hoạch đã thay đổi sau khi báo giá. Hãy xem báo giá mới.",
  insufficient_credit: "Số dư credit không đủ cho khoản tạm giữ này.",
  invalid_state: "Thao tác không còn phù hợp với trạng thái hiện tại của dự án.",
  overloaded: "Hệ thống đang quá tải. Vui lòng thử lại sau ít phút.",
};
