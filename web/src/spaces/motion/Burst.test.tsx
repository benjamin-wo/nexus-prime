import { render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Burst, dots } from "./Burst";
import { allowMotion, stubAnimate } from "./testing";

describe("dots", () => {
  it("makes the number asked for, the same each time, in the three mark colours", () => {
    const a = dots(16, 0);
    expect(a).toHaveLength(16);
    expect(dots(16, 0)).toEqual(a);
    expect(new Set(a.map((d) => d.mark))).toEqual(new Set([1, 2, 3]));
  });

  it("throws toward the rest of the block from an edge, never off it", () => {
    for (const d of dots(16, 1)) expect(d.dx).toBeGreaterThan(-12); // figure on the left: dots go right, at most a hair back
    for (const d of dots(16, -1)) expect(d.dx).toBeLessThan(12); // on the right: dots go left
    const middle = dots(16, 0);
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
    expect(calls).toHaveLength(16);
    const dotsMade = Array.from(container.querySelectorAll<HTMLElement>(".mo-dot"));
    expect(dotsMade).toHaveLength(16);
    for (const d of dotsMade) expect(d.style.background).toMatch(/var\(--look-mark-[123]\)/);
    rerender(<Burst fire={1} />); // a re-render with the same count is not another burst
    expect(calls).toHaveLength(16);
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
