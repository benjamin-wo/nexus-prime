import { type RefObject, useEffect, useLayoutEffect, useRef, useState } from "react";
import { useLocation } from "react-router-dom";

import "./motion.css";

/** The user asked their device for less motion. */
export const reducedMotion = () =>
  typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches === true;

// What rises into view as it's scrolled to: cards and the panels laid out like them.
const REVEALED = ".card, .trip-card, .next-pass, .stay-card, .dept-tabs";
const STAGGER_MS = 35;
const MAX_STAGGER = 3;

/** Cards under ``root`` fade and rise into place the first time they're scrolled
 * into view, a few at a time, as on a landing page. Bars and rings inside them fill
 * as they arrive (styles.css). Nothing moves for reduced motion. */
export function useReveal(root: React.RefObject<HTMLElement | null>) {
  useEffect(() => {
    const host = root.current;
    if (!host || reducedMotion() || typeof IntersectionObserver === "undefined") return;
    const seen = new IntersectionObserver(
      (entries) => {
        const arriving = entries.filter((e) => e.isIntersecting).map((e) => e.target as HTMLElement);
        arriving.forEach((el, i) => {
          el.style.setProperty("--reveal-delay", `${Math.min(i, MAX_STAGGER) * STAGGER_MS}ms`);
          el.dataset.reveal = "in";
          seen.unobserve(el);
        });
      },
      { threshold: 0.08, rootMargin: "0px 0px -4% 0px" },
    );
    const watch = () => {
      host.querySelectorAll<HTMLElement>(REVEALED).forEach((el) => {
        // Inside a card that's already rising, or met before: leave it be. A form the
        // user just opened (data-no-reveal) is shown as it is: fading it in while the
        // page scrolls to it reads as a jump.
        if (el.dataset.reveal || el.parentElement?.closest("[data-reveal]") || el.closest("[data-no-reveal]")) return;
        el.dataset.reveal = "pending";
        seen.observe(el);
      });
    };
    watch();
    let frame = 0;
    const changes = new MutationObserver(() => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(watch);
    });
    changes.observe(host, { childList: true, subtree: true });
    return () => {
      cancelAnimationFrame(frame);
      changes.disconnect();
      seen.disconnect();
      // Cards still waiting would stay hidden: the next run skips anything already marked
      // (React runs this effect twice in development).
      host.querySelectorAll<HTMLElement>('[data-reveal="pending"]').forEach((el) => {
        delete el.dataset.reveal;
      });
    };
  }, [root]);
}

// ---------------------------------------------------------------------------------------------
// Figures roll (DESIGN.md §6): a formatted figure shows as a column of digits per digit, each column
// translating to its value, the first time it is seen and whenever the value changes.

/** One piece of a formatted figure: a digit (its own rolling column) or a run of anything else
 * ("SGD ", ",", ".", "-"), which never moves. */
export type RollPart = { digit: number } | { text: string };

/** Splits a formatted figure into digits and the runs between them: "SGD 1,842.60" gives
 * "SGD ", 1, ",", 8, 4, 2, ".", 6, 0. Pure; the format is never changed, only cut up. */
export function splitRoll(value: string): RollPart[] {
  const parts: RollPart[] = [];
  for (const ch of Array.from(value)) {
    if (ch >= "0" && ch <= "9") parts.push({ digit: Number(ch) });
    else {
      const last = parts[parts.length - 1];
      if (last && "text" in last) last.text += ch;
      else parts.push({ text: ch });
    }
  }
  return parts;
}

const ROLL_MS = 700;
const ROLL_STEP_MS = 50;
const ROLL_MAX_MS = 1100;
const ROLL_STAGGER_MS = 25;

/** A digit column: sits at 0, then (once the figure is on screen) rolls to its digit. A frame is
 * waited for, and the style read, so the browser has seen the 0 before it is asked to move. */
