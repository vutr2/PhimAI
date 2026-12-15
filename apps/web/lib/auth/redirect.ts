// Which paths need a signed-in user, and where to send someone after they sign in.
//
// The return path comes from the URL (?tiep=...), so it is untrusted: only same-origin private
// paths are accepted. Anything else ("//evil.example", "https://...", "/\\evil", control
// characters, non-private paths) falls back to /studio. This prevents open redirects.

export const LOGIN_PATH = "/dang-nhap";
export const DEFAULT_AFTER_LOGIN = "/studio";
export const NEXT_PARAM = "tiep";

export const PRIVATE_PREFIXES = ["/studio", "/du-an", "/credit", "/cai-dat"] as const;
export const PRIVATE_API_PREFIXES = ["/api/du-an"] as const;

const MAX_NEXT_LENGTH = 512;
const PLACEHOLDER_ORIGIN = "https://phimai.invalid";
const UNSAFE_CHARS = /[\u0000-\u001f\u007f\\]/;

function matchesPrefix(pathname: string, prefixes: readonly string[]): boolean {
  return prefixes.some((prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`));
}

export function isPrivatePath(pathname: string): boolean {
  return matchesPrefix(pathname, PRIVATE_PREFIXES);
}

export function isPrivateApiPath(pathname: string): boolean {
  return matchesPrefix(pathname, PRIVATE_API_PREFIXES);
}

export function safeNextPath(raw: unknown): string {
  if (typeof raw !== "string" || raw.length === 0 || raw.length > MAX_NEXT_LENGTH) {
    return DEFAULT_AFTER_LOGIN;
  }
  if (!raw.startsWith("/") || raw.startsWith("//") || UNSAFE_CHARS.test(raw)) {
    return DEFAULT_AFTER_LOGIN;
  }
  let url: URL;
  try {
    url = new URL(raw, PLACEHOLDER_ORIGIN);
  } catch {
    return DEFAULT_AFTER_LOGIN;
  }
  if (url.origin !== PLACEHOLDER_ORIGIN || !isPrivatePath(url.pathname)) {
    return DEFAULT_AFTER_LOGIN;
  }
  return `${url.pathname}${url.search}`;
}

export function loginHref(nextPath?: string): string {
  if (!nextPath) return LOGIN_PATH;
  const safe = safeNextPath(nextPath);
  return `${LOGIN_PATH}?${new URLSearchParams({ [NEXT_PARAM]: safe }).toString()}`;
}
