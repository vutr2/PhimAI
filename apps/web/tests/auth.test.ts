import { exportJWK, generateKeyPair, SignJWT, type CryptoKey, type JWK } from "jose";
import { beforeAll, describe, expect, it } from "vitest";

import { decideAccess } from "@/lib/auth/access";
import {
  DEFAULT_FLOW_ID,
  DEFAULT_PROFILE_WIDGET_ID,
  resolveAuthConfig,
  type AuthConfig,
} from "@/lib/auth/config";
import { isPrivateApiPath, isPrivatePath, loginHref, safeNextPath } from "@/lib/auth/redirect";
import { createSessionVerifier, type SessionVerifier } from "@/lib/auth/verify";

const PROJECT_ID = "P2TestProjectId000000000000";

describe("resolveAuthConfig", () => {
  it("uses Descope whenever a valid project ID is configured, in every environment", () => {
    for (const env of ["local", "test", "staging", "production", undefined]) {
      expect(resolveAuthConfig({ PHIMAI_ENV: env, NEXT_PUBLIC_DESCOPE_PROJECT_ID: PROJECT_ID })).toEqual(
        {
          mode: "descope",
          projectId: PROJECT_ID,
          flowId: DEFAULT_FLOW_ID,
          profileWidgetId: DEFAULT_PROFILE_WIDGET_ID,
        },
      );
    }
  });

  it("allows the test identity only in local and test without Descope", () => {
    expect(resolveAuthConfig({ PHIMAI_ENV: "local" })).toEqual({ mode: "test" });
    expect(resolveAuthConfig({ PHIMAI_ENV: "test" })).toEqual({ mode: "test" });
    for (const env of ["production", "staging", "", undefined, "LOCAL", "local "]) {
      expect(resolveAuthConfig({ PHIMAI_ENV: env }).mode).toBe("disabled");
    }
  });

  it("fails closed on a malformed project or flow ID instead of falling back to the test identity", () => {
    expect(
      resolveAuthConfig({ PHIMAI_ENV: "local", NEXT_PUBLIC_DESCOPE_PROJECT_ID: "bad id!" }),
    ).toEqual({ mode: "disabled", reason: "invalid_project_id" });
    expect(
      resolveAuthConfig({
        PHIMAI_ENV: "local",
        NEXT_PUBLIC_DESCOPE_PROJECT_ID: PROJECT_ID,
        NEXT_PUBLIC_DESCOPE_FLOW_ID: "../evil",
      }),
    ).toEqual({ mode: "disabled", reason: "invalid_flow_id" });
    expect(
      resolveAuthConfig({
        PHIMAI_ENV: "local",
        NEXT_PUBLIC_DESCOPE_PROJECT_ID: PROJECT_ID,
        NEXT_PUBLIC_DESCOPE_PROFILE_WIDGET_ID: "widget\" onload=\"x",
      }),
    ).toEqual({ mode: "disabled", reason: "invalid_widget_id" });
  });

  it("accepts a custom flow ID", () => {
    expect(
      resolveAuthConfig({ NEXT_PUBLIC_DESCOPE_PROJECT_ID: PROJECT_ID, NEXT_PUBLIC_DESCOPE_FLOW_ID: "sign-in" }),
    ).toMatchObject({ mode: "descope", flowId: "sign-in" });
  });

  it("uses the owner's profile widget by default and accepts an override", () => {
    expect(DEFAULT_PROFILE_WIDGET_ID).toBe("user-profile-widget");
    expect(
      resolveAuthConfig({
        NEXT_PUBLIC_DESCOPE_PROJECT_ID: PROJECT_ID,
        NEXT_PUBLIC_DESCOPE_PROFILE_WIDGET_ID: "profile-v2",
      }),
    ).toMatchObject({ mode: "descope", profileWidgetId: "profile-v2" });
  });
});

describe("safeNextPath (open-redirect protection)", () => {
  it.each([
    ["/studio", "/studio"],
    ["/du-an/du-an-banh-mi/ket-qua?ban=v1", "/du-an/du-an-banh-mi/ket-qua?ban=v1"],
    ["/credit", "/credit"],
    ["/cai-dat", "/cai-dat"],
  ])("keeps private same-origin path %s", (input, expected) => {
    expect(safeNextPath(input)).toBe(expected);
  });

  it.each([
    "//evil.example/studio",
    "https://evil.example/studio",
    "/\\evil.example",
    "/studio\n/x",
    "javascript:alert(1)",
    "/",
    "/dang-nhap",
    "/studiox",
    "/api/du-an/x/su-kien",
    "",
    "x".repeat(600),
  ])("rejects %s", (input) => {
    expect(safeNextPath(input)).toBe("/studio");
  });

  it("rejects non-string values", () => {
    expect(safeNextPath(undefined)).toBe("/studio");
    expect(safeNextPath(["/credit", "/studio"])).toBe("/studio");
  });

  it("builds an encoded login link", () => {
    expect(loginHref("/du-an/a/ket-qua?ban=v1")).toBe(
      "/dang-nhap?tiep=%2Fdu-an%2Fa%2Fket-qua%3Fban%3Dv1",
    );
    expect(loginHref("https://evil.example")).toBe("/dang-nhap?tiep=%2Fstudio");
  });

  it("classifies private paths by whole segments", () => {
    expect(isPrivatePath("/studio/tao-moi")).toBe(true);
    expect(isPrivatePath("/studio-x")).toBe(false);
    expect(isPrivateApiPath("/api/du-an/a/su-kien")).toBe(true);
    expect(isPrivateApiPath("/api/khac")).toBe(false);
  });
});

