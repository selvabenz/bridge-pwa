<script lang="ts">
  /** Settings > Remote control (#1, DECISIONS 2026-12-02): let a phone on this
   *  network watch and drive this desktop -- follow Collection QA and
   *  proofreading, start, pause or stop them, and go to a verse. Off until
   *  turned on here; it stays on across restarts until turned off. A phone
   *  pairs with a short-lived code shown here and can be removed at any time.
   *  Nothing a phone sends edits Scripture or records a decision. */
  import { onDestroy, onMount } from "svelte";
  import { bridge } from "../api/bridgeClient";
  import { navigationStatus } from "../stores";
  import type { RemoteStatus } from "../types/remote";

  let status: RemoteStatus | null = null;
  let port = "";
  let busy = false;
  let error = "";
  let notice = "";
  let countdown = 0;
  let tick: ReturnType<typeof setInterval> | null = null;

  $: running = status?.state === "running";
  $: unavailable = status?.state === "unavailable";

  onMount(() => { void refresh(); });
  onDestroy(() => { if (tick) clearInterval(tick); });

  function follow(next: RemoteStatus): void {
    status = next;
    if (!port && next.port) port = String(next.port);
    countdown = next.pairing?.expiresInSeconds ?? 0;
    if (tick) clearInterval(tick);
    tick = countdown > 0 ? setInterval(() => {
      countdown = Math.max(0, countdown - 1);
      if (countdown === 0 && tick) { clearInterval(tick); tick = null; void refresh(); }
    }, 1000) : null;
  }

  async function refresh(): Promise<void> {
    try {
      follow(await bridge.remoteStatus());
    } catch (value) {
      error = message(value);
    }
  }

  async function run(label: string, action: () => Promise<RemoteStatus>): Promise<void> {
    busy = true;
    error = "";
    notice = "";
    try {
      follow(await action());
      // The app's navigation poll is what carries a phone's "go to": start or
      // stop it now rather than on the next settings save.
      navigationStatus.set(await bridge.navigationStatus());
      notice = label;
    } catch (value) {
      error = message(value);
    } finally {
      busy = false;
    }
  }

  function start(): void {
    const chosen = Number.parseInt(port, 10);
    void run("Remote control is on.", () => bridge.remoteStart(Number.isFinite(chosen) ? chosen : undefined));
  }

  function message(value: unknown): string {
    return value instanceof Error ? value.message : String(value);
  }

  function when(value: string | null | undefined): string {
    if (!value) return "not since Bridge started";
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
  }

  function minutes(seconds: number): string {
    return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
  }
</script>

<h3>Remote control</h3>
<p class="desc">
  Follow and drive this Bridge from a phone on the same network: see where it is, watch Collection QA and
  proofreading, start, pause or stop them, and send it to a verse. A phone cannot edit text or record a
  decision. Nothing is reachable from outside your network, and nothing listens until you turn this on.
</p>

