import { type RefObject, useLayoutEffect, useRef } from "react";

import { bezier, canAnimate, ms, reduced, token } from "./tokens";

/**
 * FLIP with the Web Animations API (First, Last, Invert, Play): an element that is somewhere else after a change draws
 * where it was and slides to where it is. Only transform moves. Mark the elements `data-flip="<key>"` (a key that stays
 * with the thing: an item id); call `useFlip(host)` in the component that draws them.
 *
 * Every render is compared with the last one. An element that was already there and has moved (or, with `scale`, grown
 * or shrunk) is played from its old box to its new one. An element still sliding when the next change comes starts
 * from the place it has reached (read from its own transform), and one whose box did not change is left alone, so
 * rapid changes continue and never queue. Elements that were not there are not slid: their own entrance, if any, is CSS.
 */

export type Box = { cx: number; cy: number; w: number; h: number };
export type Matrix = { a: number; d: number; e: number; f: number };
export const NONE: Matrix = { a: 1, d: 1, e: 0, f: 0 };

/** Where a box appears when `m` (scale and move about its centre) is applied to it. */
export function apply(box: Box, m: Matrix): Box {
  return { cx: box.cx + m.e, cy: box.cy + m.f, w: box.w * m.a, h: box.h * m.d };
}

/** The box an element has without `m`, given the box it appears in with it. */
export function without(box: Box, m: Matrix): Box {
  return { cx: box.cx - m.e, cy: box.cy - m.f, w: m.a ? box.w / m.a : box.w, h: m.d ? box.h / m.d : box.h };
}

/** The transform that makes `last` look like `first`: the Invert step. */
export function invert(first: Box, last: Box, scale: boolean): Matrix {
  return {
    a: scale && last.w > 0 ? first.w / last.w : 1,
    d: scale && last.h > 0 ? first.h / last.h : 1,
    e: first.cx - last.cx,
    f: first.cy - last.cy,
  };
}

/** True when the two boxes are the same to within what the eye cannot see. */
export function same(a: Box, b: Box): boolean {
  return Math.abs(a.cx - b.cx) < 0.5 && Math.abs(a.cy - b.cy) < 0.5 && Math.abs(a.w - b.w) < 0.5 && Math.abs(a.h - b.h) < 0.5;
}

/** `matrix(a, b, c, d, e, f)` as the parts that matter here; `none` is the identity. */
export function parseMatrix(css: string): Matrix {
  const m = /^matrix\(([^)]+)\)$/.exec(css.trim());
  if (!m) return NONE;
  const n = m[1].split(",").map(parseFloat);
  return n.length === 6 && n.every(Number.isFinite) ? { a: n[0], d: n[3], e: n[4], f: n[5] } : NONE;
}

const css = (m: Matrix) => `translate3d(${m.e}px, ${m.f}px, 0) scale(${m.a}, ${m.d})`;

type Tracked = { natural: Box; anims: Animation[] };

function relBox(el: Element, host: Element): Box {
  const r = el.getBoundingClientRect();
  const h = host.getBoundingClientRect();
  return { cx: r.left + r.width / 2 - h.left, cy: r.top + r.height / 2 - h.top, w: r.width, h: r.height };
}

/** `steps` samples of `from` to the identity along the easing, for the box and for what is counter-scaled inside it. */
function sampled(m: Matrix, ease: (t: number) => number, steps: number): { box: Keyframe[]; inner: Keyframe[] } {
  const box: Keyframe[] = [];
  const inner: Keyframe[] = [];
  for (let i = 0; i <= steps; i++) {
    const p = ease(i / steps);
    const cur = { a: m.a + (1 - m.a) * p, d: m.d + (1 - m.d) * p, e: m.e * (1 - p), f: m.f * (1 - p) };
    box.push({ offset: i / steps, transform: css(cur) });
    inner.push({ offset: i / steps, transform: `scale(${cur.a ? 1 / cur.a : 1}, ${cur.d ? 1 / cur.d : 1})` });
  }
  return { box, inner };
}

