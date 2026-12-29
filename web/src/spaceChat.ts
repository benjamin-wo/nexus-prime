// Chat over a space (plan step 3.5): after a reply while a space is open, the page scrolls to the block that changed.
//
// The chat and the space page don't know each other. The chat says "this space may have changed" (an event on
// `window`, sent just before it refreshes the page's queries); the page hands this hook the blocks it draws, and
// when they next come back different, the hook scrolls the first changed (or new) block into view.
//
// For the page (web/src/pages/Space.tsx), two things:
//   1. Draw each block inside an element with `data-space-block="<key>"` (any key that is stable for the block
//      across refreshes: its position and name will do), or pass your own `find`.
//   2. Call, once, with the blocks as they are drawn:
//        useRevealChangedBlock(space.id, blocks.map((b) => ({ key: b.key, signature: JSON.stringify(b) })));
//      `signature` is anything that differs when the block's content does.
// Nothing scrolls unless the chat announced a change within `ARM_MS` and a block really is different after it.

import { useEffect, useRef } from "react";

export const SPACE_CHANGED_EVENT = "nexus:space-changed";
/** How long after a reply a changed block is still taken to be that reply's. */
export const ARM_MS = 8_000;

export type RevealBlock = { key: string; signature: string };

/** The chat's side: a reply came while this space was open, so its page may be about to change. Sent before the
 * queries are refreshed. */
export function announceSpaceChanged(spaceId: string): void {
  window.dispatchEvent(new CustomEvent(SPACE_CHANGED_EVENT, { detail: { spaceId } }));
}

const byAttribute = (key: string): HTMLElement | null =>
  document.querySelector<HTMLElement>(`[data-space-block="${key.replace(/["\\]/g, "\\$&")}"]`);

/** The first block (in page order) that is new or whose signature differs from `before`; null if none. */
export function firstChanged(before: ReadonlyMap<string, string>, blocks: readonly RevealBlock[]): RevealBlock | null {
  return blocks.find((b) => before.get(b.key) !== b.signature) ?? null;
}

function reveal(el: HTMLElement | null) {
  if (!el?.scrollIntoView) return;
  const calm = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches === true;
  el.scrollIntoView({ block: "start", behavior: calm ? "auto" : "smooth" });
}

/** The page's side. See the file's comment. `find` finds a block's element; the default reads `data-space-block`. */
export function useRevealChangedBlock(
  spaceId: string,
  blocks: readonly RevealBlock[] | undefined,
  find: (key: string) => HTMLElement | null = byAttribute,
): void {
  const seen = useRef<{ space: string; blocks: Map<string, string> } | null>(null);
  const armed = useRef(0);
  const latest = useRef({ blocks, find });
  latest.current = { blocks, find };

  useEffect(() => {
    const onChanged = (event: Event) => {
      if ((event as CustomEvent<{ spaceId?: string }>).detail?.spaceId === spaceId) armed.current = Date.now();
    };
    armed.current = 0;
    window.addEventListener(SPACE_CHANGED_EVENT, onChanged);
    return () => window.removeEventListener(SPACE_CHANGED_EVENT, onChanged);
  }, [spaceId]);

  const fingerprint = blocks?.map((b) => `${b.key}\u0000${b.signature}`).join("\u0001");
  useEffect(() => {
    const { blocks: now, find: findBlock } = latest.current;
    if (!now) return;
    const before = seen.current?.space === spaceId ? seen.current.blocks : null;
    seen.current = { space: spaceId, blocks: new Map(now.map((b) => [b.key, b.signature])) };
    if (!before || armed.current === 0) return;
    if (Date.now() - armed.current > ARM_MS) {
      armed.current = 0;
      return;
    }
    const changed = firstChanged(before, now);
    if (!changed) return;
    armed.current = 0;
    // After the browser has laid the new block out.
    requestAnimationFrame(() => reveal(findBlock(changed.key)));
  }, [fingerprint, spaceId]);
}
