// Remote control (#1): the desktop's side of a paired phone.
//
// A phone's "go to" reaches the desktop as a navigation candidate with origin
// "remote", through the same poll and the same accept/refuse path as Paratext
// and Logos (App.svelte's handleNavigationCandidate). A run a phone started,
// paused or stopped moves `remote.jobsSeq` on that poll's answer; the desktop
// then re-reads its run state exactly as it does when it reopens mid-run, so a
// run started from the phone holds the desktop the same way one started here
// does.
import type { NavigationSyncState } from "./types/finding";

/** Poll navigation while a connector is on, or while remote control is. */
export function shouldPollNavigation(state: Pick<NavigationSyncState, "enabled" | "remote">): boolean {
  return state.enabled || Boolean(state.remote?.enabled);
}

/** The name shown when the desktop cannot follow a navigation request. */
export function navigationSourceLabel(origin: "paratext" | "logos" | "remote"): string {
  return origin === "paratext" ? "Paratext" : origin === "logos" ? "Logos" : "Your phone";
}

/**
 * Follow `jobsSeq`. Returns a function to call with each navigation answer;
 * it runs `refresh` once whenever the sequence moved since the last answer.
 * The first answer only records where the sequence stands: a run already
 * active at start-up is picked up by the app's own start-up read.
 */
export function remoteJobsFollower(refresh: () => Promise<unknown> | void): (state: NavigationSyncState) => void {
  let seen: number | null = null;
  return (state) => {
    const seq = state.remote?.jobsSeq;
    if (typeof seq !== "number") return;
    if (seen !== null && seq !== seen) {
      try {
        const pending = refresh();
        if (pending && typeof (pending as Promise<unknown>).catch === "function") {
          (pending as Promise<unknown>).catch((error) => console.error("Could not re-read run state", error));
        }
      } catch (error) {
        console.error("Could not re-read run state", error);
      }
    }
    seen = seq;
  };
}
