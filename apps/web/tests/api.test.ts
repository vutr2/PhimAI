import { describe, expect, it } from "vitest";
import { fetchAccount, fetchApiStatus } from "../lib/api";

const jsonResponse = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

describe("fetchApiStatus", () => {
  it("reports unconfigured without a base URL", async () => {
    expect(await fetchApiStatus(undefined)).toEqual({ kind: "unconfigured" });
  });

  it("parses a ready response and requests /readyz without caching", async () => {
    let seen: { url: string; cache?: RequestCache } | undefined;
    const body = { status: "ready", checks: { postgres: "ok", redis_cache: "ok", redis_broker: "ok" } };
    const status = await fetchApiStatus("http://api.internal:8000", async (url, init) => {
      seen = { url: url.toString(), cache: init.cache };
      return jsonResponse(200, body);
    });
    expect(seen).toEqual({ url: "http://api.internal:8000/readyz", cache: "no-store" });
    expect(status).toEqual({ kind: "ready", readiness: body });
  });

  it("reports not_ready on 503 with a valid body", async () => {
    const body = { status: "not_ready", checks: { postgres: "unavailable" } };
    const status = await fetchApiStatus("http://api", async () => jsonResponse(503, body));
    expect(status.kind).toBe("not_ready");
  });

  it("treats network errors, unexpected statuses and malformed bodies as unreachable", async () => {
    const failing = async (): Promise<Response> => {
      throw new TypeError("fetch failed");
    };
    expect(await fetchApiStatus("http://api", failing)).toEqual({ kind: "unreachable" });
    expect(await fetchApiStatus("http://api", async () => jsonResponse(500, {}))).toEqual({
      kind: "unreachable",
    });
    expect(
      await fetchApiStatus("http://api", async () => jsonResponse(200, { status: "ready", checks: { x: "<script>" } })),
    ).toEqual({ kind: "unreachable" });
  });
});

describe("fetchAccount", () => {
  const account = {
    user_id: "0b9f8a52-6a64-4a52-9d3c-6f7f4b1d2e3a",
    identity_provider: "descope",
    status: "active",
    created_at: "2026-12-11T08:00:00Z",
  };

  it("reports unconfigured without a base URL and never calls fetch", async () => {
    const result = await fetchAccount(undefined, "tok", async () => {
      throw new Error("must not be called");
    });
    expect(result).toEqual({ kind: "unconfigured" });
  });

  it("sends the session as a bearer token to /v1/me, uncached, without following redirects", async () => {
    let seen: { url: string; init: RequestInit } | undefined;
    const result = await fetchAccount("http://api.internal:8000", "eyJ.a.b", async (url, init) => {
      seen = { url: url.toString(), init };
      return jsonResponse(200, account);
    });
    expect(result).toEqual({ kind: "ok", account });
    expect(seen?.url).toBe("http://api.internal:8000/v1/me");
    expect(seen?.init.cache).toBe("no-store");
    expect(seen?.init.redirect).toBe("error");
    expect((seen?.init.headers as Record<string, string>).Authorization).toBe("Bearer eyJ.a.b");
  });

  it.each([
    [401, "unauthenticated"],
    [403, "forbidden"],
    [503, "unavailable"],
    [500, "unavailable"],
    [302, "unavailable"],
  ])("maps HTTP %i to %s", async (status, kind) => {
    const result = await fetchAccount("http://api", "tok", async () => jsonResponse(status, {}));
    expect(result).toEqual({ kind });
  });

  it("treats network errors and malformed bodies as unavailable", async () => {
    const failing = async (): Promise<Response> => {
      throw new TypeError("fetch failed");
    };
    expect(await fetchAccount("http://api", "tok", failing)).toEqual({ kind: "unavailable" });
    for (const body of [
      { ...account, user_id: "not-a-uuid" },
      { ...account, identity_provider: "google" },
      { ...account, created_at: "yesterday" },
      null,
    ]) {
      expect(await fetchAccount("http://api", "tok", async () => jsonResponse(200, body))).toEqual({
        kind: "unavailable",
      });
    }
  });

  it("refuses tokens that could inject headers or are oversized, without calling the API", async () => {
    const neverCalled = async (): Promise<Response> => {
      throw new Error("must not be called");
    };
    for (const token of ["", "a\r\nX-Evil: 1", "a b", "x".repeat(8193)]) {
      expect(await fetchAccount("http://api", token, neverCalled)).toEqual({
        kind: "unauthenticated",
      });
    }
  });
});
