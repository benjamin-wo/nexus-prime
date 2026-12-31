import { describe, expect, it } from "vitest";

import type { SpaceItemJson } from "../../api/spaces";
import type { RenderedBlock } from "../../spaces/types";
import { canDraw } from "./blocks";
import { fallbackBlock, formatKm, formatTime, goalLine, kindsToOffer, loggingSummary, parseCount, parseKm, parseNumber, parseTime, plainNumber, readResult, resultField, unseenNote, valueText, type Measure } from "./items";

const run: Measure = { kind: "measure", label: "10 km time", unit: "distance_time", better: "lower", target: "3300.0000", distance_m: 10000, currency: null, adds_up: null, unit_label: null };
const item = (id: string, data: SpaceItemJson["data"]): SpaceItemJson => ({ id, kind: data.kind, data });

describe("times", () => {
  it("reads mm:ss and h:mm:ss, and nothing else", () => {
    expect(parseTime("24:10")).toBe(1450);
    expect(parseTime(" 1:02:03 ")).toBe(3723);
    expect(parseTime("0:45")).toBe(45);
    for (const bad of ["", "24", "24:60", "1:75:00", "24:1x", "-3:10", "0:00", "1:2:3:4", "24.10"]) expect(parseTime(bad)).toBeNull();
  });

  it("shows seconds as mm:ss, and h:mm:ss from an hour", () => {
    expect(formatTime("1450.0000")).toBe("24:10");
    expect(formatTime(3723)).toBe("1:02:03");
    expect(formatTime(59)).toBe("0:59");
  });
});

describe("a time with no distance", () => {
  const plank: Measure = { ...run, label: "Run", unit: "number", better: null, distance_m: null, target: null, unit_label: "seconds" };

  it("is read and typed as a clock, not as seconds", () => {
    expect(valueText(plank, "970")).toBe("16:10");
    expect(resultField(plank).label).toBe("Time");
    expect(readResult(plank, "15:58")).toEqual({ value: "958" });
    expect(readResult(plank, "958")).toHaveProperty("error");
    expect(valueText({ ...plank, unit_label: "kg" }, "70")).toBe("70 kg");
  });
});

describe("the goal line", () => {
  it("is the date, with its year when that is not this one, and nothing when there is none", () => {
    expect(goalLine("2027-03-09", "2026-12-30")).toBe("9 March 2027");
    expect(goalLine("2027-03-09", "2027-01-02")).toBe("9 March");
    expect(goalLine(null, "2027-01-02")).toBeNull();
  });
});

describe("counts, numbers and distances", () => {
  it("writes a figure in digits however it was saved", () => {
    expect(plainNumber("5E+1")).toBe("50");
    expect(plainNumber("50.0000")).toBe("50");
  });

  it("takes whole counts, and numbers with up to four decimals", () => {
    expect(parseCount("36")).toBe("36");
    expect(parseCount("3.5")).toBeNull();
    expect(parseCount("-1")).toBeNull();
    expect(parseNumber("1,200.50")).toBe("1200.50");
    expect(parseNumber("12.12345")).toBeNull();
    expect(parseNumber("-5")).toBeNull();
    expect(parseNumber("-5", { negative: true })).toBe("-5");
    expect(parseNumber("abc")).toBeNull();
  });

  it("turns kilometres into metres and back", () => {
    expect(parseKm("2.4")).toBe(2400);
    expect(parseKm("10")).toBe(10000);
    expect(parseKm("0")).toBeNull();
    expect(formatKm(2400)).toBe("2.4 km");
    expect(formatKm(10000)).toBe("10 km");
  });

  it("drops the padding the server keeps", () => {
    expect(plainNumber("42.5000")).toBe("42.5");
    expect(plainNumber("12.0000")).toBe("12");
    expect(plainNumber("30")).toBe("30");
  });
});

describe("a result for a measure", () => {
  it("is typed as the measure counts, and refused with a sentence", () => {
    expect(readResult(run, "24:10")).toEqual({ value: "1450" });
    expect(readResult(run, "24")).toEqual({ error: expect.stringContaining("24:10") });
    const count: Measure = { ...run, unit: "count", distance_m: null, better: "higher", adds_up: false };
    expect(readResult(count, "36")).toEqual({ value: "36" });
    expect(readResult(count, "1.5")).toHaveProperty("error");
    const amount: Measure = { ...run, unit: "amount", distance_m: null, currency: "SGD", adds_up: true };
    expect(readResult(amount, "12.5")).toEqual({ value: "12.5" });
    expect(valueText(amount, "12.5000")).toBe("SGD 12.5");
    expect(valueText(run, "1450.0000")).toBe("24:10");
  });
});