function RollDigit({ digit, index, active, still }: { digit: number; index: number; active: boolean; still: boolean }) {
  const ref = useRef<HTMLSpanElement>(null);
  const [shown, setShown] = useState(() => (still || reducedMotion() ? digit : 0));
  useEffect(() => {
    if (!active) return;
    const frame = requestAnimationFrame(() => {
      void ref.current?.offsetWidth;
      setShown(digit);
    });
    return () => cancelAnimationFrame(frame);
  }, [active, digit]);
  const style = {
    "--roll-n": shown,
    "--roll-dur": `${Math.min(ROLL_MAX_MS, ROLL_MS + index * ROLL_STEP_MS)}ms`,
    "--roll-delay": `${Math.min(index, 8) * ROLL_STAGGER_MS}ms`,
  } as React.CSSProperties;
  return <span ref={ref} className="roll-d" style={style} />;
}

/** The figures (by `id`) that have rolled in once this session: coming back to a page does not replay them. */
const rolled = new Set<string>();

/** A formatted figure ("S$1,234.50", "71%") whose digits roll into place like a counter, left to right,
 * the first time it's on screen and when its value changes. The format (currency, separators, sign) is
 * kept as it is and never re-flows: digits are tabular and each column is one line high. A placeholder
 * ("…") shows as it is, and the first number to arrive rolls in. Screen readers get the value once, as
 * text; the columns are hidden from them. For reduced motion the value shows at once. Given an `id`, the figure
 * rolls in only the first time it is seen in a session: coming back to the page shows it as it is, and only a
 * changed value rolls again. */
export function Roll({ value, id }: { value: string; id?: string }) {
  const ref = useRef<HTMLSpanElement>(null);
  // Decided on the first render only: a figure that has rolled before is already in place.
  const still = useRef(id !== undefined && rolled.has(id));
  const [active, setActive] = useState(() => still.current || reducedMotion() || typeof IntersectionObserver === "undefined");
  useEffect(() => {
    const el = ref.current;
    if (active || !el) return;
    // Stopped and started again by React's effect check: nothing here remembers a half-done run.
    const seen = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) {
        seen.disconnect();
        setActive(true);
      }
    });
    seen.observe(el);
    return () => seen.disconnect();
  }, [active]);
  const parts = splitRoll(value);
  let digits = 0;
  const hasDigits = parts.some((p) => "digit" in p);
  useEffect(() => {
    if (id !== undefined && active && hasDigits) rolled.add(id);
  }, [id, active, hasDigits]);
  return (
    <span className="roll" ref={ref}>
      <span className="sr-only">{value}</span>
      <span className="roll-cells" aria-hidden="true">
        {parts.map((part, i) => {
          // Keyed from the right, so the cents keep their column when the figure grows a digit on the left.
          const key = parts.length - i;
          if ("text" in part) {
            return (
              <span key={key}>
                <span className="roll-c" data-c={part.text} />
                {/\s$/.test(part.text) && <wbr />}
              </span>
            );
          }
          return <RollDigit key={key} digit={part.digit} index={digits++} active={active} still={still.current} />;
        })}
      </span>
    </span>
  );
}

// ---------------------------------------------------------------------------------------------
// New rows settle (DESIGN.md §6): a row whose key first shows up after the list's first render.

/** Which of `keys` are new to a list that has `seen` them: all of them, in order, unless the list
 * had nothing yet (its first batch is the list, not an addition) or none of them was seen before
 * (a different list altogether: another month, another filter). Pure. */
export function newKeys(seen: ReadonlySet<string>, keys: readonly string[]): string[] {
  if (seen.size === 0 || keys.length === 0) return [];
  if (!keys.some((k) => seen.has(k))) return [];
  return keys.filter((k) => !seen.has(k));
}

/** The keys of a list's rows that should settle, once they have first shown after the list's first
 * render; they keep it, so the row's own animation is not cut short by the next render. */
export function useSettling(keys: readonly string[], enabled = true): ReadonlySet<string> {
  const memory = useRef({ seen: new Set<string>(), settling: new Set<string>() });
  const { seen, settling } = memory.current;
  if (enabled) {
    for (const key of newKeys(seen, keys)) settling.add(key);
  }
  // Same on every render of the same data (React runs a render twice in development).
  for (const key of keys) seen.add(key);
  return settling;
}

