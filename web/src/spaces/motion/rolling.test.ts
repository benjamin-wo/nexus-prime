import { describe, expect, it } from "vitest";

import { direction, entrance, mod10, plan, target, words } from "./rolling";

const ids = (p: ReturnType<typeof plan>) => p.changes.map((c) => `${c.id} ${c.from}>${c.to}`);

describe("words", () => {
  it("cuts a text into words and spaces, keyed from the right, digits in their own columns", () => {
    const w = words("S$1,240 of S$2,000");
    expect(w.map((x) => x.kind + ":" + x.key)).toEqual(["word:w2", "space:s1", "word:w1", "space:s0", "word:w0"]);
    const first = w[0];
    if (first.kind !== "word") throw new Error("a word");
    expect(first.parts.map((p) => (p.kind === "digit" ? String(p.digit) : p.text))).toEqual(["S$", "1", ",", "2", "4", "0"]);
    const ids = first.parts.filter((p) => p.kind === "digit").map((p) => (p as { id: string }).id);
    // the ones column is d0 whatever the length, so a figure that grows keeps it
    expect(ids).toEqual(["w2:d3", "w2:d2", "w2:d1", "w2:d0"]);
  });

  it("keeps currency, colons and units out of the digit columns", () => {
    const w = words("12:30");
    if (w[0].kind !== "word") throw new Error("a word");
    expect(w[0].parts.map((p) => p.kind)).toEqual(["digit", "digit", "text", "digit", "digit"]);
    expect(words("782 m").map((x) => x.kind)).toEqual(["word", "space", "word"]);
    expect(words("No result yet").every((x) => x.kind === "space" || !x.hasDigits)).toBe(true);
  });
});

describe("plan: which digits roll", () => {
  it("rolls only the digit that changed", () => {
    expect(ids(plan("S$1,240", "S$1,260"))).toEqual(["w0:d1 4>6"]);
    expect(plan("S$1,240", "S$1,260").direction).toBe(1);
  });

  it("rolls both digits of a time that changed, left to right", () => {
    expect(ids(plan("12:30", "12:45"))).toEqual(["w0:d1 3>4", "w0:d0 0>5"]);
  });

  it("rolls only the figure in 'of' text and leaves the rest still", () => {
    expect(ids(plan("18 of 24", "19 of 24"))).toEqual(["w2:d0 8>9"]);
    expect(ids(plan("782 m", "790 m"))).toEqual(["w1:d1 8>9", "w1:d0 2>0"]);
  });

  it("does nothing for the same text", () => {
    expect(plan("S$1,240", "S$1,240").changes).toEqual([]);
  });

  it("adds columns when digits are added, and the figure's right-hand columns keep their place", () => {
    const p = plan("S$999", "S$1,000");
    expect(ids(p)).toEqual(["w0:d3 null>1", "w0:d2 9>0", "w0:d1 9>0", "w0:d0 9>0"]);
    expect(p.direction).toBe(1);
  });

  it("rolls the columns that are left when digits are removed, down", () => {
    const p = plan("S$1,000", "S$999");
    expect(ids(p)).toEqual(["w0:d2 0>9", "w0:d1 0>9", "w0:d0 0>9"]);
    expect(p.direction).toBe(-1);
  });

  it("does not roll into a word that had no digits before (a placeholder becoming a figure)", () => {
    expect(plan("No result yet", "588 m").changes).toEqual([]);
    expect(plan("588 m", "Level").changes).toEqual([]);
  });

  it("keeps a minus sign out of the columns and in the direction", () => {
    expect(ids(plan("-3.2 kg", "-3.4 kg"))).toEqual(["w1:d0 2>4"]);
    // -3 to -5 is smaller, so down; -5 to -3 is larger, up; -1 to 2 crosses zero, up
    expect(direction("-3", "-5")).toBe(-1);
    expect(direction("-5", "-3")).toBe(1);
    expect(direction("-1", "2")).toBe(1);
    expect(direction("\u22122", "\u22121")).toBe(1);
  });
});

describe("direction", () => {
  it("is up when the text reads larger and down when smaller", () => {
    expect(direction("S$1,240", "S$1,260")).toBe(1);
    expect(direction("S$1,260", "S$1,240")).toBe(-1);
    expect(direction("9", "10")).toBe(1);
    expect(direction("1,000", "999")).toBe(-1);
    expect(direction("1:12 to go", "0:59 to go")).toBe(-1);
    expect(direction("18 of 24", "19 of 24")).toBe(1);
  });

  it("is up for text with no digits and for the same figure", () => {
    expect(direction("Level", "Ahead")).toBe(1);
    expect(direction("5", "5")).toBe(1);
  });
});

describe("entrance", () => {
  it("rolls every digit that is not zero up from 0", () => {
    const p = entrance("S$1,204");
    expect(p.direction).toBe(1);
    expect(p.changes.map((c) => `${c.id} ${c.from}>${c.to}`)).toEqual(["w0:d3 0>1", "w0:d2 0>2", "w0:d0 0>4"]);
    expect(entrance("No result yet").changes).toEqual([]);
  });
});

describe("target: where on the number line", () => {
  it("goes up to the next place that shows the digit, and down to the previous", () => {
    expect(target(3, 7, 1)).toBe(7);
    expect(target(8, 2, 1)).toBe(12);
    expect(target(3, 7, -1)).toBe(-3);
    expect(target(2, 8, -1)).toBe(-2);
  });

  it("continues from a place between two digits", () => {
    expect(target(3.4, 7, 1)).toBe(7);
    expect(target(3.4, 3, 1)).toBe(13); // 4 is the next place up; it shows 4, so the 3 is a lap away
    expect(target(3.4, 2, -1)).toBe(2);
    expect(mod10(-3)).toBe(7);
  });
});
