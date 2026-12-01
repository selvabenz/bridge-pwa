<script lang="ts">
  /** The phone app (#1, DECISIONS 2026-12-02): watch and drive the Bridge open
   *  on a desktop. Pair once with a code shown there; then see where it is,
   *  follow Collection QA and proofreading, start, pause or stop them, and
   *  send the desktop to a verse. Nothing here edits text or records a
   *  decision: the desktop allows a phone nothing else. */
  import { onDestroy, onMount } from "svelte";
  import type { CollectionQaSnapshot } from "../lib/types/collectionQa";
  import type { ProofreadingPreflight, ProofreadingSnapshot } from "../lib/types/proofreading";
  import {
    ACTIVE_STATES, RemoteApiError, forget, pair, paired, proofreadingBlocked, proofreadingCost,
    referenceFor, remoteApi, type RemoteState,
  } from "./remoteApi";

  const FAST_MS = 2000;
  const SLOW_MS = 6000;

  let isPaired = paired();
  let state: RemoteState | null = null;
  let collection: CollectionQaSnapshot | null = null;
  let proof: ProofreadingSnapshot | null = null;
  let error = "";
  let notice = "";
  let busy = false;
  let reachable = true;
  let timer: ReturnType<typeof setTimeout> | null = null;

  // Pairing
  let code = "";
  let deviceName = guessName();

  // Go to
  let goBook = "";
  let goChapter = "";
  let goVerse = "";

  // Confirmations
  let confirming: "" | "collection" | "proofreading" = "";
  let preflight: ProofreadingPreflight | null = null;

  $: collectionActive = !!collection && ACTIVE_STATES.has(collection.state);
  $: proofActive = !!proof && ACTIVE_STATES.has(proof.state);
  $: anyActive = collectionActive || proofActive;
  $: if (state?.project && !goBook) goBook = state.project.bookId;
  $: chapters = state?.project && goBook === state.project.bookId ? state.project.chapters : [];
  $: goReference = referenceFor(goBook, goChapter, goVerse);

  onMount(() => {
    document.addEventListener("visibilitychange", onVisibility);
    if (isPaired) void refresh();
  });
  onDestroy(() => {
    document.removeEventListener("visibilitychange", onVisibility);
    if (timer) clearTimeout(timer);
  });

  function guessName(): string {
    const agent = typeof navigator !== "undefined" ? navigator.userAgent : "";
    if (/iPhone/.test(agent)) return "iPhone";
    if (/iPad/.test(agent)) return "iPad";
    if (/Android/.test(agent)) return "Android phone";
    return "Phone";
  }

  function onVisibility(): void {
    if (document.visibilityState === "visible" && isPaired) void refresh();
  }

  function schedule(): void {
    if (timer) clearTimeout(timer);
    // No polling while the page is hidden: the phone's battery, and the
    // desktop's single dispatcher line.
    if (!isPaired || document.visibilityState === "hidden") { timer = null; return; }
    timer = setTimeout(() => void refresh(), anyActive ? FAST_MS : SLOW_MS);
  }

  async function refresh(): Promise<void> {
    try {
      const [nextState, nextCollection, nextProof] = await Promise.all([
        remoteApi.state(),
        remoteApi.collectionStatus().catch(() => null),
        remoteApi.proofreadingStatus().catch(() => null),
      ]);
      state = nextState;
      collection = nextState.project ? nextCollection : null;
      proof = nextState.project ? nextProof : null;
      reachable = true;
      if (error && !busy) error = "";
    } catch (value) {
      handle(value);
    } finally {
      schedule();
    }
  }

  function handle(value: unknown): void {
    if (value instanceof RemoteApiError && value.status === 401) {
      forget();
      isPaired = false;
      state = null;
      error = value.message;
      return;
    }
    if (value instanceof RemoteApiError && value.status === 0) reachable = false;
    error = value instanceof Error ? value.message : String(value);
  }

  async function doPair(): Promise<void> {
    busy = true;
    error = "";
    try {
      const result = await pair(code, deviceName);
      isPaired = true;
      code = "";
      notice = `Paired with ${result.computer}.`;
      await refresh();
    } catch (value) {
      error = value instanceof Error ? value.message : String(value);
    } finally {
      busy = false;
    }
  }

  async function act(label: string, action: () => Promise<unknown>): Promise<void> {
    busy = true;
    error = "";
    notice = "";
    try {
      await action();
      notice = label;
      await refresh();
    } catch (value) {
      handle(value);
    } finally {
      busy = false;
    }
  }

  async function goTo(): Promise<void> {
    if (!goReference) return;
    await act(`Sent ${goReference} to the computer.`, () => remoteApi.navigate(goReference));
  }

  async function askProofreading(): Promise<void> {
    busy = true;
    error = "";
    try {
      preflight = await remoteApi.proofreadingPreflight();
      confirming = "proofreading";
    } catch (value) {
      handle(value);
    } finally {
      busy = false;
    }
  }

  function startConfirmed(): void {
    const which = confirming;
    confirming = "";
    if (which === "collection") void act("Collection QA started.", () => remoteApi.collectionStart());
    if (which === "proofreading") void act("Proofreading started.", () => remoteApi.proofreadingStart());
  }

  function signOut(): void {
    forget();
    isPaired = false;
    state = null;
    if (timer) clearTimeout(timer);
  }

  function duration(seconds: number | null | undefined): string {
    if (seconds === null || seconds === undefined) return "—";
    if (seconds < 60) return `${Math.round(seconds)} s`;
    const minutes = Math.floor(seconds / 60);
    return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
  }

  function stateLabel(value: string, paused: boolean): string {
    if (paused && ACTIVE_STATES.has(value)) return "Paused";
    return ({
      idle: "Not running", queued: "Starting", running: "Running", cancelling: "Stopping",
      succeeded: "Finished", failed: "Failed", cancelled: "Stopped",
    } as Record<string, string>)[value] ?? value;
  }

  function money(usd: number): string {
    return usd < 0.01 ? "under $0.01" : `about $${usd.toFixed(2)}`;
  }
