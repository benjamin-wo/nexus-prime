import { render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PIECES } from "../motion/Burst";
import { allowMotion, quietObserver, stubAnimate } from "../motion/testing";
import { BLOCK_NAMES, LOOKS } from "../types";
import { LAB_BLOCKS } from "./registry";
import { STEPS } from "./steps";

/**
 * The motion rules, checked for every block through the lab's own before and after states: nothing moves when a block
 * opens, nothing moves under reduced motion, the burst comes once and only when a target is newly reached, and the text
 * of a block is its final text from the first draw.
 */
let calls: ReturnType<typeof stubAnimate>["calls"];
let restore: () => void;

beforeEach(() => {
  ({ calls, restore } = stubAnimate());
  allowMotion(true);
  quietObserver();
});
afterEach(() => {
  restore();
  vi.unstubAllGlobals();
});

const component = (name: string) => LAB_BLOCKS.find((b) => b.name === name)!.Component!;
const dots = (c: HTMLElement) => c.querySelectorAll(".mo-dot").length;

describe("opening a block", () => {
  for (const name of BLOCK_NAMES) {
    it(`${name}: draws its finished text and starts no change animation`, () => {
      const C = component(name);
      const step = STEPS[name][0];
      const { container } = render(<C look={LOOKS[0]} heading="x" data={step.after} />);
      // entrances wait for the block to be in the window (never, in jsdom); a roll of changed digits is not started on load
      expect(calls.filter((c) => (c.el as HTMLElement).classList?.contains("rt-s"))).toHaveLength(0);
      expect(dots(container)).toBe(0);
      expect(container.textContent).not.toMatch(/undefined|NaN/);
    });
  }
});

describe("reduced motion", () => {
  for (const name of BLOCK_NAMES) {
    for (const step of STEPS[name]) {
      it(`${name} / ${step.name}: the change is drawn at once, with nothing animated and no burst`, () => {
        allowMotion(false);
        const C = component(name);
        const { container, rerender } = render(<C look={LOOKS[0]} heading="x" data={step.before} />);
        calls.length = 0;
        rerender(<C look={LOOKS[0]} heading="x" data={step.after} />);
        expect(calls.map((c) => `${(c.el as HTMLElement).className}`)).toEqual([]);
        expect(dots(container)).toBe(0);
        const final = render(<C look={LOOKS[0]} heading="x" data={step.after} />).container;
        expect(container.textContent).toBe(final.textContent);
      });
    }
  }
});

describe("the burst", () => {
  const reachedSteps = [
    ["trend", "reached"],
    ["fill", "reached"],
    ["race", "reached"],
  ] as const;

  for (const [name, stepName] of reachedSteps) {
    const step = STEPS[name].find((s) => s.name === stepName)!;
    it(`${name}: bursts once when the target is newly reached, not when it was already reached or on load`, () => {
      const C = component(name);
      const loaded = render(<C look={LOOKS[0]} heading="x" data={step.after} />);
      loaded.rerender(<C look={LOOKS[0]} heading="x" data={step.after} />);
      expect(dots(loaded.container)).toBe(0);
      loaded.unmount();

      const { container, rerender } = render(<C look={LOOKS[0]} heading="x" data={step.before} />);
      expect(dots(container)).toBe(0);
      rerender(<C look={LOOKS[0]} heading="x" data={step.after} />);
      expect(dots(container)).toBe(PIECES);
      rerender(<C look={LOOKS[0]} heading="x" data={{ ...(step.after as object) }} />); // the same data again
      expect(dots(container)).toBe(PIECES);
    });
  }

  for (const [name, stepName] of [["trend", "extends"], ["fill", "more"], ["race", "closer"]] as const) {
    it(`${name} / ${stepName}: no burst for a change that does not reach the target`, () => {
      const step = STEPS[name].find((s) => s.name === stepName)!;
      const C = component(name);
      const { container, rerender } = render(<C look={LOOKS[0]} heading="x" data={step.before} />);
      rerender(<C look={LOOKS[0]} heading="x" data={step.after} />);
      expect(dots(container)).toBe(0);
    });
  }
});

