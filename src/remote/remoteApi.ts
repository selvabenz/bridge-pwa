/** The phone app's client for the desktop it is served from (#1).
 *
 *  Same origin as the desktop's remote-control server, so every path is
 *  relative. Pairing trades a code shown on the desktop for a device token,
 *  kept in this browser's storage for this desktop only. Every other call is
 *  the engine's own envelope over POST /api/rpc, limited by the desktop to
 *  remote_control.ALLOWED_METHODS. */
import type { CollectionQaSnapshot } from "../lib/types/collectionQa";
import type { ProofreadingPreflight, ProofreadingSnapshot } from "../lib/types/proofreading";

export interface RemoteState {
  computer: string;
  bridgeVersion: string;
  user: string;
  project: {
    bookId: string;
    bookName: string;
    chapters: string[];
    books: { bookId: string; bookName: string }[];
  } | null;
  /** Where the desktop is, "MAT 5:3", or "". */
  reference: string;
  /** A "go to" from a phone the desktop has not followed yet. */
  pendingNavigation: { reference: string; requestId: string } | null;
}

export interface Paired {
  token: string;
  deviceId: string;
  name: string;
  computer: string;
}

/** The desktop refused or the phone is not paired: `status` 401 means pair again. */
export class RemoteApiError extends Error {
  constructor(message: string, readonly status = 0, readonly code = "") {
    super(message);
  }
}

const TOKEN_KEY = "bridge.remote.token.v1";

export function storedToken(): string {
  try {
    return localStorage.getItem(TOKEN_KEY) ?? "";
  } catch {
    return "";
  }
}

export function storeToken(token: string): void {
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token);
    else localStorage.removeItem(TOKEN_KEY);
  } catch {
    // Private browsing: the pairing lasts for this page only.
  }
}

let sessionToken = "";

function token(): string {
  return sessionToken || storedToken();
}

async function readError(response: Response): Promise<string> {
  try {
    const body = await response.json();
    if (typeof body?.error === "string") return body.error;
    if (typeof body?.detail === "string") return body.detail;
  } catch {
    // not JSON
  }
  return `The computer answered ${response.status}.`;
}

export async function pair(code: string, name: string, fetcher: typeof fetch = fetch): Promise<Paired> {
  const response = await fetcher("api/pair", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code: code.trim(), name: name.trim() }),
  });
  if (!response.ok) throw new RemoteApiError(await readError(response), response.status);
  const paired = (await response.json()) as Paired;
  sessionToken = paired.token;
  storeToken(paired.token);
  return paired;
}

export function forget(): void {
  sessionToken = "";
  storeToken("");
}

export function paired(): boolean {
  return Boolean(token());
}

export async function rpc<T>(method: string, params: Record<string, unknown> = {},
                             fetcher: typeof fetch = fetch): Promise<T> {
  let response: Response;
  try {
    response = await fetcher("api/rpc", {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token()}` },
      body: JSON.stringify({ method, params }),
      cache: "no-store",
    });
  } catch {
    throw new RemoteApiError("The computer cannot be reached. Is Bridge open there, with remote control on?");
  }
  if (!response.ok) throw new RemoteApiError(await readError(response), response.status);
  const envelope = await response.json();
  if (!envelope?.success) {
    throw new RemoteApiError(envelope?.error?.message ?? "The computer refused.", 200, envelope?.error?.code ?? "");
  }
  return envelope.result as T;
}

export const remoteApi = {
  state: () => rpc<RemoteState>("remote.state"),
  navigate: (reference: string) => rpc<RemoteState>("remote.navigate", { reference }),
  collectionStatus: () => rpc<CollectionQaSnapshot>("collection.qaStatus", { jobId: "" }),
  collectionStart: () => rpc<CollectionQaSnapshot>("collection.runChecks", { force: false }),
  collectionPause: (paused: boolean) => rpc<CollectionQaSnapshot>("collection.pauseChecks", { paused }),
  collectionCancel: () => rpc<CollectionQaSnapshot>("collection.cancelChecks"),
  proofreadingStatus: () => rpc<ProofreadingSnapshot>("proofreading.status", { jobId: "" }),
  proofreadingPreflight: () => rpc<ProofreadingPreflight>("proofreading.preflight"),
  proofreadingStart: () => rpc<ProofreadingSnapshot>("proofreading.start", { books: null, force: false }),
  proofreadingPause: (paused: boolean) => rpc<ProofreadingSnapshot>("proofreading.pause", { paused }),
  proofreadingCancel: () => rpc<ProofreadingSnapshot>("proofreading.cancel"),
};

export const ACTIVE_STATES = new Set(["queued", "running", "cancelling"]);

/** What a proofreading run of every book would cost, from the preflight:
 *  the supported books only (an unsupported book cannot be read). */
export function proofreadingCost(preflight: ProofreadingPreflight): { books: number; usd: number; requests: number } {
  const readable = preflight.books.filter((book) => book.supported);
  return {
    books: readable.length,
    usd: readable.reduce((sum, book) => sum + (book.estimate?.estimatedCostUSD ?? 0), 0),
    requests: readable.reduce((sum, book) => sum + (book.estimate?.requests ?? 0), 0),
  };
}

/** Why a proofreading run cannot start, in words, or "". */
export function proofreadingBlocked(preflight: ProofreadingPreflight): string {
  if (preflight.running) return "A proofreading run is already going.";
  if (preflight.checkRunning) return "Wait for the running check to finish.";
  if (!preflight.aiReady) return preflight.haltReason || "Set up an AI provider on the computer first.";
  if (preflight.reference?.error) return preflight.reference.error;
  if (preflight.reference?.origin === "none") return "Choose a reference Bible for proofreading on the computer first.";
  return "";
}

/** "MAT 5:3" from a book id, chapter and verse; "" when incomplete. */
export function referenceFor(bookId: string, chapter: string, verse: string): string {
  const c = chapter.trim();
  const v = verse.trim() || "1";
  if (!bookId || !/^\d+$/.test(c) || !/^\d+[a-z]?$/i.test(v)) return "";
  return `${bookId.toUpperCase()} ${Number(c)}:${v}`;
}
