import { useLayoutEffect, useRef } from "react";

import { canAnimate, ms, reduced, token } from "./tokens";

/**
 * Small motions that say "this one changed", each a Web Animations call on an element the block already has. All of
 * them are skipped under reduced motion and where the browser cannot animate, and none leaves anything behind.
 */

/** A mark springing in from nothing: a tick, a toggle's check. It moves only `scale`, so a transform the mark already has stays. */
export function spring(el: Element | null) {
  if (!el || reduced() || !canAnimate(el)) return;
  el.animate([{ scale: "0" }, { scale: "1" }], {
    duration: ms(el, "--mo-dur-normal"),
    easing: token(el, "--mo-ease-spring"),
  });
}

/** A row lifting and settling with a spring. Added to whatever transform the row already has (a slide in progress). */
export function lift(el: Element | null) {
  if (!el || reduced() || !canAnimate(el)) return;
  el.animate([{ transform: "translate3d(0, 0, 0) scale(1)" }, { transform: "translate3d(0, -5px, 0) scale(1.025)" }], {
    duration: ms(el, "--mo-dur-normal"),
    easing: token(el, "--mo-ease-spring"),
    composite: "add",
  });
}

/**
 * A brief wash over a box that just changed: a layer of the band's ink laid over it that fades out. It is a new element,
 * made here and removed when it ends, so the box's own colours are never touched; only opacity moves. It is faint on
 * purpose (a tenth at most): that is as much as the tightest pair of colours in the looks can take and still read at
 * 4.5:1 (spaces.look.test.ts works it out), so the text keeps its contrast at every frame.
 */
export function wash(el: HTMLElement | null) {
  if (!el || reduced() || !canAnimate(el)) return;
  const layer = document.createElement("i");
  layer.className = "mo-wash";
  layer.setAttribute("aria-hidden", "true");
  el.append(layer);
  const a = layer.animate([{ opacity: 0.1 }, { opacity: 0 }], { duration: ms(el, "--mo-dur-normal"), easing: token(el, "--mo-ease-out") });
  const done = () => layer.remove();
  a.addEventListener("finish", done);
  a.addEventListener("cancel", done);
}

/**
 * Calls `on` for each key whose value is not what it was at the last draw, once the page is open: the first draw is the
 * baseline and calls nothing, and a key that was not there before is not a change. Runs before paint, so `on` can start
 * an animation on the element that has just been drawn.
 */
export function useChanges<T>(values: ReadonlyMap<string, T>, on: (key: string, was: T, now: T) => void) {
  const last = useRef<ReadonlyMap<string, T> | null>(null);
  useLayoutEffect(() => {
    const was = last.current;
    last.current = values;
    if (!was) return;
    for (const [key, now] of values) {
      if (was.has(key) && was.get(key) !== now) on(key, was.get(key) as T, now);
    }
  });
}