{#if unavailable}
  <p class="desc">Remote control is not available in this copy of Bridge.</p>
{:else if status}
  {#if running}
    <div class="box">
      <div class="row"><span class="label">Status</span><span>on, port {status.port}</span></div>
      {#if status.urls.length > 0}
        <div class="row"><span class="label">Open on the phone</span>
          <span class="urls">{#each status.urls as url}<span class="mono">{url}</span>{/each}</span></div>
      {:else}
        <p class="error">This computer has no local network address right now. Connect it to Wi-Fi or a network cable, then turn remote control off and on.</p>
      {/if}
      {#if status.caFingerprint}
        <div class="row"><span class="label">Certificate</span><span class="mono small">{status.caFingerprint}</span></div>
      {/if}
      {#if status.uiAvailable === false}
        <p class="error">The phone app is missing from this copy of Bridge; phones can connect but will see an error page.</p>
      {/if}
      <div class="actions">
        <button class="small-button danger" on:click={() => run("Remote control is off.", () => bridge.remoteStop())} disabled={busy}>Turn off</button>
      </div>
    </div>

    <h4>Pair a phone</h4>
    <ol class="steps">
      <li>On the phone, open one of the addresses above. The first time, the browser warns that the connection
        is not private: continue anyway, then tap <em>Install the certificate</em> and follow the phone's steps
        (on iPhone, also switch it on under Settings › General › About › Certificate Trust Settings). Check that
        the fingerprint the phone shows matches the one above.</li>
      <li>Reload the page. It should open without a warning; add it to the home screen to install it.</li>
      <li>Enter the code below on the phone.</li>
    </ol>
    {#if status.pairing && countdown > 0}
      <div class="row"><span class="label">Pairing code</span>
        <span><span class="code">{status.pairing.code}</span> <span class="muted">works once, for {minutes(countdown)}</span></span></div>
    {:else}
      <div class="actions">
        <button class="small-button primary" on:click={() => run("", () => bridge.remotePairingCode())} disabled={busy}>Show a pairing code</button>
      </div>
    {/if}
  {:else}
    <div class="start">
      <label><span>Port</span><input bind:value={port} inputmode="numeric" aria-label="Port" disabled={busy} /></label>
      <button class="small-button primary" on:click={start} disabled={busy}>Turn on</button>
    </div>
    <p class="desc">If Windows asks, allow Bridge on <strong>private</strong> networks only.</p>
    {#if status.error}<p class="error">{status.error}</p>{/if}
  {/if}

  <h4>Paired phones ({status.devices.length})</h4>
  {#if status.devices.length === 0}
    <p class="desc">None yet.</p>
  {:else}
    <ul class="devices">
      {#each status.devices as device (device.deviceId)}
        <li>
          <span><strong>{device.name}</strong> · paired {when(device.pairedAt)} · last seen {when(device.lastSeenAt)}</span>
          <button class="small-button danger" disabled={busy}
            on:click={() => run(`${device.name} removed.`, () => bridge.remoteRevokeDevice(device.deviceId))}>Remove</button>
        </li>
      {/each}
    </ul>
  {/if}
{/if}
{#if notice}<p class="notice">{notice}</p>{/if}
{#if error}<p class="error">{error}</p>{/if}

<style>
  h3 { margin: 0 0 6px; }
  h4 { margin: 14px 0 4px; font-size: var(--fs-sm); }
  .desc { color: var(--text-2); font-size: var(--fs-xs); line-height: 1.5; margin: 0 0 12px; }
  .row { display: flex; gap: 12px; font-size: var(--fs-xs); margin: 4px 0; color: var(--text); }
  .label { width: 120px; color: var(--text-2); flex-shrink: 0; }
  .urls { display: flex; flex-direction: column; gap: 2px; }
  .mono { font-family: var(--font-mono, monospace); user-select: all; }
  .small { font-size: var(--fs-2xs); word-break: break-all; }
  .muted { color: var(--text-3); }
  .code { font-family: var(--font-mono, monospace); font-size: var(--fs-lg); letter-spacing: .15em; font-weight: 700; }
  .box { border: 1px solid var(--border); border-radius: 6px; padding: 8px 10px; margin: 0 0 12px; }
  .actions { display: flex; gap: 8px; margin: 10px 0; }
  .start { display: flex; gap: 8px; align-items: flex-end; margin: 0 0 8px; }
  .start label { display: flex; flex-direction: column; gap: 4px; font-size: var(--fs-2xs); color: var(--text-2); }
  .start input { font: inherit; width: 90px; padding: 6px 8px; border: 1px solid var(--border-strong); border-radius: 6px; background: var(--surface); color: var(--text); }
  .steps { font-size: var(--fs-xs); color: var(--text-2); line-height: 1.5; margin: 0 0 10px; padding-left: 18px; }
  .devices { list-style: none; padding: 0; margin: 0; display: flex; flex-direction: column; gap: 6px; font-size: var(--fs-xs); }
  .devices li { display: flex; justify-content: space-between; align-items: center; gap: 8px; padding: 6px 8px; border: 1px solid var(--border); border-radius: 6px; }
  .small-button { border: 1px solid var(--border-strong); border-radius: 6px; background: var(--surface); color: var(--text); padding: 6px 10px; cursor: pointer; font-size: var(--fs-2xs); align-self: flex-start; }
  .small-button.primary { background: var(--accent); color: white; border-color: var(--accent); }
  .small-button.danger { color: var(--danger); }
  .small-button:disabled { opacity: .5; cursor: default; }
  .notice { color: var(--pass); font-size: var(--fs-xs); }
  .error { color: var(--danger); font-size: var(--fs-xs); }
</style>
