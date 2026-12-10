"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { Icon, type IconId } from "../icons";
import styles from "../shell.module.css";

interface NavItem {
  href: string;
  label: string;
  icon: IconId;
  /** Other path prefixes that belong to this section. */
  match: string[];
}

const ITEMS: NavItem[] = [
  { href: "/studio", label: "Dự án", icon: "film", match: ["/studio", "/du-an"] },
  { href: "/studio/tao-moi", label: "Tạo phim", icon: "plus", match: ["/studio/tao-moi"] },
  { href: "/credit", label: "Credit", icon: "coins", match: ["/credit"] },
  { href: "/cai-dat", label: "Cài đặt", icon: "settings", match: ["/cai-dat"] },
];

function activeHref(pathname: string): string | null {
  let best: { href: string; length: number } | null = null;
  for (const item of ITEMS) {
    for (const prefix of item.match) {
      const hit = pathname === prefix || pathname.startsWith(`${prefix}/`);
      if (hit && (!best || prefix.length > best.length)) best = { href: item.href, length: prefix.length };
    }
  }
  return best?.href ?? null;
}

export function StudioNav({ variant }: { variant: "top" | "tabs" }) {
  const pathname = usePathname();
  const active = activeHref(pathname);
  if (variant === "top") {
    return (
      <nav className={styles.nav} aria-label="Điều hướng chính">
        {ITEMS.map((item) => (
          <Link
            key={item.href}
            href={item.href}
            className={styles.navLink}
            aria-current={active === item.href ? "page" : undefined}
          >
            <Icon name={item.icon} size={18} />
            {item.label}
          </Link>
        ))}
      </nav>
    );
  }
  return (
    <nav className={styles.tabbar} aria-label="Điều hướng chính (di động)">
      {ITEMS.map((item) => (
        <Link
          key={item.href}
          href={item.href}
          className={styles.tab}
          aria-current={active === item.href ? "page" : undefined}
        >
          <Icon name={item.icon} size={22} />
          {item.label}
        </Link>
      ))}
    </nav>
  );
}
