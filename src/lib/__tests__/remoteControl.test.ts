import { describe, expect, it, vi } from "vitest";
import { navigationSourceLabel, remoteJobsFollower, shouldPollNavigation } from "../remoteControl";
import type { NavigationSyncState } from "../types/finding";

function nav(remote?: { enabled: boolean; jobsSeq: number }, enabled = false): NavigationSyncState {
  const target = { enabled: false, checking: false, connected: false, reference: "", error: "", checkedAt: 0 };
  return {
    enabled, ownsNavigation: false, ownerConflict: false, currentReference: "", currentOrigin: "bridge",
    candidate: null, paratext: target, logos: target, remote,
  } as NavigationSyncState;
}

describe("remote control on the desktop (#1)", () => {
  it("polls navigation while remote control is on, with no connector", () => {
    expect(shouldPollNavigation(nav())).toBe(false);
    expect(shouldPollNavigation(nav({ enabled: false, jobsSeq: 0 }))).toBe(false);
    expect(shouldPollNavigation(nav({ enabled: true, jobsSeq: 0 }))).toBe(true);
    expect(shouldPollNavigation(nav(undefined, true))).toBe(true);
  });

  it("names the phone when it cannot follow its request", () => {
    expect(navigationSourceLabel("remote")).toBe("Your phone");
    expect(navigationSourceLabel("paratext")).toBe("Paratext");
    expect(navigationSourceLabel("logos")).toBe("Logos");
  });

  it("re-reads run state only when a phone moved the job sequence", () => {
    const refresh = vi.fn();
    const follow = remoteJobsFollower(refresh);
    follow(nav({ enabled: true, jobsSeq: 3 })); // first answer: where it stands
    follow(nav({ enabled: true, jobsSeq: 3 }));
    expect(refresh).not.toHaveBeenCalled();
    follow(nav({ enabled: true, jobsSeq: 4 }));
    expect(refresh).toHaveBeenCalledTimes(1);
    follow(nav()); // remote control off: nothing to follow
    follow(nav({ enabled: true, jobsSeq: 4 }));
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it("keeps following after a refresh that failed", async () => {
    const refresh = vi.fn().mockRejectedValue(new Error("engine busy"));
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    const follow = remoteJobsFollower(refresh);
    follow(nav({ enabled: true, jobsSeq: 0 }));
    follow(nav({ enabled: true, jobsSeq: 1 }));
    follow(nav({ enabled: true, jobsSeq: 2 }));
    await Promise.resolve();
    expect(refresh).toHaveBeenCalledTimes(2);
    expect(error).toHaveBeenCalled();
  });
});
