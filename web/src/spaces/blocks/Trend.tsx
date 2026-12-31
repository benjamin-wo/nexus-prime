import { useLayoutEffect, useRef } from "react";
import type { CSSProperties } from "react";

import { Burst } from "../motion/Burst";
import { RollingText } from "../motion/RollingText";
import { useEnter, useNewlyReached } from "../motion/hooks";
import { bezier, canAnimate, ms, reduced, token } from "../motion/tokens";
import { parseMatrix } from "../motion/flip";
import type { BlockProps, TrendData } from "../types";

import { repeatsHeading } from "./names";
import "./trend.css";

/**
 * Trend (spaces plan step 1.4): am I improving? One line through a measure's results, oldest to newest, with the
 * first and latest figures written large above it, a dashed line for the target and a dotted trail from the latest
 * result to that line. Up to 60 results; past about 16 the dots are left off and only the first and latest stay.
 *
 * Every word and figure is text the server finished (`Figure.text`, `dateText`, `change`). `value` and `date`
 * only place marks. Which way is better comes from `lowerIsBetter`; when the measure does not say (null), the
 * wording stays neutral.
 * With an `onAction`, a "Log" pill hands up `log_result` for the measure.
 *
 * Motion (shows what changed): the line draws itself once, when the block first comes into view, and its marks pop in as
 * it reaches them. When a result is added or changed the line extends from where it ended to the new point while the
 * rest settles to the new scale, and the marks travel with it. The two ends are RollingTexts. A target newly reached,
 * with the page open, bursts once from the latest figure. Reduced motion: all of it at once.
 */

const W = 340;
const H = 150;
const PAD_X = 16;
const PAD_TOP = 20;
const PAD_BOTTOM = 20;
const MAX_DOTS = 16;

type Pt = { x: number; y: number };

/** Where each result sits: by date when the dates differ, else evenly. Values are scaled to include the target. */
function layout(data: TrendData): { pts: Pt[]; targetY: number | null } {
  const { points, target } = data;
  const values = points.map((p) => p.value.value);
  if (target) values.push(target.value);
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const y = (v: number) => (hi === lo ? H / 2 : PAD_TOP + ((hi - v) / (hi - lo)) * (H - PAD_TOP - PAD_BOTTOM));
  const times = points.map((p) => Date.parse(p.date));
  const first = times[0];
  const last = times[times.length - 1];
  const byDate = times.every((t) => Number.isFinite(t)) && last > first;
  const n = points.length;
  const x = (i: number) => {
    if (n === 1) return W / 2;
    const f = byDate ? (times[i] - first) / (last - first) : i / (n - 1);
    return PAD_X + f * (W - 2 * PAD_X);
  };
  return { pts: points.map((p, i) => ({ x: x(i), y: y(p.value.value) })), targetY: target ? y(target.value) : null };
}

/** The path of a polyline through `pts`, padded with copies of its last point to `count` points so two lines of
 * different length have the same shape of path and can be played one into the other. */
function polyline(pts: Pt[], count = pts.length): string {
  const out: string[] = [];
  for (let i = 0; i < Math.max(count, pts.length); i++) {
    const p = pts[Math.min(i, pts.length - 1)];
    out.push(`${i ? "L" : "M"}${p.x.toFixed(1)} ${p.y.toFixed(1)}`);
  }
  return out.join("");
}

/** Whether the browser animates the `d` of a path (Chromium and Firefox do; where it does not, the line just changes). */
const canMorph = () => typeof CSS !== "undefined" && typeof CSS.supports === "function" && CSS.supports("d", 'path("M0 0L1 1")');

/** The latest result meets the target, in the direction the measure says is better. Nothing is said when it does not say. */
export function reachedTarget(data: TrendData): boolean {
  const { points, target, lowerIsBetter: lower } = data;
  if (points.length === 0 || target === null || lower === null) return false;
  const latest = points[points.length - 1].value.value;
  return lower ? latest <= target.value : latest >= target.value;
}

const capital = (s: string) => (s ? s[0].toUpperCase() + s.slice(1) : s);

type Verdict = { text: string; tone: "toward" | "away" | "flat" | "neutral" };

