// Whether spoken replies are muted, remembered per person on this browser. Spoken replies say figures aloud,
// so muting is one tap and stays. Storage may be blocked or missing (a private window, a WebView): then
// nothing is remembered and replies are spoken, which the person can mute again.

import { useCallback, useState } from "react";

const PREFIX = "nexus.talk.muted.";

/** Whether `user` (the signed-in person's id; nobody: not muted) muted spoken replies. */
export function isMuted(user: string | null | undefined): boolean {
  if (!user) return false;
  try {
    return localStorage.getItem(PREFIX + user) === "1";
  } catch {
    return false;
  }
}

/** Remember `muted` for `user`; nothing happens when storage can't be written. */
export function setMuted(user: string | null | undefined, muted: boolean): void {
  if (!user) return;
  try {
    if (muted) localStorage.setItem(PREFIX + user, "1");
    else localStorage.removeItem(PREFIX + user);
  } catch {
    // Storage blocked: muted for this page only.
  }
}

/** The person's mute switch: read once for `user`, and remembered on every change. */
export function useMute(user: string | null | undefined): [boolean, (muted: boolean) => void] {
  const [state, setState] = useState(() => ({ user, muted: isMuted(user) }));
  // Someone else signed in: read theirs.
  const current = state.user === user ? state : { user, muted: isMuted(user) };
  if (current !== state) setState(current);
  const change = useCallback(
    (muted: boolean) => {
      setMuted(user, muted);
      setState({ user, muted });
    },
    [user],
  );
  return [current.muted, change];
}
