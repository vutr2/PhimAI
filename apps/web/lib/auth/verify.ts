// Descope session-token verification for the web server (proxy, server components, actions).
//
// Uses the SDK's validateSession, NOT validateJwt: validateJwt (which the SDK's own session()
// helper and authMiddleware use) checks signature, expiry and issuer but accepts any Descope JWT,
// including a refresh token placed in the session cookie. validateSession also requires the token
// to be a session token. Keys come from the project's public key endpoint and are cached by the SDK.
//
// The web server only uses this to gate pages. The API (FastAPI, P01 backend) verifies the same
// token again before touching data; the browser's word is never the authority.
import { createSdk } from "@descope/nextjs-sdk/server";

export interface SessionClaims {
  userId: string;
}

export type SessionVerifier = (jwt: string | undefined) => Promise<SessionClaims | null>;

const MAX_JWT_LENGTH = 8192;
const SUBJECT = /^[A-Za-z0-9_-]{1,128}$/;

export interface VerifierOptions {
  // Tests only: a JWK (JSON string) used instead of fetching the project's keys.
  publicKey?: string;
}

export function createSessionVerifier(
  projectId: string,
  options: VerifierOptions = {},
): SessionVerifier {
  const sdk = createSdk({
    projectId,
    ...(options.publicKey ? { publicKey: options.publicKey } : {}),
  });
  return async (jwt) => {
    if (!jwt || jwt.length > MAX_JWT_LENGTH) return null;
    try {
      const info = await sdk.validateSession(jwt);
      const subject = info.token.sub;
      // `sub` is the stable Descope user ID; email is never used as identity.
      if (typeof subject !== "string" || !SUBJECT.test(subject)) return null;
      return { userId: subject };
    } catch {
      // Expired, tampered, wrong project, wrong token type or keys unavailable: all mean "no
      // session". Failing closed is correct here; details are not shown to the visitor.
      return null;
    }
  };
}

const verifiers = new Map<string, SessionVerifier>();

export function sessionVerifierFor(projectId: string): SessionVerifier {
  let verifier = verifiers.get(projectId);
  if (!verifier) {
    verifier = createSessionVerifier(projectId);
    verifiers.set(projectId, verifier);
  }
  return verifier;
}

// Cookie the Descope browser SDK writes the session token to (AuthProvider sessionTokenViaCookie).
export const SESSION_COOKIE = "DS";
