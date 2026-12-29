import { describe, expect, it } from "vitest";

import { BLOCKS, LAYOUT_LIMITS } from "../types";
import { LAYOUT_COUNT, LAYOUT_SEED, layoutProblems, makeLayout, rng, type Catalogue } from "./layouts";

const catalogue: Catalogue = Object.keys(BLOCKS).map((name) => ({
  name,
  examples: ["empty", "one", "typical", "full", "longest"].map((e) => ({ name: e, heading: `${name} ${e}` })),
}));
const known = Object.keys(BLOCKS);

describe("random layouts", () => {
  it("give the same numbers for the same seed", () => {
    const a = rng(7);
    const b = rng(7);
    expect([a(), a(), a()]).toEqual([b(), b(), b()]);
    expect(rng(7)()).not.toBe(rng(8)());
  });

  it("are valid by the rules of a layout, all thirty", () => {
    for (let i = 0; i < LAYOUT_COUNT; i++) {
      const layout = makeLayout(LAYOUT_SEED, i, catalogue);
      expect(layoutProblems(layout, known), `layout ${i}`).toEqual([]);
      expect(layout.blocks.length).toBeGreaterThanOrEqual(1);
      expect(layout.blocks.length).toBeLessThanOrEqual(LAYOUT_LIMITS.maxBlocks);
    }
  });

  it("repeat: the same seed and index give the same layout", () => {
    expect(makeLayout(LAYOUT_SEED, 5, catalogue)).toEqual(makeLayout(LAYOUT_SEED, 5, catalogue));
    expect(makeLayout(LAYOUT_SEED, 5, catalogue)).not.toEqual(makeLayout(LAYOUT_SEED, 6, catalogue));
  });

  it("vary in size and in look across the thirty", () => {
    const layouts = Array.from({ length: LAYOUT_COUNT }, (_, i) => makeLayout(LAYOUT_SEED, i, catalogue));
    expect(new Set(layouts.map((l) => l.look)).size).toBe(2);
    expect(new Set(layouts.map((l) => l.blocks.length)).size).toBeGreaterThan(3);
  });

  it("make a layout from a small catalogue, and report a bad one", () => {
    const one: Catalogue = [{ name: "list", examples: [{ name: "one", heading: "x" }] }];
    expect(makeLayout(1, 0, one).blocks).toHaveLength(1);
    const bad = { ...makeLayout(1, 0, one), blocks: [{ block: "nope", example: "a", heading: "x".repeat(41) }, { block: "nope", example: "a", heading: "y" }] };
    expect(layoutProblems(bad, known).join(" ")).toMatch(/unknown block nope.*heading too long.*twice/);
  });
});
