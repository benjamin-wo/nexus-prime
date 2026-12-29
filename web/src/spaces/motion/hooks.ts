import { type RefObject, useLayoutEffect, useRef, useState } from "react";

import { reduced } from "./tokens";

/** Whether a box is at least partly inside the window now. */
function inWindow(el: Element): boolean {
  const r = el.getBoundingClientRect();
  return r.width > 0 && r.height > 0 && r.bottom > 0 && r.top < (window.innerHeight || 0) && r.right > 0 && r.left < (window.innerWidth || 0);
}

/**
 * "A short entrance once, when the block first comes into view." Returns `"pending"` until the element is first in
 * the window and `"in"` from then on; put it in `data-enter` and let CSS play the entrance when it turns `in` (and
 * hold only shapes, never text, at their start until then). It is `"in"` from the first render under reduced motion
 * and where there is no IntersectionObserver, and an element already in the window is `in` before the first paint.
 */
export function useEnter<T extends HTMLElement>(): [RefObject<T | null>, "pending" | "in"] {
  const ref = useRef<T | null>(null);
  const [entered, setEntered] = useState(() => reduced() || typeof IntersectionObserver === "undefined");
  useLayoutEffect(() => {
    const el = ref.current;
    if (entered || !el) return;
    if (inWindow(el)) {
      setEntered(true);
      return;
    }
    const seen = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) {
        seen.disconnect();
        setEntered(true);
      }
    });
    seen.observe(el);
    return () => seen.disconnect();
  }, [entered]);
  return [ref, entered ? "in" : "pending"];
}

/** True when `reached` turns from false to true: not on the first render (a target already reached when the page
 * opens is not news), and not while it stays true. Pure, so the rule has a test of its own. */
export function becameReached(before: boolean | null, now: boolean): boolean {
  return before === false && now;
}

/**
 * Counts the times a target was newly reached while the block was on the page. It is 0 until then, so a block that
 * opens already reached, or re-renders still reached, never fires. Under reduced motion it stays 0.
 */
export function useNewlyReached(reached: boolean): number {
  const before = useRef<boolean | null>(null);
  const [count, setCount] = useState(0);
  useLayoutEffect(() => {
    if (becameReached(before.current, reached) && !reduced()) setCount((n) => n + 1);
    before.current = reached;
  }, [reached]);
  return count;
}
