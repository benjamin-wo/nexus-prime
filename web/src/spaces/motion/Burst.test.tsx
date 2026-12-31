import { render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Burst, PIECES, RUN_MS, dots } from "./Burst";
import { allowMotion, stubAnimate } from "./testing";

describe("dots", () => {
  it("makes the number asked for, the same each time, in the three mark colours", () => {
    const a = dots(PIECES, 0);
    expect(a).toHaveLength(PIECES);
    expect(dots(PIECES, 0)).toEqual(a);
    expect(new Set(a.map((d) => d.mark))).toEqual(new Set([1, 2, 3]));
  });

  it("is about thirty pieces, each big enough to see on a phone, round ones and chips both", () => {
    expect(PIECES).toBeGreaterThanOrEqual(28);
    expect(PIECES).toBeLessThanOrEqual(36);
    const a = dots(PIECES, 0);
    for (const d of a) expect(Math.max(d.w, d.h)).toBeGreaterThanOrEqual(12);
    expect(a.some((d) => d.round) && a.some((d) => !d.round)).toBe(true);
  });

  it("stays inside the reach it is given", () => {
    for (const side of [-1, 0, 1] as const) for (const d of dots(PIECES, side, 80)) expect(Math.hypot(d.dx, d.dy)).toBeLessThanOrEqual(80.001);
  });

  it("throws toward the rest of the block from an edge, never off it", () => {
    for (const d of dots(PIECES, 1)) expect(d.dx).toBeGreaterThan(-12); // figure on the left: dots go right, at most a hair back
    for (const d of dots(PIECES, -1)) expect(d.dx).toBeLessThan(12); // on the right: dots go left
    const middle = dots(PIECES, 0);
    expect(middle.some((d) => d.dx < 0) && middle.some((d) => d.dx > 0)).toBe(true);
  });
});

describe("Burst", () => {
  let calls: ReturnType<typeof stubAnimate>["calls"];
  let restore: () => void;
  beforeEach(() => {
    ({ calls, restore } = stubAnimate());
    allowMotion(true);
  });
  afterEach(() => {
    restore();
    vi.unstubAllGlobals();
  });

  it("does nothing on load", () => {
    const { container } = render(<Burst fire={0} />);
    expect(calls).toHaveLength(0);
    expect(container.querySelectorAll(".mo-dot")).toHaveLength(0);
  });

  it("plays once for each step up, in the look's mark colours, and leaves nothing when it ends", () => {
    const { container, rerender } = render(<Burst fire={0} />);
    rerender(<Burst fire={1} />);
    expect(calls).toHaveLength(PIECES);
    const dotsMade = Array.from(container.querySelectorAll<HTMLElement>(".mo-dot"));
    expect(dotsMade).toHaveLength(PIECES);
    for (const d of dotsMade) expect(d.style.background).toMatch(/var\(--look-mark-[123]\)/);
    for (const c of calls) {
      expect(c.options.duration).toBe(RUN_MS);
      expect(c.options.easing).toBe("linear"); // the clock is linear, so the pieces stay opaque for the first 60%
      const solid = c.keyframes.slice(0, -1).map((k) => k.opacity); // every step before the last (which has no offset: it is the end)
      expect(solid.every((o) => o === 1)).toBe(true);
      expect(c.keyframes.at(-2)?.offset).toBe(0.6);
      expect(c.keyframes[c.keyframes.length - 1].opacity).toBe(0);
    }
    rerender(<Burst fire={1} />); // a re-render with the same count is not another burst
    expect(calls).toHaveLength(PIECES);
    calls.forEach((c) => c.finish());
    expect(container.querySelectorAll(".mo-dot")).toHaveLength(0);
  });

  it("does not play under reduced motion", () => {
    allowMotion(false);
    const { container, rerender } = render(<Burst fire={0} />);
    rerender(<Burst fire={1} />);
    expect(calls).toHaveLength(0);
    expect(container.querySelectorAll(".mo-dot")).toHaveLength(0);
  });
});
