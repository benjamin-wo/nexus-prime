import { type CSSProperties, useLayoutEffect, useRef } from "react";

import { type Plan, entrance, plan as planRoll, words } from "./rolling";
import { rollColumn, show } from "./roll";
import { canAnimate, reduced } from "./tokens";

import "./motion.css";
import "./rolling.css";

/**
 * A figure that rolls (ADR 0009 motion). `text` is the finished text the server sent ("S$1,240", "12:30", "18 of 24",
 * "782 m"); it is shown exactly as it is. When it changes while the page is open, only the digits that changed roll:
 * up when the new text reads larger, down when smaller. The first time it is on the screen its digits roll up from 0,
 * once. A digit that arrives while another is rolling continues from where it is.
 *
 * The idea is the odometer of Florian Höller's number-ticker (affectui, MIT, https://github.com/flohoeller/affectui);
 * this is written for text that is already formatted, never formats or works out a number, and moves only transforms.
 *
 * Reading: the text is in the page once, as ordinary text, from the first render; what is drawn is made from
 * `data-c` attributes and hidden from screen readers. Digits are tabular, so nothing around the figure moves, and a
 * column is clipped to its own line only while a digit passes through it. Under reduced motion nothing rolls.
 */
export function RollingText({ text, className, style }: { text: string; className?: string; style?: CSSProperties }) {
  const root = useRef<HTMLSpanElement>(null);
  const shown = useRef<string | null>(null);
  const entered = useRef(false);
  const parts = words(text);

  // A change of text while the page is open.
  useLayoutEffect(() => {
    const host = root.current;
    if (!host) return;
    const before = shown.current;
    shown.current = text;
    if (before === null || before === text) return;
    const columns = columnsOf(host);
    const next = reduced() || !canAnimate(host) ? null : planRoll(before, text);
    for (const [id, col] of columns) {
      const change = next?.changes.find((c) => c.id === id);
      if (change && next) continue;
      show(col, Number(col.dataset.digit));
    }
    if (next) run(columns, next);
  }, [text]);

  // The first time it is on the screen: roll in from 0, once.
  useLayoutEffect(() => {
    const host = root.current;
    if (!host || entered.current || reduced() || !canAnimate(host) || typeof IntersectionObserver === "undefined") return;
    if (!/[0-9]/.test(host.textContent ?? "")) return;
    const go = () => {
      if (entered.current) return;
      entered.current = true;
      // The text may have changed while it waited: the plan is of what is there now.
      run(columnsOf(host), entrance(shown.current ?? text));
    };
    const r = host.getBoundingClientRect();
    const inView = r.width > 0 && r.bottom > 0 && r.top < (window.innerHeight || 0) && r.right > 0 && r.left < (window.innerWidth || 0);
    if (inView) {
      go();
      return;
    }
    const seen = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) {
        seen.disconnect();
        go();
      }
    });
    seen.observe(host);
    return () => seen.disconnect();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <span className={className ? `rt ${className}` : "rt"} style={style} ref={root}>
      <span className="sr-only rt-sr">{text}</span>
      <span className="rt-v" aria-hidden="true">
        {parts.map((w) => {
          if (w.kind === "space") return <span key={w.key} className="rt-t" data-c={w.text} />;
          const inner = !w.hasDigits ? [] : w.parts.map((p) =>
            p.kind === "digit" ? (
              <span key={p.id} className="rt-d" data-id={p.id} data-digit={p.digit}>
                <span className="rt-n" data-c={p.digit} />
              </span>
            ) : (
              <span key={p.key} className="rt-t" data-c={p.text} />
            ),
          );
          return w.hasDigits ? (
            <span key={w.key} className="rt-w">
              {inner}
            </span>
          ) : (
            <span key={w.key} className="rt-t" data-c={w.text} />
          );
        })}
      </span>
    </span>
  );
}

function columnsOf(host: HTMLElement): Map<string, HTMLElement> {
  const map = new Map<string, HTMLElement>();
  host.querySelectorAll<HTMLElement>(".rt-d").forEach((col) => map.set(col.dataset.id ?? "", col));
  return map;
}

function run(columns: Map<string, HTMLElement>, p: Plan) {
  p.changes.forEach((change, i) => {
    const col = columns.get(change.id);
    if (col) void rollColumn(col, change, p.direction, Math.min(i, 8) * 30);
  });
}
