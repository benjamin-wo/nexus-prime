/** Straight-line distances, worked out in the browser from places Google gave us. Google's
 * coordinates are never stored, so nothing here is saved. The same formula as
 * ``metres_between`` on the server (domain/places.py). The route drawing at the end is the other
 * way round: it draws a trip's stops from the coordinates Wikipedia gave them (Wikidata, CC0),
 * which are kept with the stops. */

export type Point = { lat: number; lng: number };

const EARTH_METRES = 6_371_000;

/** The great-circle distance between two points, in metres. */
export function metresBetween(a: Point, b: Point): number {
  const rad = (deg: number) => (deg * Math.PI) / 180;
  const la1 = rad(a.lat);
  const la2 = rad(b.lat);
  const dla = la2 - la1;
  const dln = rad(b.lng - a.lng);
  const h = Math.sin(dla / 2) ** 2 + Math.cos(la1) * Math.cos(la2) * Math.sin(dln / 2) ** 2;
  return 2 * EARTH_METRES * Math.asin(Math.sqrt(Math.min(1, h)));
}

/** "340 m" under a kilometre, else "1.2 km". */
export function distance(metres: number): string {
  return metres < 1000 ? `${Math.round(metres / 10) * 10} m` : `${(metres / 1000).toFixed(1)} km`;
}

export type Xy = { x: number; y: number };

/** The box a route is drawn in, and how far from its edges the points stay (room for labels). */
export type RouteBox = { width: number; height: number; padX?: number; padY?: number };

/** Longitudes as one continuous run: each is moved by whole turns to sit within 180 degrees of the one
 * before it, so a route from Auckland (174.8) to Honolulu (-157.9) goes on east to 202.1 instead of
 * jumping back across the whole map. */
export function unwrapLongitudes(points: Point[]): number[] {
  const out: number[] = [];
  for (const [i, p] of points.entries()) {
    if (i === 0) out.push(p.lng);
    else out.push(out[i - 1] + ((((p.lng - out[i - 1]) % 360) + 540) % 360) - 180);
  }
  return out;
}

/** Where a route's points fall in a box, in pixels, north up: an equirectangular map (longitude
 * shortened by the cosine of the mean latitude, so a degree east is not drawn as long as a degree
 * north away from the equator), fitted to the box inside its padding with the aspect kept and
 * centred. One point, or points that are all the same, sit in the middle; points in a line use the
 * box's long side. Crossing the antimeridian is the short way round. */
export function projectRoute(points: Point[], box: RouteBox): Xy[] {
  if (points.length === 0) return [];
  const padX = box.padX ?? 0;
  const padY = box.padY ?? padX;
  const innerW = Math.max(0, box.width - 2 * padX);
  const innerH = Math.max(0, box.height - 2 * padY);
  const lngs = unwrapLongitudes(points);
  const meanLat = points.reduce((sum, p) => sum + p.lat, 0) / points.length;
  const k = Math.max(0.05, Math.cos((meanLat * Math.PI) / 180));
  const flat = points.map((p, i) => ({ x: lngs[i] * k, y: -p.lat }));
  const xs = flat.map((p) => p.x);
  const ys = flat.map((p) => p.y);
  const [minX, maxX, minY, maxY] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  const spanX = maxX - minX;
  const spanY = maxY - minY;
  const EPS = 1e-9;
  const scale = spanX < EPS && spanY < EPS ? 0 : Math.min(spanX < EPS ? Infinity : innerW / spanX, spanY < EPS ? Infinity : innerH / spanY);
  const midX = padX + innerW / 2;
  const midY = padY + innerH / 2;
  return flat.map((p) => ({
    x: midX + (p.x - (minX + maxX) / 2) * scale,
    y: midY + (p.y - (minY + maxY) / 2) * scale,
  }));
}

/** Points moved apart until none is closer than `min` to another (two stops 40 km apart fall a pixel or two
 * from each other on a wide route): each close pair is pushed along the line between them, half each, and
 * a pair on the very same spot is pushed apart sideways, the earlier to the left. The order is kept and
 * every point stays inside the box, `margin` from its edges. */
export function spreadPoints(points: Xy[], min: number, box: { width: number; height: number }, margin = 8): Xy[] {
  const out = points.map((p) => ({ ...p }));
  const clamp = (p: Xy) => {
    p.x = Math.min(Math.max(p.x, margin), Math.max(margin, box.width - margin));
    p.y = Math.min(Math.max(p.y, margin), Math.max(margin, box.height - margin));
  };
  for (const p of out) clamp(p);
  for (let pass = 0; pass < 40; pass++) {
    let moved = false;
    for (let i = 0; i < out.length; i++) {
      for (let j = i + 1; j < out.length; j++) {
        const dx = out[j].x - out[i].x;
        const dy = out[j].y - out[i].y;
        const d = Math.hypot(dx, dy);
        if (d >= min - 1e-6) continue;
        const [ux, uy] = d < 1e-6 ? [1, 0] : [dx / d, dy / d];
        const push = (min - d) / 2 + 0.01;
        out[i].x -= ux * push;
        out[i].y -= uy * push;
        out[j].x += ux * push;
        out[j].y += uy * push;
        clamp(out[i]);
        clamp(out[j]);
        moved = true;
      }
    }
    if (!moved) break;
  }
  return out;
}
