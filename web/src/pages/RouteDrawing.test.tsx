import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { projectRoute, spreadPoints } from "../geo";
import { RouteDrawing, hasRoute, routePlaces } from "./RouteDrawing";
import { DOT, curvePath, curvePieces, labelText, labelWidth, placeLabels, sampleCurve } from "./routeLayout";
import { stopColor } from "./stopColor";

const stop = (name: string, lat: number | null | undefined, lon: number | null | undefined) => ({ name, start: "2026-01-01", end: "2026-01-02", lat, lon });
const JAPAN_AND_KOREA = [
  stop("Tokyo", 35.68, 139.69),
  stop("Kyoto", 35.01, 135.77),
  stop("Osaka", 34.69, 135.5),
  stop("Seoul", 37.57, 126.98),
  stop("Busan", 35.18, 129.08),
  stop("Taipei", 25.03, 121.57),
];

describe("which stops are drawn", () => {
  it("keeps the named stops that have a latitude and a longitude, each with its place in the order", () => {
    const places = routePlaces([stop("Tokyo", 35.68, 139.69), stop("Day trip", null, null), stop(" ", 1, 2), stop("Kyoto", 35.01, 135.77), stop("Nara", 34.7, undefined)]);
    expect(places.map((p) => [p.name, p.index])).toEqual([["Tokyo", 0], ["Kyoto", 3]]);
    expect(routePlaces(undefined)).toEqual([]);
  });

  it("needs two to be a route", () => {
    expect(hasRoute([stop("Tokyo", 35.68, 139.69)])).toBe(false);
    expect(hasRoute([stop("Tokyo", 35.68, 139.69), stop("Kyoto", null, null)])).toBe(false);
    expect(hasRoute([stop("Tokyo", 35.68, 139.69), stop("Kyoto", 35.01, 135.77)])).toBe(true);
  });
});

describe("the curve and the names", () => {
  it("is one smooth path through every point and none for fewer than two", () => {
    expect(curvePath([])).toBe("");
    expect(curvePath([{ x: 1, y: 2 }])).toBe("");
    expect(curvePath([{ x: 10, y: 10 }, { x: 110, y: 10 }])).toMatch(/^M10 10C[\d. -]+ 110 10$/);
    const three = curvePath([{ x: 10, y: 10 }, { x: 60, y: 40 }, { x: 110, y: 20 }]);
    expect(three.startsWith("M10 10C")).toBe(true);
    expect(three.match(/C/g)).toHaveLength(2);
    expect(three.endsWith("110 20")).toBe(true);
    expect(curvePath([{ x: 5, y: 5 }, { x: 5, y: 5 }])).toBe("M5 5C5 5 5 5 5 5"); // the same place twice: a point, not NaN
  });

  it("cuts a long name and keeps a short one", () => {
    expect(labelText("  Kyoto ")).toBe("Kyoto");
    expect(labelText("Kuala Lumpur city centre")).toBe("Kuala Lumpur city centre");
    expect(labelText("Kuala Lumpur city centre", 14)).toBe("Kuala Lumpur\u2026");
    expect(Array.from(labelText("Abcdefghijklmnopqrstuvwxyz"))).toHaveLength(24);
    expect(labelText("Kuala Lumpur city centre", 9).endsWith("…")).toBe(true);
  });

  const box = { width: 358, height: 140 };
  const rect = (spot: { x: number; y: number; anchor: string }, text: string) => {
    const w = labelWidth(text);
    const x0 = spot.anchor === "middle" ? spot.x - w / 2 : spot.anchor === "start" ? spot.x : spot.x - w;
    return { x0, x1: x0 + w, y0: spot.y - 11, y1: spot.y + 3 };
  };

  it("alternates above and below, and stays inside the box", () => {
    const xy = projectRoute([{ lat: 35, lng: 139 }, { lat: 35.5, lng: 135 }, { lat: 34.7, lng: 130 }], { ...box, padX: 56, padY: 21 });
    const spots = placeLabels(xy, ["Tokyo", "Kyoto", "Osaka"], box, sampleCurve(xy));
    expect(spots.map((s) => s.side)).toEqual(["above", "below", "above"]);
    spots.forEach((s, i) => {
      const r = rect(s, ["Tokyo", "Kyoto", "Osaka"][i]);
      expect(r.x0).toBeGreaterThanOrEqual(0);
      expect(r.x1).toBeLessThanOrEqual(box.width);
      expect(r.y0).toBeGreaterThanOrEqual(0);
      expect(r.y1).toBeLessThanOrEqual(box.height);
    });
  });

  it("moves a name to the side, or leaves it out, rather than draw it over another", () => {
    const real = routePlaces(JAPAN_AND_KOREA);
    const xy = spreadPoints(projectRoute(real.map((p) => p.point), { ...box, padX: 56, padY: 21 }), 10, box);
    const spots = placeLabels(xy, real.map((p) => p.name), box, sampleCurve(xy));
    const texts = spots.map((s) => s.text);
    const drawn = spots.map((s, i) => ({ r: rect(s, texts[i]), shown: s.shown })).filter((s) => s.shown);
    expect(drawn.length).toBeGreaterThanOrEqual(4);
    for (const [i, a] of drawn.entries()) {
      for (const b of drawn.slice(i + 1)) {
        const apart = a.r.x1 <= b.r.x0 || b.r.x1 <= a.r.x0 || a.r.y1 <= b.r.y0 || b.r.y1 <= a.r.y0;
        expect(apart).toBe(true);
      }
      // and none sits on a dot
      for (const p of xy) {
        const on = p.x + DOT > a.r.x0 && p.x - DOT < a.r.x1 && p.y + DOT > a.r.y0 && p.y - DOT < a.r.y1;
        expect(on).toBe(false);
      }
    }
  });

  it("places names for the same place twice without crashing or overlapping", () => {
    const same = [{ x: 180, y: 70 }, { x: 180, y: 70 }];
    const spots = placeLabels(same, ["Kyoto", "Kyoto"], box, []);
    expect(spots[0].side).toBe("above");
    expect(spots[1].side).toBe("below");
  });
});

