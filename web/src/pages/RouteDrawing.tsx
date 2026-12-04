import { useLayoutEffect, useRef, useState } from "react";

import type { TripStop } from "../api";
import { type Point, projectRoute, spreadPoints } from "../geo";
import { curvePath, DOT, LABEL_SIZE, placeLabels, sampleCurve } from "./routeLayout";
import { stopColor } from "./TripBits";

type Located = Pick<TripStop, "name" | "lat" | "lon">;

/** A trip's stops that have a place: named, with a latitude and longitude, each keeping its place in the
 * full order (so its colour matches the stops row). */
export function routePlaces(stops: Located[] | null | undefined): { name: string; index: number; point: Point }[] {
  const out: { name: string; index: number; point: Point }[] = [];
  for (const [index, s] of (stops ?? []).entries()) {
    const name = s.name.trim();
    if (name && typeof s.lat === "number" && typeof s.lon === "number" && Number.isFinite(s.lat) && Number.isFinite(s.lon)) {
      out.push({ name, index, point: { lat: s.lat, lng: s.lon } });
    }
  }
  return out;
}

/** Whether there are places enough to draw a route (two). */
export const hasRoute = (stops: Located[] | null | undefined) => routePlaces(stops).length >= 2;

/** Until the box has been measured (and in tests, which measure nothing): a phone card's size. */
const FALLBACK = { width: 358, height: 140 };
/** The closest two dots are drawn. */
const MIN_APART = 10;
const round = (n: number) => Math.round(n * 10) / 10;

/** A trip's route, drawn: a thin ink line through its stops in itinerary order, a dot per stop in its stop
 * colour and the stop's name small beside it, on a flat map fitted to the box. Decorative: `aria-hidden`,
 * the card's or page's own text names the trip. It fills its container (give that a size); the line draws
 * in over a moment the first time it is seen, and not at all with reduced motion. The places come from
 * Wikipedia (Wikidata, CC0), found in the background after the stops are saved. */
export function RouteDrawing({ stops, className = "" }: { stops: Located[] | null | undefined; className?: string }) {
  const ref = useRef<SVGSVGElement>(null);
  const [size, setSize] = useState(FALLBACK);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const measure = () => {
      const { width, height } = el.getBoundingClientRect();
      if (width > 0 && height > 0) setSize((old) => (Math.abs(old.width - width) < 0.5 && Math.abs(old.height - height) < 0.5 ? old : { width, height }));
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const watch = new ResizeObserver(measure);
    watch.observe(el);
    return () => watch.disconnect();
  }, []);

  const places = routePlaces(stops);
  if (places.length < 2) return null;
  // Room round the points for the names: most at the sides, a line's worth above and below.
  const padX = Math.min(56, size.width * 0.16);
  const padY = Math.min(21, size.height * 0.18);
  // Stops a few kilometres apart land on the same pixel: spread them so each dot and name can be seen.
  const xy = spreadPoints(
    projectRoute(
      places.map((p) => p.point),
      { ...size, padX, padY },
    ),
    MIN_APART,
    size,
  );
  const spots = placeLabels(xy, places.map((p) => p.name), size, sampleCurve(xy));
  return (
    <svg ref={ref} className={`route-drawing ${className}`.trim()} viewBox={`0 0 ${round(size.width)} ${round(size.height)}`} aria-hidden="true" focusable="false">
      <path className="route-line" d={curvePath(xy)} pathLength={1} />
      {places.map((p, i) => (
        <g key={p.index} className="route-stop" style={{ animationDelay: `${300 + i * 120}ms` }}>
          <circle className="route-dot" cx={xy[i].x} cy={xy[i].y} r={DOT} fill={stopColor(p.index)} />
          {spots[i].shown && (
            <text className="route-label" x={spots[i].x} y={spots[i].y} textAnchor={spots[i].anchor} fontSize={LABEL_SIZE}>
              {spots[i].text}
            </text>
          )}
        </g>
      ))}
    </svg>
  );
}
