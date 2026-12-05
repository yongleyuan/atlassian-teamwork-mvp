import { afterEach, describe, expect, it, vi } from "vitest";

import { api, ApiError, qs, readCookie } from "@/lib/api";

function mockFetch(status: number, body: unknown) {
  const fn = vi.fn().mockResolvedValue(
    new Response(typeof body === "string" ? body : JSON.stringify(body), { status, statusText: "X" }),
  );
  vi.stubGlobal("fetch", fn);
  return fn;
}

afterEach(() => {
  vi.unstubAllGlobals();
  document.cookie = "tg_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT";
});

describe("readCookie", () => {
  it("finds a cookie among others and decodes it", () => {
    expect(readCookie("tg_csrf", "a=1; tg_csrf=abc%3D; b=2")).toBe("abc=");
    expect(readCookie("missing", "a=1")).toBeNull();
  });
});

describe("api()", () => {
  it("GET sends no CSRF header and parses JSON", async () => {
    document.cookie = "tg_csrf=tok";
    const fetch = mockFetch(200, { ok: true });
    expect(await api("/api/x")).toEqual({ ok: true });
    const [, init] = fetch.mock.calls[0];
    expect(init.method).toBe("GET");
    expect(init.headers["X-CSRF-Token"]).toBeUndefined();
    expect(init.credentials).toBe("same-origin");
  });

  it("POST with json echoes the CSRF cookie", async () => {
    document.cookie = "tg_csrf=tok123";
    const fetch = mockFetch(200, {});
    await api("/api/y", { json: { a: 1 } });
    const [, init] = fetch.mock.calls[0];
    expect(init.method).toBe("POST");
    expect(init.headers["X-CSRF-Token"]).toBe("tok123");
    expect(init.headers["Content-Type"]).toBe("application/json");
    expect(init.body).toBe('{"a":1}');
  });

  it("form uploads do not set Content-Type (browser adds the boundary)", async () => {
    const fetch = mockFetch(202, {});
    await api("/api/up", { form: new FormData() });
    expect(fetch.mock.calls[0][1].headers["Content-Type"]).toBeUndefined();
  });

  it("raises ApiError with server detail", async () => {
    mockFetch(409, { detail: "An account with this e-mail already exists." });
    await expect(api("/api/z", { json: {} })).rejects.toMatchObject({ status: 409, detail: "An account with this e-mail already exists." });
  });

  it("raises ApiError for non-JSON errors", async () => {
    mockFetch(502, "Bad gateway");
    const err = (await api("/api/z").catch((e: unknown) => e)) as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(502);
  });

  it("stringifies structured validation details", async () => {
    mockFetch(422, { detail: [{ loc: ["body", "q"], msg: "required" }] });
    const err = (await api("/api/z").catch((e: unknown) => e)) as ApiError;
    expect(err.detail).toContain("required");
  });
});

describe("qs()", () => {
  it("drops empty values and encodes", () => {
    expect(qs({ q: "a b", type: "", n: 0, x: null })).toBe("?q=a+b&n=0");
    expect(qs({})).toBe("");
  });
});