// ---------------------------------------------------------------------------------------------
// The current place's dot (DESIGN.md §6): one indicator per bar that springs to the current item.

/** Where the dot goes: along `x` (under the current label, centred on it) or `y` (beside the current
 * item, down the rail). `gap` is the space under the label for `x`, the inset from the item's left
 * edge for `y`. */
export interface DotOptions {
  axis: "x" | "y";
  gap: number;
}

/** The place the dot goes inside `host`: the middle of the current item's label, measured, not a share
 * of the bar. Null when there is no current item or it isn't laid out (a bar hidden at this width). */
export function dotPlace(host: HTMLElement, { axis, gap }: DotOptions): { x: number; y: number } | null {
  const item = host.querySelector<HTMLElement>('[aria-current="page"]');
  if (!item) return null;
  const label = item.querySelector<HTMLElement>("[data-dot-label]") ?? item;
  const at = host.getBoundingClientRect();
  const l = label.getBoundingClientRect();
  if (l.width === 0 && l.height === 0) return null;
  // Positions are inside the host's padding box, which may itself scroll (a long row of tabs).
  const left = at.left - host.scrollLeft + host.clientLeft;
  const top = at.top - host.scrollTop + host.clientTop;
  if (axis === "x") return { x: l.left + l.width / 2 - left - 2, y: l.bottom + gap - top };
  const i = item.getBoundingClientRect();
  return { x: i.left - left + gap, y: i.top + i.height / 2 - top - 2 };
}

/** Keeps a 4px dot (an `<i className="current-dot" aria-hidden ref={dot}/>` inside `host`, which is
 * positioned) under the current item of a nav. It springs to the new item on a route change; it is put
 * in place without moving on first paint, on resize and when the fonts load, since those aren't
 * a journey. Nothing about focus or `aria-current` is touched. */
export function useCurrentDot<H extends HTMLElement>(options: DotOptions, own?: RefObject<H | null>) {
  const fallback = useRef<H>(null);
  const host = own ?? fallback;
  const dot = useRef<HTMLElement>(null);
  const { pathname } = useLocation();
  const placed = useRef(false);
  const lastAt = useRef("");
  const { axis, gap } = options;

  useLayoutEffect(() => {
    const el = host.current;
    const mark = dot.current;
    if (!el || !mark) return;
    const put = (animate: boolean) => {
      const at = dotPlace(el, { axis, gap });
      if (!at) {
        mark.dataset.hidden = "";
        return;
      }
      // A watcher that fires with nothing changed must not cut a spring short.
      const where = `translate3d(${Math.round(at.x * 100) / 100}px, ${Math.round(at.y * 100) / 100}px, 0)`;
      if (where === lastAt.current && !("hidden" in mark.dataset)) return;
      lastAt.current = where;
      const move = animate && placed.current && !("hidden" in mark.dataset) && !reducedMotion();
      if (!move) mark.dataset.snap = "";
      mark.style.transform = where;
      if (!move) {
        void mark.offsetWidth; // the move is seen without a transition before it is allowed one
        delete mark.dataset.snap;
      }
      delete mark.dataset.hidden;
      placed.current = true;
    };
    put(true);
    const snap = () => put(false);
    let watcher: ResizeObserver | undefined;
    if (typeof ResizeObserver !== "undefined") {
      watcher = new ResizeObserver(snap);
      watcher.observe(el);
      el.querySelectorAll("[data-dot-label]").forEach((label) => watcher?.observe(label));
    }
    const fonts = typeof document !== "undefined" ? document.fonts : undefined;
    fonts?.addEventListener?.("loadingdone", snap);
    void fonts?.ready?.then(snap);
    return () => {
      watcher?.disconnect();
      fonts?.removeEventListener?.("loadingdone", snap);
    };
  }, [pathname, axis, gap]);

  return { host, dot };
}
