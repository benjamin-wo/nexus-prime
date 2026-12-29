import { canAnimate, ms, token } from "./tokens";
import { mod10, target, type Change } from "./rolling";

/**
 * Rolls digit columns (the DOM half of RollingText).
 *
 * A column at rest is `.rt-d > .rt-n`: the final digit, drawn from `data-c`. While it rolls, a strip is added over it:
 * one cell for each place the column passes, sliding by a percentage of its own height (transform only), clipped to the
 * column. The final digit is hidden for exactly the length of the animation by an animation of its own, and the strip
 * is hidden when its animation ends because that is its resting style, so a finished or cancelled roll leaves the
 * page as it should be even before this code's clean-up runs.
 *
 * A column keeps where it is on an endless number line (place p shows digit p mod 10). A change that arrives while
 * the column is still rolling starts from the place it has reached (read from the strip's own transform), so
 * successive changes continue and never queue.
 */

/** The distance between one digit and the next in a strip, in column heights: more than one, so the top of the next digit never shows at the edge of the clip. */
const PITCH = 1.3;

type State = { rest: number; strip: HTMLElement | null; lo: number; size: number; anims: Animation[] };
const states = new WeakMap<HTMLElement, State>();

function stateOf(col: HTMLElement): State {
  let s = states.get(col);
  if (!s) {
    const digit = Number(col.dataset.d ?? col.querySelector<HTMLElement>(".rt-n")?.dataset.c ?? 0);
    s = { rest: Number.isFinite(digit) ? digit : 0, strip: null, lo: 0, size: 1, anims: [] };
    states.set(col, s);
  }
  return s;
}

/** Where the column is now on the number line. */
function placeNow(s: State): number {
  if (!s.strip || s.anims.length === 0) return s.rest;
  const m = /matrix\(([^)]+)\)/.exec(getComputedStyle(s.strip).transform);
  const ty = m ? parseFloat(m[1].split(",")[5]) : NaN;
  const h = s.strip.offsetHeight;
  if (!Number.isFinite(ty) || h <= 0) return s.rest;
  return s.lo + (-ty / h) * s.size;
}

function settle(s: State, at: number) {
  for (const a of s.anims) {
    try {
      a.cancel();
    } catch {
      /* already gone */
    }
  }
  s.anims = [];
  s.strip?.remove();
  s.strip = null;
  s.rest = at;
}

/** Sets a column to show `digit` with nothing moving (what a column does under reduced motion, or before it first rolls). */
export function show(col: HTMLElement, digit: number) {
  const s = stateOf(col);
  settle(s, digit);
}

/**
 * Rolls one column to `change.to`. `dir` is 1 for up (the new digit comes from below), -1 for down. `delay` staggers
 * the columns of one figure. Resolves when the column is at rest.
 */
export function rollColumn(col: HTMLElement, change: Change, dir: 1 | -1, delay: number): Promise<void> {
  const now = col.querySelector<HTMLElement>(".rt-n");
  if (!now || !canAnimate(col)) return Promise.resolve();
  const s = stateOf(col);

  let from: number;
  let blank: number | null = null;
  if (s.anims.length > 0) from = placeNow(s);
  else if (change.from === null) {
    // a column that is new: it slides in from an empty place
    from = change.to - dir;
    blank = from;
    s.rest = from;
  } else from = change.from;
  settle(s, from);

  const to = change.from === null && blank !== null ? change.to : target(from, change.to, dir);
  if (to === from) {
    s.rest = to;
    return Promise.resolve();
  }
  const lo = Math.floor(Math.min(from, to) + 1e-6);
  const hi = Math.ceil(Math.max(from, to) - 1e-6);
  const size = hi - lo + 1;

  const strip = document.createElement("span");
  strip.className = "rt-s";
  strip.setAttribute("aria-hidden", "true");
  strip.style.height = `${size * PITCH * 100}%`;
  for (let k = lo; k <= hi; k++) {
    const cell = document.createElement("span");
    cell.className = "rt-c";
    cell.dataset.c = k === blank ? "" : String(mod10(k));
    strip.append(cell);
  }
  col.append(strip);
  s.strip = strip;
  s.lo = lo;
  s.size = size;

  const duration = ms(col, "--mo-dur-figure");
  const easing = token(col, "--mo-ease-out");
  const at = (p: number) => `translate3d(0, ${(-(p - lo) / size) * 100}%, 0)`;
  const timing: KeyframeAnimationOptions = { duration, delay, easing, fill: "backwards" };
  const slide = strip.animate([{ transform: at(from), visibility: "visible" }, { transform: at(to), visibility: "visible" }], timing);
  const hide = now.animate([{ visibility: "hidden" }, { visibility: "hidden" }], { duration, delay, fill: "backwards" });
  // The column is clipped to its own line while a digit passes through it, and only then.
  const clip = col.animate([{ clipPath: "inset(0 -0.12em)" }, { clipPath: "inset(0 -0.12em)" }], { duration, delay, fill: "backwards" });
  s.anims = [slide, hide, clip];
  s.rest = to;

  return slide.finished.then(
    () => {
      if (s.anims[0] === slide) settle(s, to);
    },
    () => undefined,
  );
}