/** The sentence under the chart, from the server's words (`change`) and where the line is heading. */
function verdict(data: TrendData): Verdict {
  const { points, target, direction, change } = data;
  const latest = points[points.length - 1].value.value;
  const lower = data.lowerIsBetter;
  const moved = change ? `${capital(change)} since your first result.` : direction === "flat" || direction === null ? "No change since your first result." : "";
  const met = target !== null && lower !== null && (lower ? latest <= target.value : latest >= target.value);
  if (met) return { text: `${moved} That reaches your target.`.trim(), tone: direction === "flat" ? "flat" : "toward" };
  if (direction === "flat" || direction === null) return { text: moved, tone: "flat" };
  if (lower === null) return { text: moved, tone: "neutral" };
  const toward = lower ? direction === "down" : direction === "up";
  const words = target
    ? toward ? "Heading toward your target." : "Moving away from your target."
    : toward ? "Moving the right way." : "Moving the wrong way.";
  return { text: `${moved} ${words}`.trim(), tone: toward ? "toward" : "away" };
}

function Arrow({ direction }: { direction: TrendData["direction"] }) {
  const d = direction === "up" ? "M12 19V5M5 12l7-7 7 7" : direction === "down" ? "M12 5v14M5 12l7 7 7-7" : "M5 12h14M13 6l6 6-6 6";
  return (
    <svg className="trend-arrow-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path d={d} />
    </svg>
  );
}

/** How far along the line a mark is (0 to 1), for its turn to appear when the line first draws. */
const at = (p: Pt) => ({ "--p": Math.round((p.x / W) * 100) / 100 }) as CSSProperties;

