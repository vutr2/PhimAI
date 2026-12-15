"use client";

// Descope browser integration: provider, sign-in flow, session keep-alive and the user menu.
//
// Token storage (ADR 0006): no Descope custom domain yet, so the project returns tokens in the
// response body. The SDK keeps the refresh token in localStorage and writes the session token to a
// first-party cookie (DS, SameSite=Lax, Secure) so server code can verify it. That cookie is
// readable by JavaScript; a custom domain with HttpOnly cookies is a production prerequisite.
import { AuthProvider } from "@descope/nextjs-sdk";
import { useDescope, useSession, useUser } from "@descope/nextjs-sdk/client";
import dynamic from "next/dynamic";
import { useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";

import { Icon } from "@/components/icons";
import styles from "@/components/shell.module.css";
import { Banner, Button, Skeleton } from "@/components/ui";
import { loginHref } from "@/lib/auth/redirect";

// The flow is a web component that only runs in the browser.
const Descope = dynamic(() => import("@descope/nextjs-sdk").then((mod) => mod.Descope), {
  ssr: false,
  loading: () => <Skeleton height={320} />,
});

const UserProfile = dynamic(() => import("@descope/nextjs-sdk").then((mod) => mod.UserProfile), {
  ssr: false,
  loading: () => <Skeleton height={360} />,
});

export function DescopeAuthProvider({
  projectId,
  children,
}: {
  projectId: string;
  children: ReactNode;
}) {
  return (
    <AuthProvider projectId={projectId} sessionTokenViaCookie={{ sameSite: "Lax", secure: true }}>
      {children}
    </AuthProvider>
  );
}

/** Keeps the session refreshed while a Studio tab is open (the SDK refreshes only when used). */
export function SessionKeeper() {
  useSession();
  return null;
}

export function LoginFlow({ flowId, nextPath }: { flowId: string; nextPath: string }) {
  const router = useRouter();
  const { isAuthenticated, isSessionLoading } = useSession();
  const [failed, setFailed] = useState(false);

  // Already signed in (for example the refresh token renewed an expired session): go on.
  useEffect(() => {
    if (!isSessionLoading && isAuthenticated) {
      router.replace(nextPath);
      router.refresh();
    }
  }, [isAuthenticated, isSessionLoading, nextPath, router]);

  return (
    <div style={{ display: "grid", gap: 16 }}>
      {failed && (
        <Banner tone="error" title="Chưa đăng nhập được" live="assertive">
          Có lỗi khi đăng nhập. Vui lòng thử lại; nếu vẫn lỗi, hãy tải lại trang.
        </Banner>
      )}
      <div aria-label="Khung đăng nhập" role="region">
        <Descope
          flowId={flowId}
          theme="dark"
          locale="vi"
          onSuccess={() => {
            setFailed(false);
            router.replace(nextPath);
            router.refresh();
          }}
          onError={() => setFailed(true)}
        />
      </div>
    </div>
  );
}

function useSignOut() {
  const sdk = useDescope();
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  async function signOut() {
    setBusy(true);
    try {
      // Revokes the refresh token at Descope and clears the stored tokens and the DS cookie.
      await sdk.logout();
    } finally {
      router.replace("/dang-nhap");
      router.refresh();
    }
  }
  return { busy, signOut };
}

export function LogoutButton() {
  const { busy, signOut } = useSignOut();
  return (
    <Button variant="secondary" icon="arrowRight" onClick={signOut} disabled={busy}>
      Đăng xuất
    </Button>
  );
}

export function UserMenu() {
  const { user, isUserLoading } = useUser();
  const { busy, signOut } = useSignOut();
  const label = isUserLoading ? "…" : user?.name || user?.email || "Tài khoản";

  return (
    <span className={styles.user}>
      <span className={styles.avatar}>
        <Icon name="user" size={16} />
      </span>
      <span className={styles.userName}>{label}</span>
      <Button variant="ghost" size="sm" onClick={signOut} disabled={busy} aria-label="Đăng xuất">
        Đăng xuất
      </Button>
    </span>
  );
}

/** Name or email of the signed-in Descope user (display only; identity is the verified `sub`). */
export function AccountName() {
  const { user, isUserLoading } = useUser();
  if (isUserLoading) return <>…</>;
  return <>{user?.name || user?.email || "Tài khoản của bạn"}</>;
}

/**
 * Descope User Profile widget (owner-configured in the Descope Widget Editor): name, email,
 * password and passkeys. That data lives at Descope; PhimAI's database keeps only the stable
 * subject, so profile edits never change which PhimAI account the user maps to.
 */
export function ProfileWidget({ widgetId }: { widgetId: string }) {
  const router = useRouter();
  const { signOut } = useSignOut();
  return (
    <div aria-label="Hồ sơ đăng nhập" role="region">
      <UserProfile
        widgetId={widgetId}
        theme="dark"
        locale="vi"
        // The widget's own logout: clear the app session too (DS cookie, stored tokens).
        onLogout={() => {
          signOut().catch(() => undefined);
        }}
        // Descope no longer recognises this session: sign in again and come back here.
        onFlowPopupUnauthenticated={() => {
          router.replace(loginHref("/cai-dat"));
          router.refresh();
        }}
      />
    </div>
  );
}