describe("the summary shown while logging a result", () => {
  it("is nothing with no results yet", () => {
    expect(loggingSummary(run, [])).toBeNull();
  });

  it("says only the last for a number with no set direction", () => {
    const weight: Measure = { ...run, unit: "number", better: null, distance_m: null, target: null, adds_up: null, unit_label: "kg" };
    const results = [
      { value: "70.0000", on: "2026-12-20" },
      { value: "68.5000", on: "2027-01-05" },
    ];
    expect(loggingSummary(weight, results)).toBe("Last 68.5 kg, Tue 5 Jan");
  });

  it("says the last and the best, by the measure's own direction", () => {
    const results = [
      { value: "3750.0000", on: "2026-12-01" },
      { value: "3580.0000", on: "2026-12-15" },
    ];
    expect(loggingSummary(run, results)).toBe("Last 59:40, Tue 15 Dec · Best 59:40");
    const higher: Measure = { ...run, unit: "number", better: "higher", distance_m: null, target: null, adds_up: null, unit_label: "kg" };
    expect(loggingSummary(higher, results.map((r) => ({ ...r, value: "68.0000" })))).toBe("Last 68 kg, Tue 15 Dec · Best 68 kg");
  });

  it("says the last and the running total, for a measure that adds up, without float drift", () => {
    const books: Measure = { ...run, unit: "count", better: "higher", distance_m: null, target: "30.0000", adds_up: true };
    const results = [
      { value: "1.0000", on: "2026-12-01" },
      { value: "1.0000", on: "2026-12-10" },
      { value: "1.0000", on: "2026-12-20" },
    ];
    expect(loggingSummary(books, results)).toBe("Last 1, Sun 20 Dec · Total 3");
    const money: Measure = { ...run, unit: "amount", better: "higher", distance_m: null, currency: "SGD", target: "500.0000", adds_up: true };
    const paid = [
      { value: "0.10", on: "2026-12-01" },
      { value: "0.20", on: "2026-12-02" },
    ];
    expect(loggingSummary(money, paid)).toBe("Last SGD 0.2, Wed 2 Dec · Total SGD 0.3");
  });

  it("picks the most recent by date, not by the order given", () => {
    const results = [
      { value: "2.0000", on: "2027-01-01" },
      { value: "1.0000", on: "2026-12-01" },
    ];
    expect(loggingSummary({ ...run, unit: "count", better: "higher", distance_m: null, target: "10.0000", adds_up: false }, results)).toBe("Last 2, Fri 1 Jan · Best 2");
  });
});

describe("kinds to offer", () => {
  it("puts what the space uses first, and offers a result only where there is a measure", () => {
    const items = [item("a", { kind: "person", name: "Ana", status: "in", note: null }), item("b", { kind: "note", text: "x" })];
    const offer = kindsToOffer(items);
    expect(offer.used).toEqual(["person", "note"]);
    expect(offer.rest).toEqual(["task", "cost", "measure"]);
    expect(kindsToOffer([item("m", run)]).used).toEqual(["result", "measure"]);
  });
});

describe("an item no block shows", () => {
  const block = (itemIds: string[]) => ({ block: "list", version: 1, heading: "Everything", itemIds, fellBackFrom: null, data: { rows: [], visible: 8 } }) as unknown as RenderedBlock;
  it("is said plainly, and an item some block shows says nothing", () => {
    expect(unseenNote(["tom"], [block(["m"])])).toMatch(/nothing on this page shows it/);
    expect(unseenNote(["tom"], [block(["m"]), block(["tom"])])).toBe("");
    expect(unseenNote([], [block([])])).toBe("");
  });
});

describe("a block this build cannot draw", () => {
  it("is one it does not know, or one of a newer version", () => {
    expect(canDraw({ block: "race", version: 1 })).toBe(true);
    expect(canDraw({ block: "race", version: 2 })).toBe(false);
    expect(canDraw({ block: "orbit", version: 1 })).toBe(false);
    expect(canDraw({ block: "list", version: 0 })).toBe(false);
  });
});

describe("the plain list a block is swapped for", () => {
  it("is made from the labels of the items the block showed, with a measure's results beside it", () => {
    const items = [
      item("m", run),
      item("r1", { kind: "result", measure_id: "m", value: "3600", on: "2026-12-01" }),
      item("r2", { kind: "result", measure_id: "m", value: "3500", on: "2026-12-15" }),
      item("t", { kind: "task", title: "Long run", due: "2026-12-30", done: true }),
    ];
    const block = { block: "race", version: 1, heading: "10 km", itemIds: ["m"], fellBackFrom: null, data: {} } as unknown as RenderedBlock;
    const list = fallbackBlock(block, items);
    expect(list.block).toBe("list");
    expect(list.heading).toBe("10 km");
    expect(list.fellBackFrom).toBe("race");
    expect(list.data.rows.map((r) => [r.itemId, r.title, r.figure?.text ?? null])).toEqual([
      ["m", "10 km time", null],
      ["r2", "10 km time", "58:20"],
      ["r1", "10 km time", "1:00:00"],
    ]);
    expect(list.data.rows[0].detail).toBe("Target 55:00");
    const tasks = fallbackBlock({ ...block, block: "flags", itemIds: ["t"] } as unknown as RenderedBlock, items);
    expect(tasks.data.rows).toEqual([expect.objectContaining({ title: "Long run", done: true, detail: "30 Dec" })]);
  });
});
