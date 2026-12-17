import { describe, expect, it } from "vitest";

import { distance, metresBetween, projectRoute, unwrapLongitudes } from "./geo";

// Made-up points, a degree of latitude apart on the equator and beside the poles.
describe("metresBetween", () => {
  it("is zero for the same point", () => {
    expect(metresBetween({ lat: 10, lng: 20 }, { lat: 10, lng: 20 })).toBe(0);
  });

  it("measures a degree of latitude as about 111.2 km", () => {
    expect(metresBetween({ lat: 0, lng: 0 }, { lat: 1, lng: 0 })).toBeCloseTo(111195, -1);
  });

  it("shrinks a degree of longitude with the latitude", () => {
    const equator = metresBetween({ lat: 0, lng: 0 }, { lat: 0, lng: 1 });
    const north = metresBetween({ lat: 60, lng: 0 }, { lat: 60, lng: 1 });
    expect(equator).toBeCloseTo(111195, -1);
    expect(north / equator).toBeCloseTo(0.5, 2);
  });

  it("is the same either way round, and crosses the date line the short way", () => {
    const a = { lat: 12.5, lng: 179.5 };
    const b = { lat: 12.5, lng: -179.5 };
    expect(metresBetween(a, b)).toBeCloseTo(metresBetween(b, a), 6);
    expect(metresBetween(a, b)).toBeLessThan(120000);
  });

  it("goes half way round the world between opposite points", () => {
    expect(metresBetween({ lat: 0, lng: 0 }, { lat: 0, lng: 180 })).toBeCloseTo(Math.PI * 6371000, -1);
  });
});

describe("distance", () => {
  it("says metres to the nearest ten, then kilometres", () => {
    expect(distance(344)).toBe("340 m");
    expect(distance(1234)).toBe("1.2 km");
  });
});

describe("projectRoute", () => {
  const box = { width: 300, height: 100, padX: 20, padY: 10 };
  const inside = (pts: { x: number; y: number }[]) =>
    pts.every((p) => p.x >= box.padX - 1e-6 && p.x <= box.width - box.padX + 1e-6 && p.y >= box.padY - 1e-6 && p.y <= box.height - box.padY + 1e-6);

  it("draws nothing for no points and the middle for one", () => {
    expect(projectRoute([], box)).toEqual([]);
    expect(projectRoute([{ lat: 35, lng: 139 }], box)).toEqual([{ x: 150, y: 50 }]);
  });

  it("puts identical points in the middle, not at a corner", () => {
    const same = { lat: 48.85, lng: 2.35 };
    expect(projectRoute([same, same, same], box)).toEqual([{ x: 150, y: 50 }, { x: 150, y: 50 }, { x: 150, y: 50 }]);
  });

  it("keeps north up and east to the right, inside the padding", () => {
    const [kyoto, seoul] = projectRoute([{ lat: 35, lng: 135.8 }, { lat: 37.6, lng: 127 }], box);
    expect(seoul.y).toBeLessThan(kyoto.y);
    expect(seoul.x).toBeLessThan(kyoto.x);
    expect(inside([kyoto, seoul])).toBe(true);
  });

  it("keeps the aspect: a degree east is shorter than a degree north away from the equator", () => {
    const wide = { width: 600, height: 600, padX: 0, padY: 0 };
    const [a, b, c] = projectRoute([{ lat: 60, lng: 0 }, { lat: 60, lng: 10 }, { lat: 70, lng: 0 }], wide);
    const east = Math.hypot(b.x - a.x, b.y - a.y);
    const north = Math.hypot(c.x - a.x, c.y - a.y);
    // The mean latitude is 63.3, so ten degrees east is about cos(63.3) = 0.45 of ten degrees north.
    expect(east / north).toBeCloseTo(Math.cos((63.333 * Math.PI) / 180), 2);
  });

  it("fits the long side of the box and centres the short one", () => {
    const pts = projectRoute([{ lat: 0, lng: 0 }, { lat: 0, lng: 10 }], box);
    expect(pts[0]).toEqual({ x: 20, y: 50 });
    expect(pts[1].x).toBeCloseTo(280);
    expect(pts[1].y).toBe(50);
    const tall = projectRoute([{ lat: 0, lng: 0 }, { lat: 10, lng: 0 }], box);
    expect(tall[0].y).toBeCloseTo(90); // south at the bottom
    expect(tall[1].y).toBeCloseTo(10);
    expect(tall[0].x).toBe(150);
  });

  it("takes the short way across the antimeridian", () => {
    expect(unwrapLongitudes([{ lat: 0, lng: 174.76 }, { lat: 0, lng: -157.86 }])).toEqual([174.76, 202.14]);
    expect(unwrapLongitudes([{ lat: 0, lng: -170 }, { lat: 0, lng: 175 }])[1]).toBeCloseTo(-185);
    const [auckland, honolulu] = projectRoute([{ lat: -36.85, lng: 174.76 }, { lat: 21.31, lng: -157.86 }], box);
    expect(honolulu.x).toBeGreaterThan(auckland.x);
    expect(inside([auckland, honolulu])).toBe(true);
  });

  it("stays finite near the poles and in a box with no room", () => {
    const pole = projectRoute([{ lat: 89.9, lng: 0 }, { lat: 89.9, lng: 180 }], box);
    expect(pole.every((p) => Number.isFinite(p.x) && Number.isFinite(p.y))).toBe(true);
    const tight = projectRoute([{ lat: 0, lng: 0 }, { lat: 1, lng: 1 }], { width: 10, height: 10, padX: 20 });
    expect(tight.every((p) => Number.isFinite(p.x) && Number.isFinite(p.y))).toBe(true);
  });
});
