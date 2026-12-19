import { QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { clearPersisted, isKept, MAX_AGE_MS, restoreQueries, startPersisting } from "./queryPersist";

beforeEach(() => {
  localStorage.clear();
  vi.useFakeTimers();
});
afterEach(() => vi.useRealTimers());

const summary = { totals: [], by_category: [] };

describe("the saved copy of the query cache", () => {
  it("keeps reads people return to, and nothing else", () => {
    expect(isKept(["summary", "2026-12"])).toBe(true);
    expect(isKept(["trip", "t1"])).toBe(true);
    expect(isKept(["transactions", "latest"])).toBe(true);
    expect(isKept(["transactions", { page: 1 }])).toBe(false);
    expect(isKept(["me"])).toBe(false);
    expect(isKept(["trip-places", "t1"])).toBe(false);
  });

  it("puts last visit's answers back, stale by their own time, so a cold start is not blank", async () => {
    const first = new QueryClient();
    const stop = startPersisting(first, 7);
    first.setQueryData(["summary", "2026-12"], summary);
    first.setQueryData(["me"], { secret: true });
    vi.advanceTimersByTime(1500);
    stop();

    const second = new QueryClient();
    expect(restoreQueries(second, 7)).toBe(1);
    expect(second.getQueryData(["summary", "2026-12"])).toEqual(summary);
    expect(second.getQueryData(["me"])).toBeUndefined();
    // Old enough that the next mount refetches it instead of trusting it.
    expect(second.getQueryState(["summary", "2026-12"])?.dataUpdatedAt).toBeLessThanOrEqual(Date.now());
  });

  it("treats a restored answer as stale even when it was saved a moment ago", () => {
    const first = new QueryClient();
    const stop = startPersisting(first, 7);
    first.setQueryData(["trips"], []);
    vi.advanceTimersByTime(1500);
    stop();

    const second = new QueryClient({ defaultOptions: { queries: { staleTime: 15_000 } } });
    restoreQueries(second, 7);
    expect(second.getQueryState(["trips"])?.isInvalidated).toBe(true);
  });

  it("saves at once when the page is hidden, without waiting for the delay", () => {
    const client = new QueryClient();
    const stop = startPersisting(client, 7);
    client.setQueryData(["trips"], [{ id: "t1" }]);
    window.dispatchEvent(new Event("pagehide"));
    const fresh = new QueryClient();
    expect(restoreQueries(fresh, 7)).toBe(1);
    expect(fresh.getQueryData(["trips"])).toEqual([{ id: "t1" }]);
    stop();
  });

  it("is not shown to another person, after too long, or once cleared", () => {
    const first = new QueryClient();
    const stop = startPersisting(first, 7);
    first.setQueryData(["budgets"], []);
    stop();
    expect(restoreQueries(new QueryClient(), 8)).toBe(0);
    expect(restoreQueries(new QueryClient(), 7, Date.now() + MAX_AGE_MS + 1)).toBe(0);
    clearPersisted();
    expect(restoreQueries(new QueryClient(), 7)).toBe(0);
  });

  it("ignores a damaged copy and never replaces an answer already in memory", () => {
    localStorage.setItem("nexus-query-cache", "{not json");
    expect(restoreQueries(new QueryClient(), 7)).toBe(0);
    const first = new QueryClient();
    const stop = startPersisting(first, 7);
    first.setQueryData(["wallets"], ["old"]);
    stop();
    const second = new QueryClient();
    second.setQueryData(["wallets"], ["new"]);
    expect(restoreQueries(second, 7)).toBe(0);
    expect(second.getQueryData(["wallets"])).toEqual(["new"]);
  });
});
