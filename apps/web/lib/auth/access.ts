// The access decision for a private request, as a pure function (proxy.ts applies it).
import type { AuthConfig } from "./config";
import { isPrivateApiPath, loginHref } from "./redirect";

export type AccessDecision =
  | { kind: "allow" }
  | { kind: "login"; location: string }
  | { kind: "unauthorized" };

export function decideAccess(
  config: AuthConfig,
  sessionValid: boolean,
  pathname: string,
  search: string,
): AccessDecision {
  if (config.mode === "test") return { kind: "allow" };
  if (config.mode === "descope" && sessionValid) return { kind: "allow" };
  // API routes (SSE) answer 401; EventSource cannot follow a login redirect.
  if (isPrivateApiPath(pathname)) return { kind: "unauthorized" };
  return { kind: "login", location: loginHref(`${pathname}${search}`) };
}