// The eight-stop trip from the review: seven in Europe, then Kuala Lumpur far to the south east.
const EUROPE = [
  stop("London", 51.51, -0.13),
  stop("Paris", 48.86, 2.35),
  stop("Berlin", 52.52, 13.4),
  stop("Vienna", 48.21, 16.37),
  stop("Rome", 41.9, 12.5),
  stop("Barcelona", 41.39, 2.17),
  stop("Lisbon", 38.72, -9.14),
  stop("Kuala Lumpur city centre", 3.14, 101.69),
];
const BOX = { width: 358, height: 140 };
const europeXy = () =>
  spreadPoints(projectRoute(routePlaces(EUROPE).map((p) => p.point), { ...BOX, padX: 56, padY: 21 }), 10, BOX);

const cross = (a: { x: number; y: number }, b: { x: number; y: number }, c: { x: number; y: number }) => (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x);
const segmentsCross = (p: { x: number; y: number }, q: { x: number; y: number }, r: { x: number; y: number }, s: { x: number; y: number }) =>
  cross(p, q, r) * cross(p, q, s) < 0 && cross(r, s, p) * cross(r, s, q) < 0;

describe("the line never loops", () => {
  it("keeps every leg's curve from crossing itself or any other leg", () => {
    const samples = sampleCurve(europeXy(), 2);
    for (let i = 0; i < samples.length - 1; i++) {
      for (let j = i + 8; j < samples.length - 1; j++) {
        expect(segmentsCross(samples[i], samples[i + 1], samples[j], samples[j + 1])).toBe(false);
      }
    }
  });

  it("keeps each leg's control points between its stops, not past them", () => {
    for (const { a, c1, c2, b } of curvePieces(europeXy())) {
      const leg = Math.hypot(b.x - a.x, b.y - a.y);
      const along = (p: { x: number; y: number }) => ((p.x - a.x) * (b.x - a.x) + (p.y - a.y) * (b.y - a.y)) / (leg * leg);
      expect(along(c1)).toBeGreaterThanOrEqual(-1e-9);
      expect(along(c2)).toBeLessThanOrEqual(1 + 1e-9);
      expect(Math.hypot(c1.x - a.x, c1.y - a.y)).toBeLessThanOrEqual(0.4 * leg + 1e-6);
      expect(Math.hypot(c2.x - b.x, c2.y - b.y)).toBeLessThanOrEqual(0.4 * leg + 1e-6);
    }
  });

  it("draws a join where the route doubles back as a corner", () => {
    const pieces = curvePieces([{ x: 10, y: 50 }, { x: 150, y: 50 }, { x: 20, y: 56 }, { x: 160, y: 20 }]);
    expect(pieces[0].c2).toEqual({ x: 150, y: 50 }); // arriving at the turn
    expect(pieces[1].c1).toEqual({ x: 150, y: 50 }); // and leaving it
    expect(curvePath([{ x: 10, y: 50 }, { x: 150, y: 50 }, { x: 20, y: 56 }])).not.toMatch(/NaN/);
  });
});

describe("names and the line", () => {
  const rectOf = (s: { x: number; y: number; anchor: string; text: string }) => {
    const w = labelWidth(s.text);
    const x0 = s.anchor === "middle" ? s.x - w / 2 : s.anchor === "start" ? s.x : s.x - w;
    return { x0, x1: x0 + w, y0: s.y - 11, y1: s.y + 3 };
  };

  it("keeps every drawn name clear of the line", () => {
    const xy = europeXy();
    const curve = sampleCurve(xy, 2);
    const spots = placeLabels(xy, routePlaces(EUROPE).map((p) => p.name), BOX, curve);
    for (const s of spots.filter((s) => s.shown)) {
      const r = rectOf(s);
      expect(curve.some((q) => q.x > r.x0 && q.x < r.x1 && q.y > r.y0 && q.y < r.y1)).toBe(false);
    }
    const kl = spots[7];
    expect(kl.shown).toBe(true);
    expect(kl.text.startsWith("Kuala")).toBe(true); // cut only as far as it takes to clear the line
  });

  it("cuts a name only when no side has room for it whole", () => {
    const wide = { width: 358, height: 140 };
    const roomy = [{ x: 30, y: 70 }, { x: 200, y: 70 }];
    expect(placeLabels(roomy, ["Here", "Whole name here"], wide, sampleCurve(roomy))[1].text).toBe("Whole name here");
    const tight = { width: 100, height: 60 };
    const squeezed = [{ x: 20, y: 30 }, { x: 80, y: 30 }];
    const [, second] = placeLabels(squeezed, ["Here", "Whole name here"], tight, sampleCurve(squeezed));
    expect(second.text.endsWith("\u2026")).toBe(true);
  });
});

