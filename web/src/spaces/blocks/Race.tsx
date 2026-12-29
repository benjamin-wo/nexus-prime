import { useEffect, useRef, useState } from "react";

import type { BlockProps, RaceData } from "../types";

import "./race.css";

/**
 * Race (spaces plan step 1.4): how far from my target? A true-proportioned 400 m running track. The target is a
 * ghost runner on the finish line; the user's best result is a second runner, as many metres short of the line as
 * they would be when the target runner crosses it. A dotted trail joins the two. In the infield: the gap, large.
 * "Run the race" plays the race over about seven seconds and settles back.
 *
 * Everything written on the page is text the server finished (`Figure.text`, `gap`, `distance`). `value` only
 * places the runners. The one thing worked out here is course geometry (how many lap-lengths the gap is), never
 * money or a time, and the animation shows a lap count, not a clock, because a clock would mean formatting times.
 * With an `onAction`, a "Log" pill hands up `log_result` for the measure.
 */

// --- the track -----------------------------------------------------------------------------------------------
// A 400 m track: straights of 84.39 m and bends of radius 36.5 m, drawn at 1.6 units a metre. The lanes are
// drawn wider than real ones so two runners and a dotted trail are readable on a phone.
const K = 1.6;
const STRAIGHT = 84.39 * K;
const RADIUS = 36.5 * K;
const LANE = 8.3;
const LANES = 4;
const W = 340;
const H = 204;
const CX = W / 2;
const CY = H / 2;
const X0 = CX - STRAIGHT / 2;
const X1 = CX + STRAIGHT / 2;
const ARC = Math.PI * RADIUS;
const LAP_UNITS = 2 * STRAIGHT + 2 * ARC;
const LAP_METRES = 400;
const YOU_LANE = LANE * 1.5;
const GHOST_LANE = LANE * 0.5;
const DURATION = 7000;

/** The closed outline of lane line `o` units outside the inner edge. */
function lanePath(o: number): string {
  const r = RADIUS + o;
  return `M${X0} ${CY + r}H${X1}A${r} ${r} 0 0 0 ${X1} ${CY - r}H${X0}A${r} ${r} 0 0 0 ${X0} ${CY + r}Z`;
}

/** The point `metres` short of the finish line (on the bottom straight, running right), `o` units out. */
function pointAt(metres: number, o: number): [number, number] {
  const f = (((metres / LAP_METRES) % 1) + 1) % 1;
  let d = f * LAP_UNITS;
  const q = RADIUS + o;
  if (d < STRAIGHT) return [X1 - d, CY + q];
  d -= STRAIGHT;
  if (d < ARC) {
    const a = d / RADIUS;
    return [X0 - q * Math.sin(a), CY + q * Math.cos(a)];
  }
  d -= ARC;
  if (d < STRAIGHT) return [X0 + d, CY - q];
  d -= STRAIGHT;
  const a = d / RADIUS;
  return [X1 + q * Math.sin(a), CY - q * Math.cos(a)];
}

function trailPath(metres: number, o: number): string {
  const length = Math.min(metres, LAP_METRES);
  const steps = Math.max(8, Math.ceil((length / LAP_METRES) * 120));
  let d = "";
  for (let i = 0; i <= steps; i++) {
    const [x, y] = pointAt((length * i) / steps, o);
    d += `${i ? "L" : "M"}${x.toFixed(1)} ${y.toFixed(1)}`;
  }
  return d;
}

const CHEQUERS = Array.from({ length: LANES * 2 }, (_, r) => r);

// --- the course ----------------------------------------------------------------------------------------------

/** The course in metres, from the server; one lap if it is somehow not a positive number. */
const courseMetres = (data: RaceData) => (data.distanceMetres > 0 ? data.distanceMetres : LAP_METRES);

type Standing = "none" | "behind" | "level" | "ahead";

/** What is written in the middle of the track at rest: the gap as a distance, finished by the server. */
function infieldFor(standing: Standing, data: RaceData): { big: string; sub: string } {
  if (standing === "none") return { big: "No result yet", sub: `Target ${data.target.text}` };
  if (standing === "level") return { big: "Level", sub: "with your target" };
  if (data.gapDistance) return { big: data.gapDistance, sub: standing === "behind" ? "behind target" : "ahead of target" };
  return standing === "behind" ? { big: "Behind", sub: "target" } : { big: "Ahead", sub: "of target" };
}

function sizeFor(text: string): "l" | "m" | "s" {
  return text.length <= 7 ? "l" : text.length <= 12 ? "m" : "s";
}

const prefersReducedMotion = () =>
  typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function place(el: SVGCircleElement | null, metresShort: number, lane: number) {
  if (!el) return;
  const [x, y] = pointAt(metresShort, lane);
  el.setAttribute("cx", x.toFixed(1));
  el.setAttribute("cy", y.toFixed(1));
}

