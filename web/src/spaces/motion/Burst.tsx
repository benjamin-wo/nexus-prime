import { useLayoutEffect, useRef } from "react";

import { canAnimate, ms, reduced, token } from "./tokens";

import "./burst.css";

/** One dot of the burst, in pixels from the middle of the figure. Pure: the same figure always bursts the same way. */
export type Dot = { dx: number; dy: number; size: number; mark: 1 | 2 | 3; delay: number };

const DOTS = 16;

/**
 * Where the dots go. `side` is which way is in toward the block (1 to the right, -1 to the left, 0 from the middle):
 * a figure at an edge of the block throws its dots toward the rest of it, never off the page. They fan out over
 * about 200 degrees, a little upward, in three rings of distance.
 */
export function dots(count: number, side: -1 | 0 | 1): Dot[] {
  const out: Dot[] = [];
  const spread = side === 0 ? Math.PI * 2 : Math.PI * 1.1;
  const centre = side === 0 ? 0 : side === 1 ? 0 : Math.PI;
  for (let i = 0; i < count; i++) {
    const f = count === 1 ? 0.5 : i / (count - 1);
    const angle = side === 0 ? (i / count) * spread : centre - spread / 2 + f * spread;
    const ring = [46, 66, 84][i % 3] + (i % 2) * 8;
    out.push({
      dx: Math.cos(angle) * ring,
      dy: Math.sin(angle) * ring,
      size: [9, 7, 11, 8][i % 4],
      mark: ((i % 3) + 1) as 1 | 2 | 3,
      delay: (i % 4) * 25,
    });
  }
  return out;
}

/**
 * One short burst of dots in the look's own mark colours, from the box it sits in (put it inside the figure, which is
 * positioned). It plays each time `fire` goes up and not at all at first, or under reduced motion. The dots are made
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
    if (around && around.width > 0) {
      const x = (at.left + at.width / 2 - around.left) / around.width;
      side = x < 0.35 ? 1 : x > 0.65 ? -1 : 0;
    }
    const duration = ms(el, "--mo-dur-figure");
    const easing = token(el, "--mo-ease-out");
    for (const d of dots(DOTS, side)) {
      const dot = document.createElement("i");
      dot.className = "mo-dot";
      dot.style.width = dot.style.height = `${d.size}px`;
      dot.style.margin = `${-d.size / 2}px 0 0 ${-d.size / 2}px`;
      dot.style.background = `var(--look-mark-${d.mark})`;
      el.append(dot);
      const a = dot.animate(
        [
          { transform: "translate3d(0, 0, 0) scale(0.2)", opacity: 1 },
          { transform: `translate3d(${d.dx}px, ${d.dy}px, 0) scale(1)`, opacity: 1, offset: 0.55 },
          { transform: `translate3d(${d.dx * 1.12}px, ${d.dy * 1.12 + 14}px, 0) scale(0.4)`, opacity: 0 },
        ],
        { duration, delay: d.delay, easing, fill: "both" },
      );
      const remove = () => dot.remove();
      a.addEventListener("finish", remove);
      a.addEventListener("cancel", remove);
    }
  }, [fire]);
  return <span className="mo-burst" ref={host} aria-hidden="true" />;
}