describe("dots that fall close together", () => {
  const apart = (a: { x: number; y: number }, b: { x: number; y: number }) => Math.hypot(a.x - b.x, a.y - b.y);

  it("are moved to at least 10px apart, in order, inside the box", () => {
    const out = spreadPoints([{ x: 100, y: 60 }, { x: 102, y: 61 }, { x: 102, y: 61 }, { x: 250, y: 20 }], 10, BOX);
    for (let i = 0; i < out.length; i++) {
      for (let j = i + 1; j < out.length; j++) expect(apart(out[i], out[j])).toBeGreaterThanOrEqual(9.99);
      expect(out[i].x).toBeGreaterThanOrEqual(0);
      expect(out[i].x).toBeLessThanOrEqual(BOX.width);
      expect(out[i].y).toBeGreaterThanOrEqual(0);
      expect(out[i].y).toBeLessThanOrEqual(BOX.height);
    }
    expect(out[0].x).toBeLessThan(out[1].x); // the earlier stop stays on the left
    expect(out[3]).toEqual({ x: 250, y: 20 }); // one already clear stays where it is
  });

  it("leaves points that are far enough apart exactly alone, and pushes along the line between a pair", () => {
    const far = [{ x: 20, y: 20 }, { x: 100, y: 90 }];
    expect(spreadPoints(far, 10, BOX)).toEqual(far);
    const [a, b] = spreadPoints([{ x: 100, y: 50 }, { x: 100, y: 54 }], 10, BOX);
    expect(a.x).toBeCloseTo(100);
    expect(b.x).toBeCloseTo(100);
    expect(b.y - a.y).toBeGreaterThanOrEqual(9.99);
  });

  it("keeps a pair at the edge inside the box", () => {
    const [a, b] = spreadPoints([{ x: 0, y: 0 }, { x: 1, y: 1 }], 10, BOX);
    expect(a.x).toBeGreaterThanOrEqual(0);
    expect(a.y).toBeGreaterThanOrEqual(0);
    expect(apart(a, b)).toBeGreaterThanOrEqual(9.99);
  });
});

describe("RouteDrawing", () => {
  it("is decorative, draws a line through the stops and a dot in each stop colour", () => {
    const { container } = render(<RouteDrawing stops={JAPAN_AND_KOREA.slice(0, 3)} />);
    const svg = container.querySelector("svg.route-drawing");
    expect(svg).toHaveAttribute("aria-hidden", "true");
    expect(svg).toHaveAttribute("focusable", "false");
    expect(container.querySelector("path.route-line")).toHaveAttribute("pathLength", "1");
    const dots = [...container.querySelectorAll("circle.route-dot")];
    expect(dots.map((d) => d.getAttribute("fill"))).toEqual([stopColor(0), stopColor(1), stopColor(2)]);
    expect([...container.querySelectorAll("text.route-label")].map((t) => t.textContent)).toEqual(["Tokyo", "Kyoto", "Osaka"]);
  });

  it("colours a stop by its place in the full order, even when earlier ones have no place", () => {
    const { container } = render(<RouteDrawing stops={[stop("Day trip", null, null), stop("Lisbon", 38.72, -9.14), stop("Porto", 41.15, -8.61)]} />);
    expect([...container.querySelectorAll("circle.route-dot")].map((d) => d.getAttribute("fill"))).toEqual([stopColor(1), stopColor(2)]);
  });

  it("draws two stops, and draws nothing for fewer than two", () => {
    const two = render(<RouteDrawing stops={[stop("Lisbon", 38.72, -9.14), stop("Porto", 41.15, -8.61)]} />);
    expect(two.container.querySelectorAll("circle")).toHaveLength(2);
    const one = render(<RouteDrawing stops={[stop("Lisbon", 38.72, -9.14), stop("Porto", null, null)]} />);
    expect(one.container.querySelector("svg")).toBeNull();
  });

  it("holds the points inside its box for a route across the antimeridian", () => {
    const { container } = render(<RouteDrawing stops={[stop("Auckland", -36.85, 174.76), stop("Honolulu", 21.31, -157.86)]} />);
    const [a, b] = [...container.querySelectorAll("circle")].map((c) => [Number(c.getAttribute("cx")), Number(c.getAttribute("cy"))]);
    expect(b[0]).toBeGreaterThan(a[0]);
    for (const [x, y] of [a, b]) {
      expect(x).toBeGreaterThan(0);
      expect(x).toBeLessThan(358);
      expect(y).toBeGreaterThan(0);
      expect(y).toBeLessThan(140);
    }
  });
});