export function Race({ data, onAction }: BlockProps<"race">) {
  const { best, target } = data;
  const metres = courseMetres(data);
  const laps = Math.max(1, Math.ceil(metres / LAP_METRES - 1e-9));

  const standing: Standing =
    best === null ? "none" : best.value > target.value ? "behind" : best.value < target.value ? "ahead" : "level";
  const gap = typeof data.gapMetres === "number" && standing !== "level" ? Math.min(Math.abs(data.gapMetres), metres) : 0;

  // Who is where, in metres short of the finish line.
  const youShort = standing === "behind" ? gap : 0;
  const ghostShort = standing === "ahead" ? gap : 0;
  const [youX, youY] = pointAt(youShort, YOU_LANE);
  const [ghostX, ghostY] = pointAt(ghostShort, GHOST_LANE);
  const trailLane = standing === "ahead" ? GHOST_LANE : YOU_LANE;
  const showTrail = gap >= 1;
  const startsOffLine = metres % LAP_METRES > 0.5;

  const [playing, setPlaying] = useState(false);
  const [lap, setLap] = useState(1);
  const [run, setRun] = useState(0);
  const you = useRef<SVGCircleElement>(null);
  const ghost = useRef<SVGCircleElement>(null);
  const frame = useRef(0);
  useEffect(() => () => cancelAnimationFrame(frame.current), []);

  function play() {
    if (playing || best === null || best.value <= 0 || target.value <= 0 || prefersReducedMotion()) return;
    const end = Math.min(best.value, target.value);
    let t0: number | null = null;
    let shownLap = 1;
    setPlaying(true);
    setLap(1);
    const step = (now: number) => {
      t0 ??= now;
      const p = Math.min(1, (now - t0) / DURATION);
      place(you.current, metres - (metres * (p * end)) / best.value, YOU_LANE);
      place(ghost.current, metres - (metres * (p * end)) / target.value, GHOST_LANE);
      const nextLap = Math.min(laps, Math.floor((metres * p) / LAP_METRES) + 1);
      if (nextLap !== shownLap) {
        shownLap = nextLap;
        setLap(nextLap);
      }
      if (p < 1) frame.current = requestAnimationFrame(step);
      else {
        setPlaying(false);
        setRun((r) => r + 1); // new runner elements, back at their resting places
      }
    };
    frame.current = requestAnimationFrame(step);
  }

  const rest = infieldFor(standing, data);
  const big = playing ? (laps > 1 ? `Lap ${lap}` : "Go") : rest.big;
  const sub = playing ? (laps > 1 ? `of ${laps}` : "to the line") : rest.sub;
  const size = playing ? "m" : sizeFor(rest.big);

  const sentence =
    standing === "none"
      ? "Log a result to see how far you are from your target."
      : standing === "level"
        ? "Your best result is level with your target."
        : standing === "behind"
          ? data.gap
          : data.ahead;

  return (
    <div className="race">
      <p className="race-measure">{data.measure}</p>

      <div className="race-stage">
        <svg className="race-svg" viewBox={`0 0 ${W} ${H}`} aria-hidden="true" focusable="false">
          <path className="race-grass" d={lanePath(0)} />
          <path className="race-surface" d={lanePath(LANE * 2)} strokeWidth={LANE * LANES} />
          {Array.from({ length: LANES + 1 }, (_, i) => (
            <path key={i} className="race-lane" d={lanePath(LANE * i)} />
          ))}
          {startsOffLine && (
            <line
              className="race-start"
              x1={pointAt(metres, 0)[0]}
              y1={pointAt(metres, 0)[1]}
              x2={pointAt(metres, LANE * LANES)[0]}
              y2={pointAt(metres, LANE * LANES)[1]}
            />
          )}
          <g className="race-finish">
            {CHEQUERS.map((r) =>
              [0, 1].map((c) => (
                <rect
                  key={`${r}-${c}`}
                  className={(r + c) % 2 ? "race-chequer-a" : "race-chequer-b"}
                  x={X1 - LANE + c * (LANE / 2)}
                  y={CY + RADIUS + r * (LANE / 2)}
                  width={LANE / 2}
                  height={LANE / 2}
                />
              )),
            )}
          </g>
          {showTrail && (
            <path
              className="race-trail"
              data-standing={standing}
              data-running={playing || undefined}
              d={trailPath(gap, trailLane)}
            />
          )}
          <circle key={`ghost-${run}`} ref={ghost} className="race-runner race-ghost" cx={ghostX} cy={ghostY} r={8} />
          {best !== null && (
            <circle key={`you-${run}`} ref={you} className="race-runner race-you" cx={youX} cy={youY} r={10} />
          )}
        </svg>
        <div className="race-infield" data-size={size} data-standing={standing} aria-hidden={playing || undefined}>
          <span className="race-big">{big}</span>
          {sub && <span className="race-sub">{sub}</span>}
        </div>
      </div>

      <ul className="race-key">
        {best !== null && (
          <li>
            <i className="race-swatch race-swatch-you" aria-hidden="true" />
            <span className="race-key-label">You</span>
            <b className="race-key-figure">{best.text}</b>
          </li>
        )}
        <li>
          <i className="race-swatch race-swatch-ghost" aria-hidden="true" />
          <span className="race-key-label">Target</span>
          <b className="race-key-figure">{target.text}</b>
          <span className="race-key-label">for {data.distance}</span>
        </li>
      </ul>

      {sentence && <p className="race-words">{sentence}</p>}

      {(best !== null || onAction) && (
        <div className="race-actions">
          {best !== null && (
            <button type="button" className="race-run" aria-disabled={playing || undefined} onClick={play}>
              {playing ? "Racing…" : "Run the race"}
            </button>
          )}
          {onAction && (
            <button
              type="button"
              className="race-log"
              aria-label={`Log ${data.measure}`}
              onClick={() => onAction({ name: "log_result", itemId: data.itemId })}
            >
              Log
            </button>
          )}
        </div>
      )}

      {data.marks.length > 0 && (
        <ol className="sr-only" aria-label="Results, oldest first">
          {data.marks.map((m) => (
            <li key={m.itemId}>
              {m.label}: {m.time.text}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
