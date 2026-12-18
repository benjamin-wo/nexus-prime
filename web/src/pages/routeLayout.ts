import type { Xy } from "../geo";

/** The pure half of the route drawing (RouteDrawing.tsx): the curve through the points and where each
 * stop's name goes. No React, so it is tested on its own. */

/** The size of a stop's name in the drawing, and a generous guess at how wide a letter is at that size
 * (the labels are placed before the font has measured anything, and a long guess only costs room). */
export const LABEL_SIZE = 12;
const LETTER = 0.58 * LABEL_SIZE;
const LABEL_HEIGHT = LABEL_SIZE + 2;
/** The radius of a stop's dot, and the gap between a dot and its name. */
export const DOT = 4.5;
const GAP = 6;
/** The longest a name is drawn when there is room, and the shorter lengths tried when there is not. */
export const MAX_LABEL = 24;
const SHORTER = [14, 9];

/** A stop's name as it is drawn: one line, cut with an ellipsis when longer than `max`. */
export function labelText(name: string, max = MAX_LABEL): string {
  const one = name.replace(/\s+/g, " ").trim();
  const chars = Array.from(one);
  return chars.length > max ? `${chars.slice(0, max - 1).join("").trimEnd()}…` : one;
}

export const labelWidth = (text: string) => Array.from(text).length * LETTER;

const round = (n: number) => Math.round(n * 10) / 10;

/** One cubic piece of the curve: from `a` to `b` by way of the two control points. */
export type Piece = { a: Xy; c1: Xy; c2: Xy; b: Xy };

/** A turn of more than this many degrees at a stop (the route doubling back) is drawn as a corner, not
 * a curve, so the line can't loop. */
const REVERSAL = 150;

const dot = (a: Xy, b: Xy) => a.x * b.x + a.y * b.y;
const sub = (a: Xy, b: Xy): Xy => ({ x: a.x - b.x, y: a.y - b.y });
const len = (a: Xy) => Math.hypot(a.x, a.y);

/** The route as cubic pieces, one per leg: a centripetal Catmull-Rom curve (it can't make loops or cusps
 * the way the uniform one does), each control point kept short of the leg's length and never pointing back
 * past its own stop, and a straight start or finish where the route doubles back. Two points are one soft
 * bow, so the line is not ruled. */
export function curvePieces(points: Xy[]): Piece[] {
  if (points.length < 2) return [];
  if (points.length === 2) {
    const [a, b] = points;
    const l = len(sub(b, a));
    const bow = Math.min(14, l * 0.12);
    const nx = l > 0 ? -(b.y - a.y) / l : 0;
    const ny = l > 0 ? (b.x - a.x) / l : 0;
    const mid = { x: (a.x + b.x) / 2 + nx * bow, y: (a.y + b.y) / 2 + ny * bow };
    // The quadratic through that middle, as a cubic.
    return [{ a, b, c1: { x: a.x + (2 / 3) * (mid.x - a.x), y: a.y + (2 / 3) * (mid.y - a.y) }, c2: { x: b.x + (2 / 3) * (mid.x - b.x), y: b.y + (2 / 3) * (mid.y - b.y) } }];
  }
  const at = (i: number) => points[Math.min(points.length - 1, Math.max(0, i))];
  const turn = (p: Xy, q: Xy, r: Xy) => {
    const [u, v] = [sub(q, p), sub(r, q)];
    const [lu, lv] = [len(u), len(v)];
    if (lu < 1e-6 || lv < 1e-6) return 0;
    return (Math.acos(Math.max(-1, Math.min(1, dot(u, v) / (lu * lv)))) * 180) / Math.PI;
  };
  const pieces: Piece[] = [];
  for (let i = 0; i < points.length - 1; i++) {
    const [p0, p1, p2, p3] = [at(i - 1), at(i), at(i + 1), at(i + 2)];
    const leg = len(sub(p2, p1));
    const d1 = Math.sqrt(len(sub(p1, p0)));
    const d2 = Math.sqrt(leg);
    const d3 = Math.sqrt(len(sub(p3, p2)));
    // A control point of the centripetal curve (alpha 0.5) at `anchor`, towards the next stop; `dPrev` and `dLeg`
    // are the square roots of the lengths of the leg before the anchor and of this one.
    const control = (anchor: Xy, next: Xy, away: Xy, dPrev: number, dLeg: number): Xy => {
      if (dPrev < 1e-6 || dLeg < 1e-6) return anchor;
      const k = 3 * dPrev * (dPrev + dLeg);
      const w = 2 * dPrev * dPrev + 3 * dPrev * dLeg + dLeg * dLeg;
      return {
        x: (dPrev * dPrev * next.x - dLeg * dLeg * away.x + w * anchor.x) / k,
        y: (dPrev * dPrev * next.y - dLeg * dLeg * away.y + w * anchor.y) / k,
      };
    };
    const limit = (anchor: Xy, c: Xy, along: Xy): Xy => {
      const v = sub(c, anchor);
      const l = len(v);
      if (l < 1e-6 || dot(v, along) <= 0) return anchor; // never back past its own stop
      const cap = 0.4 * leg;
      return l > cap ? { x: anchor.x + (v.x * cap) / l, y: anchor.y + (v.y * cap) / l } : c;
    };
    const first = i === 0;
    const last = i === points.length - 2;
    const c1 = !first && turn(p0, p1, p2) > REVERSAL ? p1 : limit(p1, control(p1, p2, p0, d1, d2), sub(p2, p1));
    const c2 = !last && turn(p1, p2, p3) > REVERSAL ? p2 : limit(p2, control(p2, p1, p3, d3, d2), sub(p1, p2));
    pieces.push({ a: p1, c1, c2, b: p2 });
  }
  return pieces;
}