</script>

<main>
  <header>
    <div class="brand"><span class="mark" aria-hidden="true">⇄</span> Bridge remote</div>
    {#if isPaired && state}
      <div class="computer" class:offline={!reachable}>
        <span class="dot" aria-hidden="true"></span>{state.computer}
      </div>
    {/if}
  </header>

  {#if !isPaired}
    <section class="card">
      <h1>Pair with Bridge</h1>
      <p class="muted">On the computer, open Settings › Remote control and press <strong>Show a pairing code</strong>.</p>
      <form on:submit|preventDefault={doPair}>
        <label>Pairing code
          <input bind:value={code} inputmode="numeric" autocomplete="one-time-code" maxlength="6"
            placeholder="123456" required disabled={busy} />
        </label>
        <label>Name for this phone
          <input bind:value={deviceName} maxlength="60" required disabled={busy} />
        </label>
        <button class="primary" type="submit" disabled={busy || code.trim().length !== 6}>Pair</button>
      </form>
    </section>
    <details class="card">
      <summary>First time on this phone?</summary>
      <p class="muted">If the browser warned that this connection is not private, install Bridge's certificate for
        this computer so it trusts it, then reload. Check that its fingerprint matches the one in Settings ›
        Remote control on the computer.</p>
      <a class="button" href="ca.crt" download="bridge-remote-ca.crt">Install the certificate</a>
      <p class="muted small">iPhone: after installing the profile, switch it on under Settings › General › About ›
        Certificate Trust Settings. Android: Settings › Security › Encryption &amp; credentials › Install a
        certificate › CA certificate.</p>
    </details>
  {:else if !state}
    <section class="card"><p class="muted">{reachable ? "Connecting…" : "The computer cannot be reached."}</p></section>
  {:else}
    <section class="card">
      <h2>On the computer</h2>
      {#if state.project}
        <div class="big">{state.reference || state.project.bookName}</div>
        <div class="muted">{state.project.bookName}{state.user ? ` · ${state.user}` : ""}</div>
        {#if state.pendingNavigation}
          <div class="pending">Waiting for the computer to show {state.pendingNavigation.reference}…</div>
        {/if}
        <form class="goto" on:submit|preventDefault={goTo}>
          <select bind:value={goBook} aria-label="Book" disabled={busy}>
            {#each state.project.books as book (book.bookId)}
              <option value={book.bookId}>{book.bookName || book.bookId}</option>
            {/each}
          </select>
          {#if chapters.length > 0}
            <select bind:value={goChapter} aria-label="Chapter" disabled={busy}>
              <option value="" disabled>Ch.</option>
              {#each chapters as chapter}<option value={chapter}>{chapter}</option>{/each}
            </select>
          {:else}
            <input bind:value={goChapter} inputmode="numeric" placeholder="Ch." aria-label="Chapter" disabled={busy} />
          {/if}
          <input bind:value={goVerse} inputmode="numeric" placeholder="V." aria-label="Verse" disabled={busy} />
          <button class="primary" type="submit" disabled={busy || !goReference}>Go</button>
        </form>
      {:else}
        <p class="muted">No project is open on the computer.</p>
      {/if}
    </section>

    {#if state.project && collection}
      <section class="card">
        <h2>Collection QA</h2>
        <div class="status">
          <strong>{stateLabel(collection.state, collection.paused)}</strong>
          {#if collection.totalBooks}<span class="muted">{collection.completedBooks} of {collection.totalBooks} books</span>{/if}
        </div>
        {#if collectionActive}
          <div class="bar" role="progressbar" aria-valuenow={collection.percent} aria-valuemin="0" aria-valuemax="100">
            <span style="width: {Math.max(2, Math.min(100, collection.percent))}%"></span>
          </div>
          <div class="muted small">{collection.currentBook ?? ""} · {duration(collection.elapsedSeconds)} so far{collection.estimatedRemainingSeconds ? ` · about ${duration(collection.estimatedRemainingSeconds)} left` : ""}</div>
          <div class="actions">
            {#if collection.paused}
              <button on:click={() => act("Resumed.", () => remoteApi.collectionPause(false))} disabled={busy}>Resume</button>
            {:else}
              <button on:click={() => act("Paused.", () => remoteApi.collectionPause(true))} disabled={busy || collection.state === "cancelling"}>Pause</button>
            {/if}
            <button class="danger" on:click={() => act("Stopping.", () => remoteApi.collectionCancel())} disabled={busy || collection.state === "cancelling"}>Stop</button>
          </div>
        {:else}
          {#if collection.error}<p class="error small">{collection.error}</p>{/if}
          <div class="actions">
            <button class="primary" on:click={() => (confirming = "collection")} disabled={busy || proofActive}>Check every book</button>
          </div>
        {/if}
      </section>
    {/if}

    {#if state.project && proof}
      <section class="card">
        <h2>Proofreading</h2>
        <div class="status">
          <strong>{proof.halted ? "Halted" : stateLabel(proof.state, proof.paused)}</strong>
          {#if proof.totalBooks}<span class="muted">{proof.completedBooks} of {proof.totalBooks} books · {proof.findings} findings</span>{/if}
        </div>
        {#if proofActive}
          <div class="bar" role="progressbar" aria-valuenow={proof.percent} aria-valuemin="0" aria-valuemax="100">
            <span style="width: {Math.max(2, Math.min(100, proof.percent))}%"></span>
          </div>
          <div class="muted small">{proof.stage || proof.currentBook || ""} · {duration(proof.elapsedSeconds)} so far</div>
          <div class="actions">
            {#if proof.paused}
              <button on:click={() => act("Resumed.", () => remoteApi.proofreadingPause(false))} disabled={busy}>Resume</button>
            {:else}
              <button on:click={() => act("Paused.", () => remoteApi.proofreadingPause(true))} disabled={busy || proof.state === "cancelling"}>Pause</button>
            {/if}
            <button class="danger" on:click={() => act("Stopping.", () => remoteApi.proofreadingCancel())} disabled={busy || proof.state === "cancelling"}>Stop</button>
          </div>
        {:else}
          {#if proof.error}<p class="error small">{proof.error}</p>{/if}
          <div class="actions">
            <button class="primary" on:click={askProofreading} disabled={busy || collectionActive}>Proofread every book…</button>
          </div>
        {/if}
      </section>
    {/if}

    <button class="link" on:click={signOut}>Forget this computer</button>
  {/if}

  {#if notice}<p class="notice" role="status">{notice}</p>{/if}
  {#if error}<p class="error" role="alert">{error}</p>{/if}
</main>

{#if confirming}
  <div class="sheet-backdrop" on:click={() => (confirming = "")} role="presentation"></div>
  <div class="sheet" role="dialog" aria-modal="true" aria-labelledby="confirm-title">
    {#if confirming === "collection"}
      <h2 id="confirm-title">Check every book?</h2>
      <p>Runs the local checks, Greek Room and Language QA on each book of the open collection. Books unchanged since
        their last check are skipped. Bridge on the computer is read-only until it finishes or you stop it.</p>
      <div class="actions">
        <button on:click={() => (confirming = "")}>Cancel</button>
        <button class="primary" on:click={startConfirmed}>Start</button>
      </div>
    {:else if preflight}
      {@const blocked = proofreadingBlocked(preflight)}
      {@const cost = proofreadingCost(preflight)}
      <h2 id="confirm-title">Proofread every book?</h2>
      {#if blocked}
        <p class="error">{blocked}</p>
        <div class="actions"><button on:click={() => (confirming = "")}>Close</button></div>
      {:else}
        <p>{cost.books} {cost.books === 1 ? "book" : "books"} against {preflight.reference.label || "the reference Bible"},
          read by {preflight.model}. Books unchanged since their last reading are skipped.</p>
        <p><strong>{preflight.planUsage ? `Uses your ChatGPT plan's allowance (about ${cost.requests} requests).` : `Estimated cost for every book: ${money(cost.usd)}.`}</strong></p>
        <p class="muted small">The books still to be read are held on the computer until the run reaches them.</p>
        <div class="actions">
          <button on:click={() => (confirming = "")}>Cancel</button>
          <button class="primary" on:click={startConfirmed}>Start</button>
        </div>
      {/if}
    {/if}
  </div>
{/if}

<style>
  :global(:root) {
    --bg: #f3f4f6; --surface: #ffffff; --border: #e2e5ea; --text: #151a21; --text-2: #5b6472;
    --accent: #2f6fed; --accent-text: #ffffff; --danger: #c62828; --pass: #15803d; --warn-bg: #fef3e1;
    color-scheme: light dark;
  }
  @media (prefers-color-scheme: dark) {
    :global(:root) {
      --bg: #0f1318; --surface: #181e26; --border: #2a323d; --text: #e8ecf1; --text-2: #9aa4b2;
      --accent: #5b8ff5; --accent-text: #0b1220; --danger: #f07171; --pass: #4ade80; --warn-bg: #3a2c12;
    }
  }
  :global(body) {
    margin: 0; background: var(--bg); color: var(--text);
    font: 16px/1.45 system-ui, -apple-system, "Segoe UI", Roboto, "Noto Sans", sans-serif;
    -webkit-text-size-adjust: 100%;
  }
  main { max-width: 560px; margin: 0 auto; padding: max(12px, env(safe-area-inset-top)) 16px 32px; box-sizing: border-box; }
  header { display: flex; justify-content: space-between; align-items: center; padding: 8px 0 12px; }
  .brand { font-weight: 700; }
  .mark { color: var(--accent); }
  .computer { font-size: 14px; color: var(--text-2); display: flex; align-items: center; gap: 6px; }
  .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--pass); }
  .computer.offline .dot { background: var(--danger); }
  .card { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 14px; margin: 0 0 12px; }
  h1 { font-size: 20px; margin: 0 0 6px; }
  h2 { font-size: 15px; margin: 0 0 8px; color: var(--text-2); font-weight: 600; text-transform: uppercase; letter-spacing: .04em; }
  .big { font-size: 26px; font-weight: 700; }
  .muted { color: var(--text-2); }
  .small { font-size: 13px; }
  .pending { margin-top: 6px; padding: 6px 8px; border-radius: 8px; background: var(--warn-bg); font-size: 14px; }
  form { display: flex; flex-direction: column; gap: 12px; }
  label { display: flex; flex-direction: column; gap: 4px; font-size: 14px; color: var(--text-2); }
  input, select { font: inherit; padding: 10px; border: 1px solid var(--border); border-radius: 8px; background: var(--surface); color: var(--text); min-width: 0; }
  .goto { flex-direction: row; gap: 8px; margin-top: 12px; }
  .goto select:first-child { flex: 2; }
  .goto select, .goto input { flex: 1; }
  button, .button { font: inherit; padding: 10px 14px; border-radius: 8px; border: 1px solid var(--border); background: var(--surface); color: var(--text); cursor: pointer; text-decoration: none; display: inline-block; text-align: center; }
  button.primary, .button { background: var(--accent); color: var(--accent-text); border-color: var(--accent); }
  button.danger { color: var(--danger); }
  button:disabled { opacity: .5; cursor: default; }
  button.link { background: none; border: none; color: var(--text-2); text-decoration: underline; padding: 8px 0; }
  .actions { display: flex; gap: 8px; margin-top: 10px; flex-wrap: wrap; }
  .actions button { flex: 1; }
  .status { display: flex; justify-content: space-between; gap: 8px; align-items: baseline; flex-wrap: wrap; }
  .bar { height: 8px; border-radius: 4px; background: var(--border); overflow: hidden; margin: 8px 0 4px; }
  .bar span { display: block; height: 100%; background: var(--accent); }
  .notice { color: var(--pass); }
  .error { color: var(--danger); }
  details summary { cursor: pointer; font-weight: 600; }
  details p { margin: 10px 0; }
  .sheet-backdrop { position: fixed; inset: 0; background: rgba(0, 0, 0, .45); }
  .sheet { position: fixed; left: 0; right: 0; bottom: 0; background: var(--surface); border-radius: 16px 16px 0 0; padding: 18px 16px max(18px, env(safe-area-inset-bottom)); max-width: 560px; margin: 0 auto; box-sizing: border-box; }
  .sheet h2 { text-transform: none; letter-spacing: 0; font-size: 18px; color: var(--text); }
</style>