describe("decideAccess", () => {
  const descope: AuthConfig = {
    mode: "descope",
    projectId: PROJECT_ID,
    flowId: DEFAULT_FLOW_ID,
    profileWidgetId: DEFAULT_PROFILE_WIDGET_ID,
  };
  const disabled: AuthConfig = { mode: "disabled", reason: "not_configured" };

  it("allows a valid session and the local test identity", () => {
    expect(decideAccess(descope, true, "/studio", "")).toEqual({ kind: "allow" });
    expect(decideAccess({ mode: "test" }, false, "/studio", "")).toEqual({ kind: "allow" });
  });

  it("sends pages to sign-in with the return path, and API calls get 401", () => {
    expect(decideAccess(descope, false, "/du-an/a/bao-gia", "?x=1")).toEqual({
      kind: "login",
      location: "/dang-nhap?tiep=%2Fdu-an%2Fa%2Fbao-gia%3Fx%3D1",
    });
    expect(decideAccess(descope, false, "/api/du-an/a/su-kien", "")).toEqual({
      kind: "unauthorized",
    });
  });

  it("refuses everything when authentication is not configured", () => {
    expect(decideAccess(disabled, true, "/studio", "").kind).toBe("login");
    expect(decideAccess(disabled, true, "/api/du-an/a/su-kien", "").kind).toBe("unauthorized");
  });
});

// Real SDK validation (validateSession) against tokens signed with a local test key.
describe("createSessionVerifier", () => {
  let privateKey: CryptoKey;
  let otherKey: CryptoKey;
  let verify: SessionVerifier;
  const now = () => Math.floor(Date.now() / 1000);

  beforeAll(async () => {
    const pair = await generateKeyPair("RS256", { extractable: true });
    privateKey = pair.privateKey;
    otherKey = (await generateKeyPair("RS256")).privateKey;
    const jwk: JWK = { ...(await exportJWK(pair.publicKey)), kid: "test-key", alg: "RS256", use: "sig" };
    verify = createSessionVerifier(PROJECT_ID, { publicKey: JSON.stringify(jwk) });
  });

  async function token(
    claims: Record<string, unknown>,
    options: { key?: CryptoKey; exp?: number; kid?: string } = {},
  ): Promise<string> {
    return new SignJWT({ drn: "DS", ...claims })
      .setProtectedHeader({ alg: "RS256", kid: options.kid ?? "test-key" })
      .setIssuedAt()
      .setExpirationTime(options.exp ?? now() + 600)
      .sign(options.key ?? privateKey);
  }

  it("accepts a valid session token and returns the Descope subject", async () => {
    await expect(verify(await token({ sub: "U2abcDEF123", iss: PROJECT_ID }))).resolves.toEqual({
      userId: "U2abcDEF123",
    });
  });

  it("accepts the full-URL issuer form for the same project", async () => {
    const jwt = await token({ sub: "U2abc", iss: `https://api.descope.com/${PROJECT_ID}` });
    await expect(verify(jwt)).resolves.toEqual({ userId: "U2abc" });
  });

  it("rejects an expired token", async () => {
    const jwt = await token({ sub: "U2abc", iss: PROJECT_ID }, { exp: now() - 60 });
    await expect(verify(jwt)).resolves.toBeNull();
  });

  it("rejects a token signed with another key or a tampered payload", async () => {
    await expect(verify(await token({ sub: "U2abc", iss: PROJECT_ID }, { key: otherKey }))).resolves.toBeNull();
    const [header, , signature] = (await token({ sub: "U2abc", iss: PROJECT_ID })).split(".");
    const forged = Buffer.from(JSON.stringify({ sub: "U2attacker", iss: PROJECT_ID, drn: "DS", exp: now() + 600 }))
      .toString("base64url");
    await expect(verify(`${header}.${forged}.${signature}`)).resolves.toBeNull();
  });

  it("rejects a token from another Descope project", async () => {
    await expect(verify(await token({ sub: "U2abc", iss: "P2SomeOtherProject00000000" }))).resolves.toBeNull();
  });

  it("rejects a refresh token presented as the session token", async () => {
    await expect(verify(await token({ sub: "U2abc", iss: PROJECT_ID, drn: "DSR" }))).resolves.toBeNull();
  });

  it("rejects missing or malformed subjects, unknown key IDs and garbage", async () => {
    await expect(verify(await token({ iss: PROJECT_ID }))).resolves.toBeNull();
    await expect(verify(await token({ sub: "a b", iss: PROJECT_ID }))).resolves.toBeNull();
    await expect(verify(await token({ sub: "U2abc", iss: PROJECT_ID }, { kid: "unknown" }))).resolves.toBeNull();
    await expect(verify("not-a-jwt")).resolves.toBeNull();
    await expect(verify(undefined)).resolves.toBeNull();
    await expect(verify("x".repeat(9000))).resolves.toBeNull();
  });
});