export type FlipOptions = {
  /** Grow and shrink as well as move (layers); the contents named by `counter` are kept from stretching. */
  scale?: boolean;
  /** CSS selector of what, inside a scaled element, must keep its own shape (text). */
  counter?: string;
  /** How it settles: `out` eases to a stop, `spring` overshoots a little and settles. */
  easing?: "out" | "spring";
  /** An element that was not there before drops in with a spring, once, after the block's first draw. */
  arrive?: boolean;
};

export function useFlip(host: RefObject<HTMLElement | null>, options: FlipOptions = {}) {
  const { scale = false, counter, easing: kind = "out", arrive = false } = options;
  const tracked = useMemoMap();
  // False for the first draw: what is there when the block opens is not new.
  const settled = useRef(false);

  useLayoutEffect(() => {
    const root = host.current;
    if (!root) return;
    const els = Array.from(root.querySelectorAll<HTMLElement>("[data-flip]"));
    const live = new Set<string>();

    // Read everything first.
    const reads = els.map((el) => {
      const key = el.dataset.flip ?? "";
      live.add(key);
      const m = parseMatrix(getComputedStyle(el).transform);
      return { el, key, m, natural: without(relBox(el, root), m) };
    });
    // Then write.
    for (const { el, key, m, natural } of reads) {
      const was = tracked.get(key);
      tracked.set(key, { natural, anims: was?.anims ?? [] });
      if (!was && arrive && settled.current && !reduced() && canAnimate(el)) {
        // a new one: it drops in, from a little above and a little smaller
        const drop = el.animate([{ transform: "translate3d(0, -14px, 0) scale(0.94)" }, { transform: "none" }], {
          duration: ms(el, "--mo-dur-normal"),
          easing: token(el, "--mo-ease-spring"),
        });
        tracked.get(key)!.anims = [drop];
        continue;
      }
      if (!was || reduced() || !canAnimate(el)) continue;
      if (same(was.natural, natural)) continue; // nothing moved: a roll in progress carries on
      for (const a of was.anims) a.cancel();
      const first = apply(was.natural, m); // where it was seen to be, a slide in progress included
      const inverse = invert(first, natural, scale);
      if (same(apply(natural, inverse), natural)) {
        tracked.get(key)!.anims = [];
        continue;
      }
      const duration = ms(el, "--mo-dur-normal");
      const easing = token(el, kind === "spring" ? "--mo-ease-spring" : "--mo-ease-out");
      const ease = bezier(easing);
      const anims: Animation[] = [];
      const counterEls = scale && counter ? Array.from(el.querySelectorAll<HTMLElement>(counter)) : [];
      if (counterEls.length > 0 && ease) {
        const { box, inner } = sampled(inverse, ease, 14);
        anims.push(el.animate(box, { duration, easing: "linear" }));
        for (const c of counterEls) anims.push(c.animate(inner, { duration, easing: "linear" }));
      } else {
        anims.push(el.animate([{ transform: css(inverse) }, { transform: "none" }], { duration, easing }));
      }
      tracked.get(key)!.anims = anims;
    }
    for (const key of Array.from(tracked.keys())) if (!live.has(key)) tracked.delete(key);
    settled.current = true;
  });

  // Where things are after the page is resized, so the next change is measured from there.
  useLayoutEffect(() => {
    const root = host.current;
    if (!root || typeof ResizeObserver === "undefined") return;
    const watch = new ResizeObserver(() => {
      for (const el of Array.from(root.querySelectorAll<HTMLElement>("[data-flip]"))) {
        const t = tracked.get(el.dataset.flip ?? "");
        if (t) t.natural = without(relBox(el, root), parseMatrix(getComputedStyle(el).transform));
      }
    });
    watch.observe(root);
    return () => watch.disconnect();
  }, [host, tracked]);
}

function useMemoMap(): Map<string, Tracked> {
  const r = useRef<Map<string, Tracked> | null>(null);
  if (r.current === null) r.current = new Map();
  return r.current;
}
