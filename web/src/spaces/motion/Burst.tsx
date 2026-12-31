import { useLayoutEffect, useRef } from "react";

import { canAnimate, reduced, token } from "./tokens";

import "./burst.css";

/**
 * One piece of the burst, in pixels from the middle of the figure: a round dot or a chip (`w` by `h`) that turns as it
 * flies by `spin` degrees. Pure: the same figure always bursts the same way.
 */
export type Dot = { dx: number; dy: number; w: number; h: number; round: boolean; spin: number; mark: 1 | 2 | 3; delay: number };

/** How many pieces, and how long the whole burst takes. A target reached is the one big moment, so it is the one
 * motion that is longer than the figure tokens: bright for the first 60%, then it falls and fades. */
export const PIECES = 32;
export const RUN_MS = 1200;

const RINGS = [0.55, 0.8, 1, 0.65, 0.9, 0.45, 0.75];

/**
 * Where the pieces go, out to `reach` pixels. `side` is which way is in toward the block (1 to the right, -1 to the
 * left, 0 from the middle): a figure at an edge of the block throws its pieces toward the rest of it, never off the
 * page. From the middle they go all round; from an edge they fan out over a half circle, in seven rings of distance.
 */
export function dots(count: number, side: -1 | 0 | 1, reach = 120): Dot[] {
  const out: Dot[] = [];
  const spread = side === 0 ? Math.PI * 2 : Math.PI;
  const centre = side === 1 ? 0 : Math.PI;
  for (let i = 0; i < count; i++) {
    const f = count === 1 ? 0.5 : i / (count - 1);
    const angle = side === 0 ? (i / count) * spread : centre - spread / 2 + f * spread;
    const ring = reach * RINGS[i % RINGS.length];
    const round = i % 3 === 1;
    out.push({
      dx: Math.cos(angle) * ring,
      dy: Math.sin(angle) * ring,
      w: round ? [13, 15][i % 2] : [10, 9, 11][i % 3],
      h: round ? [13, 15][i % 2] : [18, 16, 20][i % 3],
      round,
      spin: (i % 2 ? 1 : -1) * (240 + (i % 4) * 90),
      mark: ((i % 3) + 1) as 1 | 2 | 3,
      delay: (i % 5) * 24,
    });
  }
  return out;
}

/**
 * One short burst of confetti in the look's own mark colours, from the box it sits in (put it inside the figure, which is
 * positioned). It plays each time `fire` goes up and not at all at first, or under reduced motion. The pieces are made
 * and removed here, so a burst leaves nothing in the page.
 */
export function Burst({ fire }: { fire: number }) {
  const host = useRef<HTMLSpanElement>(null);
  const last = useRef(fire);
  useLayoutEffect(() => {
    const el = host.current;
    if (fire === last.current) return;
    last.current = fire;
    if (!el || reduced() || !canAnimate(el)) return;
    const block = el.closest<HTMLElement>("[class*='space-block']") ?? el.parentElement;
    const at = el.getBoundingClientRect();
    const around = block?.getBoundingClientRect();
    let side: -1 | 0 | 1 = 0;
    let reach = 130;
    if (around && around.width > 0) {
      const mid = at.left + at.width / 2;
      const x = (mid - around.left) / around.width;
      side = x < 0.35 ? 1 : x > 0.65 ? -1 : 0;
      // no farther than the block has room for, with the biggest piece's width to spare
      const room = side === 1 ? around.right - mid : side === -1 ? mid - around.left : Math.min(mid - around.left, around.right - mid);
      reach = Math.max(56, Math.min(reach, (room - 20) / 1.12));
    }
    const easing = token(el, "--mo-ease-out");
    for (const d of dots(PIECES, side, reach)) {
      const dot = document.createElement("i");
      dot.className = "mo-dot";
      dot.style.width = `${d.w}px`;
      dot.style.height = `${d.h}px`;
      dot.style.margin = `${-d.h / 2}px 0 0 ${-d.w / 2}px`;
      dot.style.borderRadius = d.round ? "50%" : "2px";
      dot.style.background = `var(--look-mark-${d.mark})`;
      el.append(dot);
      const turn = (f: number) => `rotate(${Math.round(d.spin * f)}deg)`;
      // Fully opaque until 60% of the run, then it falls a little and fades. Easing is per step, so the clock is linear.
      const a = dot.animate(
        [
          { transform: `translate3d(0, 0, 0) ${turn(0)} scale(0.3)`, opacity: 1, easing },
          { transform: `translate3d(${d.dx}px, ${d.dy}px, 0) ${turn(0.5)} scale(1)`, opacity: 1, offset: 0.3, easing: "linear" },
          { transform: `translate3d(${d.dx * 1.06}px, ${d.dy * 1.06 + 10}px, 0) ${turn(0.7)} scale(1)`, opacity: 1, offset: 0.6, easing: "ease-in" },
          { transform: `translate3d(${d.dx * 1.12}px, ${d.dy * 1.12 + 56}px, 0) ${turn(1)} scale(0.7)`, opacity: 0 },
        ],
        { duration: RUN_MS, delay: d.delay, easing: "linear", fill: "both" },
      );
      const remove = () => dot.remove();
      a.addEventListener("finish", remove);
      a.addEventListener("cancel", remove);
    }
  }, [fire]);
  return <span className="mo-burst" ref={host} aria-hidden="true" />;
}
