// Gate for private pages and private API routes (Next.js 16 proxy, Node.js runtime).
//
// A first line of defence only: pages, server actions and API routes call requireViewer() /
// verify the session again themselves. Public pages (landing, login, status) are not matched.
import { NextResponse, type NextRequest } from "next/server";

import { decideAccess } from "@/lib/auth/access";
import { currentAuthConfig } from "@/lib/auth/config";
import { SESSION_COOKIE, sessionVerifierFor } from "@/lib/auth/verify";

export async function proxy(request: NextRequest) {
  const config = currentAuthConfig();
  const sessionValid =
    config.mode === "descope" &&
    (await sessionVerifierFor(config.projectId)(request.cookies.get(SESSION_COOKIE)?.value)) !==
      null;
  const decision = decideAccess(
    config,
    sessionValid,
    request.nextUrl.pathname,
    request.nextUrl.search,
  );
  if (decision.kind === "allow") return NextResponse.next();
  if (decision.kind === "unauthorized") {
    return NextResponse.json(
      { error: { code: "unauthenticated", message: "Authentication required." } },
      { status: 401, headers: { "Cache-Control": "no-store" } },
    );
  }
  return NextResponse.redirect(new URL(decision.location, request.url));
}

export const config = {
  matcher: [
    "/studio/:path*",
    "/du-an/:path*",
    "/credit/:path*",
    "/cai-dat/:path*",
    "/api/du-an/:path*",
  ],
};