/** The SVG path for the route: a straight "M" with no pieces for fewer than two points. */
export function curvePath(points: Xy[]): string {
  const pieces = curvePieces(points);
  if (pieces.length === 0) return "";
  const pt = (p: Xy) => `${round(p.x)} ${round(p.y)}`;
  return `M${pt(pieces[0].a)}` + pieces.map((p) => `C${pt(p.c1)} ${pt(p.c2)} ${pt(p.b)}`).join("");
}

/** Points along the curve, about `step` pixels apart (or fewer on a short leg): the line as the labels see it. */
export function sampleCurve(points: Xy[], step = 3): Xy[] {
  const out: Xy[] = [];
  for (const { a, c1, c2, b } of curvePieces(points)) {
    const n = Math.max(4, Math.ceil((len(sub(c1, a)) + len(sub(c2, c1)) + len(sub(b, c2))) / step));
    for (let s = 0; s <= n; s++) {
      const t = s / n;
      const u = 1 - t;
      out.push({
        x: u * u * u * a.x + 3 * u * u * t * c1.x + 3 * u * t * t * c2.x + t * t * t * b.x,
        y: u * u * u * a.y + 3 * u * u * t * c1.y + 3 * u * t * t * c2.y + t * t * t * b.y,
      });
    }
  }
  return out;
}

export type Side = "above" | "below" | "right" | "left" | "above-right" | "above-left" | "below-right" | "below-left";
export type LabelSpot = { x: number; y: number; anchor: "start" | "middle" | "end"; side: Side; shown: boolean; text: string };
type Rect = { x0: number; y0: number; x1: number; y1: number };

const overlap = (a: Rect, b: Rect) => a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1;

/** A side's score when the name sits on the line (worse than any side that is clear, better than one
 * that overlaps another name or leaves the box). A name with no clear side at all is left out. */
const ON_LINE = 500;
const BLOCKED = 1000;

/** Where each name goes (its text, position and anchor), in the box. Names alternate above and below their
 * dot, clamped to stay inside the box; where that would sit on another name, a dot or the line, the other
 * sides are tried (the other of above and below, right, left, then the corners), and only when no side is
 * clear is the name cut shorter and tried again. A name that fits nowhere is left out rather than drawn
 * over another name, a dot or the line. `curve` is the line as points along it (sampleCurve). */
export function placeLabels(points: Xy[], names: string[], box: { width: number; height: number }, curve: Xy[] = []): LabelSpot[] {
  const margin = 3;
  const placed: Rect[] = [];
  const dots: Rect[] = points.map((p) => ({ x0: p.x - DOT - 1, y0: p.y - DOT - 1, x1: p.x + DOT + 1, y1: p.y + DOT + 1 }));
  return points.map((p, i) => {
    const first: Side = i % 2 === 0 ? "above" : "below";
    const order: Side[] = [first, first === "above" ? "below" : "above", "right", "left", "above-right", "above-left", "below-right", "below-left"];
    let best: { spot: LabelSpot; rect: Rect; score: number } | null = null;
    for (const max of [MAX_LABEL, ...SHORTER]) {
      const text = labelText(names[i], max);
      const w = labelWidth(text);
      for (const [rank, side] of order.entries()) {
        let x0: number;
        let y0: number;
        let anchor: LabelSpot["anchor"] = "middle";
        if (side === "above" || side === "below") {
          x0 = Math.min(Math.max(p.x - w / 2, margin), box.width - margin - w);
          y0 = side === "above" ? p.y - DOT - GAP - LABEL_HEIGHT + 2 : p.y + DOT + GAP - 2;
        } else if (side === "right" || side === "left") {
          y0 = p.y - LABEL_HEIGHT / 2;
          x0 = side === "right" ? p.x + DOT + GAP : p.x - DOT - GAP - w;
          anchor = side === "right" ? "start" : "end";
        } else {
          const right = side.endsWith("right");
          y0 = side.startsWith("above") ? p.y - DOT - LABEL_HEIGHT + 1 : p.y + DOT - 1;
          x0 = right ? p.x + DOT + 2 : p.x - DOT - 2 - w;
          anchor = right ? "start" : "end";
        }
        const rect = { x0, y0, x1: x0 + w, y1: y0 + LABEL_HEIGHT };
        const outside = rect.x0 < margin - 0.5 || rect.x1 > box.width - margin + 0.5 || rect.y0 < margin - 0.5 || rect.y1 > box.height - margin + 0.5;
        const hits = placed.filter((r) => overlap(r, rect)).length + dots.filter((r, j) => j !== i && overlap(r, rect)).length;
        // The line anywhere along the name (a little clear of it each side) rules a side out as long as another is clear.
        const onLine = curve.some((q) => q.x > rect.x0 - 1.5 && q.x < rect.x1 + 1.5 && q.y > rect.y0 - 1.5 && q.y < rect.y1 + 1.5);
        const score = (outside ? BLOCKED : 0) + hits * BLOCKED + (onLine ? ON_LINE : 0) + rank;
        const x = anchor === "middle" ? rect.x0 + w / 2 : anchor === "start" ? rect.x0 : rect.x1;
        const spot: LabelSpot = { x, y: rect.y0 + LABEL_SIZE - 1, anchor, side, shown: score < ON_LINE, text };
        if (!best || score < best.score) best = { spot, rect, score };
      }
      if (best && best.score < ON_LINE) break; // a clear side at this length: no need to cut the name
    }
    const chosen = best!;
    if (chosen.spot.shown) placed.push(chosen.rect);
    return chosen.spot;
  });
}
