/** Remote control (#1, engine/remote_control.py): what Settings shows about
 *  the phones that may watch and drive this desktop. */
export interface RemoteDevice {
  deviceId: string;
  name: string;
  pairedAt: string;
  lastSeenAt?: string | null;
}

export interface RemoteStatus {
  /** "unavailable": an engine without a remote host (never the installed app). */
  state: "running" | "stopped" | "failed" | "unavailable";
  error?: string | null;
  port?: number;
  startedAt?: string | null;
  /** Where a phone on this network opens it, best first. */
  urls: string[];
  /** SHA-256 of the local CA a phone installs, to compare by eye. */
  caFingerprint?: string | null;
  caPath?: string;
  /** False when the phone app was not built into this copy of Bridge. */
  uiAvailable?: boolean;
  autostart?: boolean;
  pairing: { code: string; expiresInSeconds: number } | null;
  devices: RemoteDevice[];
}