describe("what a change moves", () => {
  it("list: the tick springs and the row lifts", () => {
    const step = STEPS.list[0];
    const C = component("list");
    const { rerender } = render(<C look={LOOKS[0]} heading="x" data={step.before} />);
    calls.length = 0;
    rerender(<C look={LOOKS[0]} heading="x" data={step.after} />);
    const tick = calls.find((c) => (c.el as HTMLElement).classList.contains("blk-list-tick"));
    expect(tick?.keyframes.some((k) => "scale" in k)).toBe(true);
    const row = calls.find((c) => (c.el as HTMLElement).matches("li, [data-flip]") && c.options.composite === "add");
    expect(row).toBeTruthy();
  });

  it("table: a changed chip gets one wash layer that is removed when it ends, and its seat springs", () => {
    const step = STEPS.table[0];
    const C = component("table");
    const { container, rerender } = render(<C look={LOOKS[0]} heading="x" data={step.before} />);
    rerender(<C look={LOOKS[0]} heading="x" data={step.after} />);
    const washes = container.querySelectorAll(".mo-wash");
    expect(washes.length).toBe(2); // two people answered
    expect(calls.some((c) => (c.el as HTMLElement).classList.contains("tb-seat"))).toBe(true);
    for (const c of calls.filter((c) => (c.el as HTMLElement).classList.contains("mo-wash"))) c.finish();
    expect(container.querySelectorAll(".mo-wash")).toHaveLength(0);
  });

  it("table: the wash is never stronger than a tenth of the ink", () => {
    const step = STEPS.table[0];
    const C = component("table");
    const { rerender } = render(<C look={LOOKS[0]} heading="x" data={step.before} />);
    rerender(<C look={LOOKS[0]} heading="x" data={step.after} />);
    for (const c of calls.filter((c) => (c.el as HTMLElement).classList.contains("mo-wash"))) {
      for (const k of c.keyframes) expect(Number(k.opacity)).toBeLessThanOrEqual(0.1);
    }
  });

  it("trend: a new point extends the line and the figure rolls", () => {
    const step = STEPS.trend[0];
    const C = component("trend");
    const { container, rerender } = render(<C look={LOOKS[0]} heading="x" data={step.before} />);
    calls.length = 0;
    rerender(<C look={LOOKS[0]} heading="x" data={step.after} />);
    expect(container.querySelectorAll(".trend-dot, .trend-latest").length).toBeGreaterThan(0);
    expect(calls.some((c) => (c.el as HTMLElement).classList.contains("rt-s"))).toBe(true);
    expect(calls.length).toBeGreaterThan(1);
  });

  it("race: the runner is moved with a transform, and the trail with a stroke offset", () => {
    const step = STEPS.race[0];
    const C = component("race");
    const { rerender } = render(<C look={LOOKS[0]} heading="x" data={step.before} />);
    calls.length = 0;
    rerender(<C look={LOOKS[0]} heading="x" data={step.after} />);
    const props = new Set(calls.flatMap((c) => c.keyframes.flatMap((k) => Object.keys(k))).filter((p) => !["offset", "easing", "composite"].includes(p)));
    expect([...props].every((p) => ["transform", "opacity", "strokeDashoffset", "scale", "visibility", "clipPath"].includes(p))).toBe(true);
    expect(props.has("transform")).toBe(true);
  });

  it("every property any block animates is transform, opacity, scale, a stroke offset or a path", () => {
    const ok = new Set(["transform", "opacity", "strokeDashoffset", "scale", "visibility", "clipPath", "d", "translate", "offset", "easing", "composite"]);
    for (const name of BLOCK_NAMES) {
      const C = component(name);
      for (const step of STEPS[name]) {
        const { rerender, unmount } = render(<C look={LOOKS[0]} heading="x" data={step.before} />);
        calls.length = 0;
        rerender(<C look={LOOKS[0]} heading="x" data={step.after} />);
        for (const c of calls) for (const k of c.keyframes) for (const p of Object.keys(k)) expect(ok.has(p), `${name}/${step.name}: ${p}`).toBe(true);
        unmount();
      }
    }
  });
});
