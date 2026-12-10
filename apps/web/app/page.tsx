import Link from "next/link";

import { Icon } from "@/components/icons";
import { Poster } from "@/components/poster";
import shell from "@/components/shell.module.css";
import { AgentChip, ButtonLink, Overline } from "@/components/ui";
import { agentMeta } from "@/lib/studio/labels";
import type { AgentRole } from "@/lib/studio/types";

import styles from "./landing.module.css";

const AGENTS: { role: AgentRole; text: string }[] = [
  { role: "director", text: "Đọc ý tưởng của bạn, viết kịch bản, hồ sơ nhân vật và storyboard từng cảnh." },
  { role: "producer", text: "Tạo hình ảnh, video, lồng tiếng và âm thanh cho từng cảnh rồi dựng thành phim." },
  { role: "verifier", text: "Kiểm tra tính liên tục, thời lượng và chất lượng; đề xuất sửa khi cần." },
];

export default function LandingPage() {
  return (
    <div className={styles.page}>
      <header className={styles.nav}>
        <Link href="/" className={shell.brand}>
          <span className={shell.brandMark}>
            <Icon name="clapper" size={18} />
          </span>
          PhimAI
        </Link>
        <ButtonLink href="/dang-nhap" variant="secondary" size="sm">
          Đăng nhập
        </ButtonLink>
      </header>
      <main id="noi-dung">
        <section className={styles.hero}>
          <div className={styles.heroText}>
            <Overline>Xưởng phim ngắn AI cho người Việt</Overline>
            <h1 className={styles.title}>Từ một ý tưởng tiếng Việt đến phim ngắn 60 giây.</h1>
            <p className={styles.lead}>
              Nhập ý tưởng hoặc tải lên kịch bản. Xem trước kịch bản và storyboard, biết rõ chi phí
              trước khi làm, rồi nhận phim MP4 dọc hoặc ngang có phụ đề và lồng tiếng.
            </p>
            <div className={styles.actions}>
              <ButtonLink href="/dang-nhap" icon="sparkles">
                Bắt đầu tạo phim
              </ButtonLink>
              <ButtonLink href="#cach-hoat-dong" variant="secondary">
                Cách hoạt động
              </ButtonLink>
            </div>
          </div>
          <div className={styles.reel} aria-hidden="true">
            {["pho-co", "xe-buyt", "dieu"].map((seed) => (
              <div key={seed} className={styles.reelFrame}>
                <Poster seed={seed} aspectRatio="9:16" />
              </div>
            ))}
          </div>
        </section>
        <section id="cach-hoat-dong" className={styles.section} aria-labelledby="agents-title">
          <Overline>Ba vai trò AI</Overline>
          <h2 id="agents-title" style={{ fontSize: "var(--text-h2)", marginTop: 8 }}>
            Một đoàn làm phim nhỏ, bạn là người duyệt cuối cùng
          </h2>
          <ul className={styles.agents}>
            {AGENTS.map(({ role, text }) => (
              <li key={role} className={styles.agent}>
                <AgentChip role={role} />
                <strong>{agentMeta[role].description}</strong>
                <p style={{ color: "var(--text-muted)" }}>{text}</p>
              </li>
            ))}
          </ul>
        </section>
      </main>
      <footer className={styles.footer}>
        <span>© PhimAI · Bản phát triển, chưa phát hành chính thức.</span>
        <span>
          <Link href="/trang-thai">Trạng thái hệ thống</Link>
        </span>
      </footer>
    </div>
  );
}
