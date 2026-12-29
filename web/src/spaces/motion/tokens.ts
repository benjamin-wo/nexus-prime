/**
 * The durations and easings of spaces' motion, read from the custom properties in `motion.css` (the one place they are
 * written). The fallbacks below are only for where no stylesheet is loaded (a unit test); `tokens.test.ts` fails if
 * they differ from the CSS.
 */

export const TOKEN_FALLBACKS = {
  "--mo-dur-quick": "180ms",
  "--mo-dur-normal": "420ms",
  "--mo-dur-figure": "700ms",
  "--mo-ease-out": "cubic-bezier(0.16, 1, 0.3, 1)",
  "--mo-ease-in-out": "cubic-bezier(0.65, 0, 0.35, 1)",
  "--mo-ease-spring":
    "linear(0, 0.117, 0.363, 0.623, 0.834, 0.977, 1.054, 1.082, 1.079, 1.061, 1.039, 1.019, 1.005, 0.997, 0.994, 0.993, 0.994, 0.996, 0.998, 0.999, 1)",
} as const;

export type Token = keyof typeof TOKEN_FALLBACKS;

/** The value of a motion token as it applies to `el` (so a look or a test can override it). */
export function token(el: Element | null, name: Token): string {
  if (el && typeof getComputedStyle === "function") {
    const v = getComputedStyle(el).getPropertyValue(name).trim();
    if (v) return v;
  }
  return TOKEN_FALLBACKS[name];
}

/** A duration token in milliseconds. */
export function ms(el: Element | null, name: "--mo-dur-quick" | "--mo-dur-normal" | "--mo-dur-figure"): number {
  const v = token(el, name);
  const n = parseFloat(v);
  if (!Number.isFinite(n)) return parseFloat(TOKEN_FALLBACKS[name]);
  return /ms\s*$/.test(v) ? n : /s\s*$/.test(v) ? n * 1000 : n;
}

/** The user asked their device for less motion. */
export function reduced(): boolean {
  return typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/** Whether the browser can run the Web Animations API on an element. */
export function canAnimate(el: Element): el is Element & { animate: Element["animate"] } {
  return typeof (el as { animate?: unknown }).animate === "function";
}

/** The cubic-bezier of a token as a function of time (0 to 1) to progress, or null when it is not a cubic-bezier. */
export function bezier(css: string): ((t: number) => number) | null {
  const m = /^cubic-bezier\(\s*([-\d.]+)\s*,\s*([-\d.]+)\s*,\s*([-\d.]+)\s*,\s*([-\d.]+)\s*\)$/.exec(css.trim());
  if (!m) return null;
  const [x1, y1, x2, y2] = [m[1], m[2], m[3], m[4]].map(Number);
  const cx = 3 * x1;
  const bx = 3 * (x2 - x1) - cx;
  const ax = 1 - cx - bx;
  const cy = 3 * y1;
  const by = 3 * (y2 - y1) - cy;
  const ay = 1 - cy - by;
  const X = (s: number) => ((ax * s + bx) * s + cx) * s;
  const Y = (s: number) => ((ay * s + by) * s + cy) * s;
  return (t) => {
    if (t <= 0) return 0;
    if (t >= 1) return 1;
    let lo = 0;
    let hi = 1;
    let s = t;
    for (let i = 0; i < 30; i++) {
      const x = X(s);
      if (Math.abs(x - t) < 1e-5) break;
      if (x < t) lo = s;
      else hi = s;
      s = (lo + hi) / 2;
    }
    return Y(s);
  };
}
