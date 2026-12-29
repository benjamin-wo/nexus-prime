import { describe, expect, it } from "vitest";

import { apply, invert, NONE, parseMatrix, same, without, type Box } from "./flip";

const box = (cx: number, cy: number, w = 100, h = 40): Box => ({ cx, cy, w, h });

describe("FLIP arithmetic", () => {
  it("inverts a move so the element looks where it was, and applying it back lands on the old box", () => {
    const first = box(50, 20);
    const last = box(50, 140);
    const m = invert(first, last, false);
    expect(m).toEqual({ a: 1, d: 1, e: 0, f: -120 });
    expect(apply(last, m)).toEqual(first);
  });

  it("inverts a size change only when asked to scale", () => {
    const first = box(50, 20, 100, 40);
    const last = box(50, 20, 200, 80);
    expect(invert(first, last, false)).toMatchObject({ a: 1, d: 1 });
    expect(invert(first, last, true)).toMatchObject({ a: 0.5, d: 0.5 });
  });

  it("does not divide by a box with no size", () => {
    expect(invert(box(0, 0), box(0, 0, 0, 0), true)).toMatchObject({ a: 1, d: 1 });
  });

  it("recovers the natural box from one measured mid-flight", () => {
    const natural = box(60, 200, 120, 50);
    const m = { a: 0.5, d: 2, e: 10, f: -30 };
    const seen = apply(natural, m);
    const back = without(seen, m);
    expect(back.cx).toBeCloseTo(natural.cx);
    expect(back.cy).toBeCloseTo(natural.cy);
    expect(back.w).toBeCloseTo(natural.w);
    expect(back.h).toBeCloseTo(natural.h);
  });

  it("calls boxes the same when the eye could not tell", () => {
    expect(same(box(10, 10), box(10.4, 9.7))).toBe(true);
    expect(same(box(10, 10), box(11, 10))).toBe(false);
    expect(same(box(10, 10), box(10, 10, 100.6, 40))).toBe(false);
  });

  it("reads a computed matrix, and treats anything else as no transform", () => {
    expect(parseMatrix("matrix(1, 0, 0, 1, 12.5, -40)")).toEqual({ a: 1, d: 1, e: 12.5, f: -40 });
    expect(parseMatrix("matrix(0.5, 0, 0, 2, 0, 0)")).toMatchObject({ a: 0.5, d: 2 });
    expect(parseMatrix("none")).toEqual(NONE);
    expect(parseMatrix("matrix3d(1,2,3)")).toEqual(NONE);
  });
});
