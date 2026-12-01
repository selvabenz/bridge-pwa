import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  RemoteApiError, forget, pair, paired, proofreadingBlocked, proofreadingCost, referenceFor, rpc, storedToken,
} from "../remoteApi";
import type { ProofreadingPreflight } from "../../lib/types/proofreading";

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function preflight(overrides: Partial<ProofreadingPreflight> = {}): ProofreadingPreflight {
  const estimate = (usd: number, requests: number) => ({
    requests, inputTokens: 0, outputTokens: 0, cachedInputTokens: 0, estimatedCostUSD: usd,
  });
  return {
    aiReady: true, planUsage: false, model: "m", haltReason: "",
    reference: { path: "x", label: "ESV", origin: "proofreading", kind: "", files: "", error: "" },
    language: { code: "ta", label: "Tamil" }, profile: { name: "", code: "", status: "" },
    toolkit: { name: "", fingerprint: "", pipeline: 1 }, paratextLinked: false,
    books: [
      { bookId: "RUT", bookName: "Ruth", path: "", supported: true, estimate: estimate(0.5, 4), previous: null },
      { bookId: "XXA", bookName: "Extra", path: "", supported: false, estimate: estimate(9, 9), previous: null },
      { bookId: "JON", bookName: "Jonah", path: "", supported: true, estimate: estimate(0.25, 2), previous: null },
    ],
    running: false, checkRunning: false,
    ...overrides,
  };
}

describe("the phone app's client (#1)", () => {
  beforeEach(() => forget());

  it("pairs, keeps the token, and sends it on every call", async () => {
    const fetcher = vi.fn()
      .mockResolvedValueOnce(json(200, { token: "tok-1", deviceId: "d", name: "p", computer: "PC" }))
      .mockResolvedValueOnce(json(200, { id: "r", success: true, result: { pong: true } }));
    await pair(" 123456 ", "My phone", fetcher as unknown as typeof fetch);
    expect(JSON.parse(fetcher.mock.calls[0][1].body)).toEqual({ code: "123456", name: "My phone" });
    expect(paired()).toBe(true);
    expect(storedToken()).toBe("tok-1");
    expect(await rpc("ping", {}, fetcher as unknown as typeof fetch)).toEqual({ pong: true });
    expect(fetcher.mock.calls[1][1].headers.Authorization).toBe("Bearer tok-1");
    forget();
    expect(paired()).toBe(false);
  });

  it("reports a wrong code and a refusal in the desktop's own words", async () => {
    const wrong = vi.fn().mockResolvedValue(json(403, { error: "Wrong code. 4 tries left." }));
    await expect(pair("000000", "p", wrong as unknown as typeof fetch)).rejects.toThrow("4 tries left");
    const refused = vi.fn().mockResolvedValue(json(200, {
      id: "r", success: false, error: { code: "forbidden", message: "'verse.edit' cannot be done from a phone." },
    }));
    await expect(rpc("verse.edit", {}, refused as unknown as typeof fetch)).rejects.toMatchObject({
      code: "forbidden", message: "'verse.edit' cannot be done from a phone.",
    });
  });

  it("tells an unpaired phone from an unreachable computer", async () => {
    const gone = vi.fn().mockResolvedValue(json(401, { error: "This phone is not paired, or was removed. Pair it again." }));
    const error = await rpc<never>("ping", {}, gone as unknown as typeof fetch).catch((e: RemoteApiError) => e);
    expect(error).toBeInstanceOf(RemoteApiError);
    expect(error.status).toBe(401);
    const offline = vi.fn().mockRejectedValue(new TypeError("Failed to fetch"));
    const unreachable = await rpc<never>("ping", {}, offline as unknown as typeof fetch).catch((e: RemoteApiError) => e);
    expect(unreachable.status).toBe(0);
    expect(unreachable.message).toMatch(/cannot be reached/);
  });

  it("costs a proofreading run on the readable books only", () => {
    expect(proofreadingCost(preflight())).toEqual({ books: 2, usd: 0.75, requests: 6 });
  });

  it("says why a proofreading run cannot start", () => {
    expect(proofreadingBlocked(preflight())).toBe("");
    expect(proofreadingBlocked(preflight({ aiReady: false }))).toMatch(/AI provider/);
    expect(proofreadingBlocked(preflight({ checkRunning: true }))).toMatch(/check/);
    expect(proofreadingBlocked(preflight({
      reference: { path: "", label: "", origin: "none", kind: "", files: "", error: "" },
    }))).toMatch(/reference Bible/);
  });

  it("builds a reference the desktop's navigation accepts", () => {
    expect(referenceFor("rut", "03", "")).toBe("RUT 3:1");
    expect(referenceFor("RUT", "1", "5a")).toBe("RUT 1:5a");
    expect(referenceFor("RUT", "", "1")).toBe("");
    expect(referenceFor("RUT", "1", "x")).toBe("");
  });
});
