import { describe, expect, it } from "vitest";

import { KNOWN_VIEWS, VIEW_VERSION, parseViewEvent } from "./types";

const base = { version: 1, focus: true, summary: null, topic: "t", as_of: "2026-11-15T10:00:00Z", message_id: "m1" };
const outlook = { ...base, view_id: "finance.month_outlook", view: "finance.month_outlook", params: { month: "2026-11" } };

describe("parseViewEvent", () => {
  it("accepts each known view", () => {
    expect(VIEW_VERSION).toBe(1);
    expect(KNOWN_VIEWS).toHaveLength(4);
    const good = [
      outlook,
      { ...base, view_id: "finance.budgets", view: "finance.budgets", params: { month: "2026-10" } },
      { ...base, view_id: "finance.transactions", view: "finance.transactions", params: { category: "dining", start: "2026-10-01" } },
      { ...base, view_id: "finance.transactions", view: "finance.transactions", params: {} },
      { ...base, view_id: "travel.trip_budget:7", view: "travel.trip_budget", params: { trip_id: "7" } },
      { ...base, view_id: "travel.trip_budget:7", view: "travel.trip_budget", params: { trip_id: 7 } },
    ];
    for (const raw of good) expect(parseViewEvent(raw)).toEqual(raw);
  });

  it("drops extra fields", () => {
    expect(parseViewEvent({ ...outlook, extra: 1 })).toEqual(outlook);
  });

  it("keeps the summary the server worked out, and drops one that is not an object", () => {
    const summary = { spent: { amount: "155.50", currency: "SGD" }, status: "current" };
    expect(parseViewEvent({ ...outlook, summary })?.summary).toEqual(summary);
    expect(parseViewEvent({ ...outlook, summary: "1,400 left" })?.summary).toBeNull();
    expect(parseViewEvent({ ...outlook, summary: undefined })?.summary).toBeNull();
  });

  it("reads focus, taking a view that does not say as the focus", () => {
    expect(parseViewEvent({ ...outlook, focus: false })?.focus).toBe(false);
    expect(parseViewEvent({ ...outlook, focus: undefined })?.focus).toBe(true);
  });

  it("reads a transactions flag the server sends as true as it would read in an address", () => {
    const raw = { ...base, view_id: "finance.transactions", view: "finance.transactions", params: { direction: "out", uncategorized: true } };
    expect(parseViewEvent(raw)?.params).toEqual({ direction: "out", uncategorized: "true" });
  });

  it.each<[string, unknown]>([
    ["not an object", "x"],
    ["null", null],
    ["an array", []],
    ["unknown view", { ...outlook, view: "finance.cash_flow" }],
    ["a planned view", { ...outlook, view: "finance.spending" }],
    ["the old panel.upsert shape", { ...base, panel_id: "finance.month_outlook", kind: "finance.month_outlook", params: { month: "2026-11" } }],
    ["unknown version", { ...outlook, version: 2 }],
    ["missing version", { ...outlook, version: undefined }],
    ["empty view_id", { ...outlook, view_id: "" }],
    ["missing topic", { ...outlook, topic: undefined }],
    ["missing message_id", { ...outlook, message_id: 3 }],
    ["bad as_of", { ...outlook, as_of: "yesterday" }],
    ["params not an object", { ...outlook, params: "2026-11" }],
    ["bad month", { ...outlook, params: { month: "2026-13" } }],
    ["missing month", { ...outlook, params: {} }],
    ["transactions filter with a number", { ...base, view_id: "finance.transactions", view: "finance.transactions", params: { min: 5 } }],
    ["trip_budget without trip_id", { ...base, view_id: "travel.trip_budget:1", view: "travel.trip_budget", params: {} }],
  ])("drops %s", (_name, raw) => {
    expect(parseViewEvent(raw)).toBeNull();
  });
});
