import { describe, expect, it } from "vitest";

import { pageContextOf, pageLabel, spaceIdOf } from "./pageContext";

const TRIP = "3f2b8c1e-5a47-4d0e-9a53-6c1f0b7d2e44";

describe("pageContextOf: the route as the kind the server reads", () => {
  it.each([
    ["/app", { kind: "today" }],
    ["/travel/trips/" + TRIP, { kind: "trip", id: TRIP }],
    ["/accounting/budgets", { kind: "budget" }],
    ["/accounting/ledger", { kind: "ledger" }],
    ["/accounting/cashflow", { kind: "cash_flow" }],
    ["/investment", { kind: "investments" }],
    ["/investment/stocks/AMD", { kind: "stock", id: "AMD" }],
    ["/health", { kind: "health" }],
    ["/health/gym", { kind: "gym", tab: "today" }],
    ["/health/gym/routines", { kind: "gym", tab: "routines" }],
    ["/health/gym/library", { kind: "gym", tab: "library" }],
    ["/health/gym/history", { kind: "gym", tab: "history" }],
    ["/spaces/sp-12", { kind: "space", id: "sp-12" }],
  ])("%s", (path, expected) => {
    expect(pageContextOf(path)).toEqual(expected);
  });

  it("takes a trip's open tab and day from the address", () => {
    expect(pageContextOf(`/travel/trips/${TRIP}`, "?tab=money&day=2026-11-14")).toEqual({
      kind: "trip",
      id: TRIP,
      tab: "money",
      day: "2026-11-14",
    });
    expect(pageContextOf(`/travel/trips/${TRIP}/`, "?tab=prep")).toEqual({ kind: "trip", id: TRIP, tab: "prep" });
  });

  it("leaves out a tab or day the server would refuse, rather than lose the page", () => {
    expect(pageContextOf(`/travel/trips/${TRIP}`, "?tab=notes&day=tomorrow")).toEqual({ kind: "trip", id: TRIP });
    expect(pageContextOf(`/travel/trips/${TRIP}`, "?day=2026-13-45")).toEqual({ kind: "trip", id: TRIP });
    // Only a trip has a day, and a tab in the query is only a trip's.
    expect(pageContextOf("/accounting/budgets", "?tab=plan&day=2026-11-14")).toEqual({ kind: "budget" });
  });

  it("has no page for a route the server has no kind for, or an id it can't read", () => {
    for (const path of [
      "/",
      "/settings",
      "/settings/email",
      "/accounting",
      "/investment/watchlist",
      "/investment/plans/p1",
      "/travel",
      "/travel/trips/not-a-uuid",
      "/travel/trips/" + TRIP + "/extra",
      "/investment/stocks/",
      "/investment/stocks/TOOLONGSYMBOL123",
      "/health/gym/unknown",
      "/spaces",
      "/spaces/a/b",
      "/nowhere",
    ]) {
      expect(pageContextOf(path), path).toBeNull();
    }
  });

  it("never sends a title or a label", () => {
    const keys = new Set<string>();
    for (const [path, search] of [
      [`/travel/trips/${TRIP}`, "?tab=plan&day=2026-11-14&title=Kyoto"],
      ["/investment/stocks/AMD", "?label=Advanced"],
      ["/spaces/s1", "?title=x"],
    ])
      for (const key of Object.keys(pageContextOf(path, search) ?? {})) keys.add(key);
    expect([...keys].sort()).toEqual(["day", "id", "kind", "tab"]);
  });

  it("reads an encoded id", () => {
    expect(pageContextOf("/investment/stocks/BRK.B")).toEqual({ kind: "stock", id: "BRK.B" });
    expect(pageContextOf("/investment/stocks/BRK%2EB")).toEqual({ kind: "stock", id: "BRK.B" });
    expect(pageContextOf("/investment/stocks/%E0%A4%A")).toBeNull();
  });
});

describe("pageLabel: what the chip says, in the app's own words", () => {
  it("is generic: no title, symbol or id", () => {
    expect(pageLabel({ kind: "trip", id: TRIP })).toBe("This trip");
    expect(pageLabel({ kind: "budget" })).toBe("Budget");
    expect(pageLabel({ kind: "stock", id: "AMD" })).toBe("This stock");
    expect(pageLabel({ kind: "space", id: "sp-12" })).toBe("This space");
    expect(pageLabel({ kind: "cash_flow" })).toBe("Cash flow");
    expect(pageLabel({ kind: "gym", tab: "history" })).toBe("Gym");
    expect(pageLabel({ kind: "today" })).toBe("Today");
  });

  it("never carries the id", () => {
    for (const ctx of [{ kind: "trip" as const, id: TRIP }, { kind: "stock" as const, id: "AMD" }, { kind: "space" as const, id: "sp-12" }])
      expect(pageLabel(ctx)).not.toContain(ctx.id);
  });
});

describe("spaceIdOf", () => {
  it("is the open space's id, and nothing else's", () => {
    expect(spaceIdOf("/spaces/sp-12")).toBe("sp-12");
    expect(spaceIdOf("/accounting/budgets")).toBeNull();
    expect(spaceIdOf(`/travel/trips/${TRIP}`)).toBeNull();
  });
});
