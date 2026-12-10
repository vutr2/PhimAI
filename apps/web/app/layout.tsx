import type { Metadata, Viewport } from "next";
import { Fraunces, IBM_Plex_Mono, Inter } from "next/font/google";
import type { ReactNode } from "react";

import "./globals.css";

// Self-hosted at build time by next/font: browsers never contact Google (CSP font-src 'self').
// Every family includes the Vietnamese subset so stacked diacritics render from the same face.
const fraunces = Fraunces({
  subsets: ["latin", "vietnamese"],
  weight: ["600"],
  variable: "--font-fraunces",
  display: "swap",
});

const inter = Inter({
  subsets: ["latin", "vietnamese"],
  variable: "--font-inter",
  display: "swap",
});

const plexMono = IBM_Plex_Mono({
  subsets: ["latin", "vietnamese"],
  weight: ["400", "500"],
  variable: "--font-plex-mono",
  display: "swap",
});

export const metadata: Metadata = {
  title: { default: "PhimAI — Xưởng phim ngắn AI", template: "%s · PhimAI" },
  description: "Tạo phim ngắn 30–60 giây từ ý tưởng hoặc kịch bản tiếng Việt.",
  robots: { index: false, follow: false },
};

export const viewport: Viewport = {
  themeColor: "#0a0d14",
  colorScheme: "dark",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html
      lang="vi"
      className={`${fraunces.variable} ${inter.variable} ${plexMono.variable}`}
    >
      <body>
        <a href="#noi-dung" className="skip-link">
          Bỏ qua điều hướng
        </a>
        {children}
      </body>
    </html>
  );
}
