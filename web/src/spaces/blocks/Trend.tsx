import type { BlockProps, TrendData } from "../types";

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

export function Trend({ data, onAction }: BlockProps<"trend">) {
  const { points, target } = data;
  const n = points.length;
  const first = points[0];
  const latest = points[n - 1];
  const { pts, targetY } = n > 0 ? layout(data) : { pts: [] as Pt[], targetY: target ? H / 2 : null };
  const line = pts.map((p, i) => `${i ? "L" : "M"}${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join("");
  const lastPt = pts[n - 1];
  const showGap = n > 0 && targetY !== null && Math.abs(lastPt.y - targetY) > 14;
  const says = n >= 2 ? verdict(data) : null;

  return (
    <div className="trend">
      <div className="trend-head">
        <p className="trend-measure">
          {data.measure}
          {data.unit ? `, in ${data.unit}` : ""}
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

      {n === 0 && (
        <div className="trend-ends">
          <div className="trend-end">
            <span className="trend-label">No results yet</span>
          </div>
        </div>
      )}
      {n === 1 && (
        <div className="trend-ends">
          <div className="trend-end">
            <span className="trend-label">One result so far</span>
            <span className="trend-figure" data-long={first.value.text.length > 9 || undefined}>{first.value.text}</span>
            <span className="trend-date">{first.dateText}</span>
          </div>
        </div>
      )}
      {n >= 2 && (
        <div className="trend-ends">
          <div className="trend-end">
            <span className="trend-label">First</span>
            <span className="trend-figure" data-long={first.value.text.length > 9 || undefined}>{first.value.text}</span>
            <span className="trend-date">{first.dateText}</span>
          </div>
          <div className="trend-end" data-side="latest">
            <span className="trend-label">Latest</span>
            <span className="trend-figure" data-long={latest.value.text.length > 9 || undefined}>{latest.value.text}</span>
            <span className="trend-date">{latest.dateText}</span>
          </div>
        </div>
      )}

      <svg className="trend-svg" viewBox={`0 0 ${W} ${H}`} aria-hidden="true" focusable="false">
        {[0.25, 0.5, 0.75].map((f) => (
          <line key={f} className="trend-grid" x1={0} x2={W} y1={H * f} y2={H * f} />
        ))}
        {targetY !== null && <line className="trend-target" x1={0} x2={W} y1={targetY} y2={targetY} />}
        {n === 0 && <path className="trend-hope" d={`M${PAD_X} ${H - 28}C110 ${H - 30} 170 40 ${W - PAD_X} 44`} />}
        {showGap && targetY !== null && <line className="trend-gap" x1={lastPt.x} x2={lastPt.x} y1={lastPt.y} y2={targetY} />}
        {n >= 2 && <path className="trend-line" d={line} />}
        {n >= 2 && n <= MAX_DOTS && pts.slice(1, -1).map((p, i) => <circle key={i} className="trend-dot" cx={p.x} cy={p.y} r={4} />)}
        {n >= 2 && <circle className="trend-first" cx={pts[0].x} cy={pts[0].y} r={6.5} />}
        {n >= 1 && <circle className="trend-latest" cx={lastPt.x} cy={lastPt.y} r={8} />}
      </svg>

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