function TrendFigures({ heading, data, onAction }: BlockProps<"trend">) {
  const { points, target } = data;
  const n = points.length;
  // Under a heading that is already the measure's name, the line beside Log says how many results there are instead.
  const named = repeatsHeading(heading, data.measure);
  const count = n === 0 ? "No results yet" : n === 1 ? "One result so far" : `${n} results`;
  const first = points[0];
  const latest = points[n - 1];
  const { pts, targetY } = n > 0 ? layout(data) : { pts: [] as Pt[], targetY: target ? H / 2 : null };
  const line = pts.map((p, i) => `${i ? "L" : "M"}${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join("");
  const lastPt = pts[n - 1];
  const showGap = n > 0 && targetY !== null && Math.abs(lastPt.y - targetY) > 14;
  const says = n >= 2 ? verdict(data) : null;
  const [rootRef, enter] = useEnter<HTMLDivElement>();
  const svg = useRef<SVGSVGElement>(null);
  const burst = useNewlyReached(reachedTarget(data));

  // A result added or changed: the line extends from its old end to the new point, the rest settling to the new scale,
  // and each mark travels with it. Every part moves on one clock (a sampled, eased one), so a change that arrives while
  // another is playing carries on from where each part is.
  const drawn = useRef<{ pts: Pt[]; targetY: number | null } | null>(null);
  const move = useRef<{ from: Pt[]; to: Pt[]; anim: Animation | null }>({ from: [], to: [], anim: null });
  useLayoutEffect(() => {
    const box = svg.current;
    const was = drawn.current;
    drawn.current = { pts, targetY };
    if (enter !== "in" || !box || !was || reduced() || !canAnimate(box)) return;
    if (n === 0 || was.pts.length === 0) return;
    const same = was.pts.length === pts.length && was.pts.every((p, i) => Math.abs(p.x - pts[i].x) < 0.05 && Math.abs(p.y - pts[i].y) < 0.05);
    const duration = ms(box, "--mo-dur-figure");
    const ease = bezier(token(box, "--mo-ease-out")) ?? ((t: number) => t);
    const run = move.current;
    // where each point is now, if a move is in flight
    let from = was.pts;
    if (run.anim && run.anim.playState === "running") {
      const t = Number(run.anim.effect?.getComputedTiming().progress ?? 1);
      const e = ease(Math.min(1, Math.max(0, t)));
      const len = Math.max(run.from.length, run.to.length);
      from = Array.from({ length: len }, (_, i) => {
        const a = run.from[Math.min(i, run.from.length - 1)];
        const b = run.to[Math.min(i, run.to.length - 1)];
        return { x: a.x + (b.x - a.x) * e, y: a.y + (b.y - a.y) * e };
      });
    }
    run.anim?.cancel();
    run.anim = null;
    if (same && was.targetY === targetY) return;

    const count = Math.max(from.length, pts.length);
    const start = Array.from({ length: count }, (_, i) => from[Math.min(i, from.length - 1)]);
    const end = Array.from({ length: count }, (_, i) => pts[Math.min(i, pts.length - 1)]);
    run.from = start;
    run.to = end;

    const lineEl = box.querySelector<SVGPathElement>(".trend-line");
    if (lineEl && canMorph() && n >= 2) {
      const frames: Keyframe[] = [];
      const steps = 14;
      for (let k = 0; k <= steps; k++) {
        const e = ease(k / steps);
        const at = start.map((a, i) => ({ x: a.x + (end[i].x - a.x) * e, y: a.y + (end[i].y - a.y) * e }));
        frames.push({ offset: k / steps, d: `path("${polyline(at)}")` });
      }
      run.anim = lineEl.animate(frames, { duration, easing: "linear" });
    }
    // marks: index by index, from the point they were at to the one they are at
    const marks = Array.from(box.querySelectorAll<SVGCircleElement>("circle[data-i]"));
    for (const c of marks) {
      const i = Number(c.dataset.i === "last" ? pts.length - 1 : c.dataset.i);
      const a = start[Math.min(i, start.length - 1)];
      const b = pts[i];
      if (!a || !b) continue;
      // a transform already running on the mark is where it is now
      const cur = parseMatrix(getComputedStyle(c).transform);
      const prev = was.pts[i];
      const visual = prev ? { x: prev.x + cur.e, y: prev.y + cur.f } : a;
      const fresh = i >= was.pts.length || !prev;
      if (typeof c.getAnimations === "function") c.getAnimations().forEach((x) => x.cancel());
      if (fresh && c.dataset.i !== "last") continue; // a mark that was not there pops in by its own CSS animation
      const dx = visual.x - b.x;
      const dy = visual.y - b.y;
      if (Math.abs(dx) < 0.05 && Math.abs(dy) < 0.05) continue;
      c.animate([{ transform: `translate3d(${dx}px, ${dy}px, 0)` }, { transform: "none" }], { duration, easing: token(box, "--mo-ease-out") });
    }
    // the target line slides to its new height, and the dotted link to it is drawn again
    const tl = box.querySelector<SVGLineElement>(".trend-target");
    if (tl && was.targetY !== null && targetY !== null && Math.abs(was.targetY - targetY) > 0.05) {
      tl.animate([{ transform: `translate3d(0, ${was.targetY - targetY}px, 0)` }, { transform: "none" }], { duration, easing: token(box, "--mo-ease-out") });
    }
    const gap = box.querySelector<SVGLineElement>(".trend-gap");
    gap?.animate([{ transform: "scaleY(0.2)" }, { transform: "none" }], { duration: ms(box, "--mo-dur-normal"), easing: token(box, "--mo-ease-out"), delay: duration * 0.4, fill: "backwards" });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enter, line, targetY]);

  return (
    <div className="trend" ref={rootRef} data-enter={enter}>
      <div className="trend-head">
        <p className="trend-measure">
          {named ? count : data.measure}
          {!named && data.unit ? `, in ${data.unit}` : ""}
        </p>
        {onAction && (
          <button
            type="button"
            className="trend-log"
            aria-label={`Log ${data.measure}`}
            onClick={() => onAction({ name: "log_result", itemId: data.itemId })}
          >
            Log
          </button>
        )}
      </div>

      {n === 0 && !named && (
        <div className="trend-ends">
          <div className="trend-end">
            <span className="trend-label">{count}</span>
          </div>
        </div>
      )}
      {n === 1 && (
        <div className="trend-ends">
          <div className="trend-end">
            {!named && <span className="trend-label">{count}</span>}
            <span className="trend-figure" data-long={first.value.text.length > 9 || undefined}>
              <RollingText text={first.value.text} />
            </span>
            <span className="trend-date">{first.dateText}</span>
          </div>
        </div>
      )}
      {n >= 2 && (
        <div className="trend-ends">
          <div className="trend-end">
            <span className="trend-label">First</span>
            <span className="trend-figure" data-long={first.value.text.length > 9 || undefined}>
              <RollingText text={first.value.text} />
            </span>
            <span className="trend-date">{first.dateText}</span>
          </div>
          <div className="trend-end" data-side="latest">
            <span className="trend-label">Latest</span>
            <span className="trend-figure" data-long={latest.value.text.length > 9 || undefined}>
              <RollingText text={latest.value.text} />
              <Burst fire={burst} />
            </span>
            <span className="trend-date">{latest.dateText}</span>
          </div>
        </div>
      )}

      {/* One result and no target is a dot on an empty chart: the figure above already says it. */}
      {(n !== 1 || target) && (
        <svg className="trend-svg" ref={svg} viewBox={`0 0 ${W} ${H}`} aria-hidden="true" focusable="false">
          {[0.25, 0.5, 0.75].map((f) => (
            <line key={f} className="trend-grid" x1={0} x2={W} y1={H * f} y2={H * f} />
          ))}
          {targetY !== null && <line className="trend-target" x1={0} x2={W} y1={targetY} y2={targetY} />}
          {n === 0 && <path className="trend-hope" d={`M${PAD_X} ${H - 28}C110 ${H - 30} 170 40 ${W - PAD_X} 44`} />}
          {showGap && targetY !== null && <line className="trend-gap" x1={lastPt.x} x2={lastPt.x} y1={lastPt.y} y2={targetY} />}
          {n >= 2 && <path className="trend-line" d={line} pathLength={1} />}
          {n >= 2 &&
            n <= MAX_DOTS &&
            pts.slice(1, -1).map((p, i) => <circle key={i} className="trend-dot" data-i={i + 1} style={at(p)} cx={p.x} cy={p.y} r={4} />)}
          {n >= 2 && <circle className="trend-first" data-i={0} style={at(pts[0])} cx={pts[0].x} cy={pts[0].y} r={6.5} />}
          {n >= 1 && <circle className="trend-latest" data-i="last" style={at(lastPt)} cx={lastPt.x} cy={lastPt.y} r={8} />}
        </svg>
      )}

      <ul className="trend-key">
        {n >= 2 && (
          <li>
            <i className="trend-swatch trend-swatch-line" aria-hidden="true" />
            <span className="trend-key-label">Your results</span>
          </li>
        )}
        {target && (
          <li>
            <i className="trend-swatch trend-swatch-target" aria-hidden="true" />
            <span className="trend-key-label">Target</span>
            <b className="trend-key-figure">{target.text}</b>
          </li>
        )}
      </ul>

      {n === 0 && <p className="trend-words">Log a result and your line starts here.</p>}
      {n === 1 && <p className="trend-words">Log another result to see which way it is heading.</p>}
      {says && says.text && (
        <p className="trend-words" data-tone={says.tone}>
          <span className="trend-arrow" data-tone={says.tone}>
            <Arrow direction={data.direction} />
          </span>
          <span>{says.text}</span>
        </p>
      )}

      {n > 0 && (
        <ol className="sr-only" aria-label="Results, oldest first">
          {points.map((p) => (
            <li key={p.itemId}>
              {p.dateText}: {p.value.text}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

/**
 * Numbers-free (ADR 0009, decision 7): a measure of the body is shown in words and a shape, never a figure. The server
 * sends no points and no target, only the way the line moved (`change`: "up", "down" or "no change"), how many
 * check-ins there are and whether a target is set. The arrow, the words and the log button are all there is, and
 * they are enough to keep the block useful rather than empty.
 */
function TrendWords({ heading, data, onAction }: BlockProps<"trend">) {
  const named = repeatsHeading(heading, data.measure);
  const checkIns = data.checkIns ?? 0;
  const direction = data.direction;
  const lower = data.lowerIsBetter;
  const toward = direction === null || direction === "flat" || lower === null ? null : lower ? direction === "down" : direction === "up";
  const tone = toward === null ? (direction === "flat" ? "flat" : "neutral") : toward ? "toward" : "away";
  const moved = direction === "up" ? "Heading up" : direction === "down" ? "Heading down" : direction === "flat" ? "Holding steady" : null;
  const count = checkIns === 0 ? "No check-ins yet" : checkIns === 1 ? "One check-in so far" : `${checkIns} check-ins`;
  const [rootRef, enter] = useEnter<HTMLDivElement>();
  return (
    <div className="trend" ref={rootRef} data-enter={enter} data-hidden="">
      <div className="trend-head">
        <p className="trend-measure">{named ? count : data.measure}</p>
        {onAction && (
          <button type="button" className="trend-log" aria-label={`Log ${data.measure}`} onClick={() => onAction({ name: "log_result", itemId: data.itemId })}>
            Log
          </button>
        )}
      </div>
      {!named && <p className="trend-label">{count}</p>}
      {moved && (
        <p className="trend-words" data-tone={tone}>
          <span className="trend-arrow" data-tone={tone}>
            <Arrow direction={direction} />
          </span>
          <span>
            {moved}.{toward === null ? "" : toward ? " The right way." : " Not the way you want."}
          </span>
        </p>
      )}
      <p className="trend-words">
        {data.targetSet ? "Your target is set. Your figures stay private while numbers are off." : "No target set. Your figures stay private while numbers are off."}
      </p>
      {checkIns === 0 && <p className="trend-words">Log a check-in and your line starts here.</p>}
    </div>
  );
}

export function Trend(props: BlockProps<"trend">) {
  return props.data.hidden ? <TrendWords {...props} /> : <TrendFigures {...props} />;
}
