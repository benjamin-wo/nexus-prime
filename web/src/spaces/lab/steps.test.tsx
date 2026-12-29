import { render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { allowMotion, stubAnimate } from "../motion/testing";
import { BLOCK_NAMES, LOOKS } from "../types";
import { LAB_BLOCKS } from "./registry";
import { STEPS, stepFor } from "./steps";

describe("the lab's changes to play", () => {
  let restore: () => void;
  let calls: ReturnType<typeof stubAnimate>["calls"];
  beforeEach(() => {
    ({ calls, restore } = stubAnimate());
    allowMotion(true);
  });
  afterEach(() => {
    restore();
    vi.unstubAllGlobals();
  });

  it("has a change for every block", () => {
    for (const name of BLOCK_NAMES) expect(STEPS[name].length, name).toBeGreaterThan(0);
    expect(stepFor("fill", "reached")?.name).toBe("reached");
    expect(stepFor("fill", "nope")?.name).toBe("more");
    expect(stepFor("nothing", null)).toBeNull();
  });

  for (const name of BLOCK_NAMES) {
    for (const step of STEPS[name]) {
      it(`${name} / ${step.name}: draws before and after, and the change makes something move`, () => {
        const block = LAB_BLOCKS.find((b) => b.name === name)!;
        const C = block.Component!;
        const { container, rerender } = render(<C look={LOOKS[0]} heading="x" data={step.before} />);
        const before = container.textContent;
        calls.length = 0;
        rerender(<C look={LOOKS[0]} heading="x" data={step.after} />);
        expect(container.textContent).not.toBe(before);
        expect(container.textContent).not.toMatch(/NaN|undefined/);
        // flags and list need real boxes to slide; every other block asks the browser to move something in jsdom too
        if (name !== "table" && name !== "layers" && name !== "notes" && name !== "list" && name !== "flags") expect(calls.length, "animations started").toBeGreaterThan(0);
      });
    }
  }
});
