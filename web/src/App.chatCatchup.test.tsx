import { QueryClient } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { App } from "./App";

const member = { user: { telegram_user_id: 2, role: "member", home_currency: "SGD", timezone: "Asia/Singapore" }, csrf_token: "c" };
const month = new Date().toISOString().slice(0, 7);
const sgd = (amount: string) => ({ amount, currency: "SGD" });

/** Signed in as a member on Money; every chat message gets one reply. Returns the paths asked for. */
function serve(): string[] {
  const calls: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = new URL(String(input), "http://localhost").pathname.replace(/^\/api/, "");
    calls.push(path);
    if (path === "/chat/stream") {
      const replies = [{ text: "Added a day to Kyoto.", buttons: [] }];
      return new Response(`event: replies\ndata: ${JSON.stringify(replies)}\n\n`, { status: 200, headers: { "Content-Type": "text/event-stream" } });
    }
    const body =
      path === "/me"
        ? member
        : path === "/chat/history"
          ? { lines: [], more: false, pending: null }
          : path === "/summary"
            ? { start: `${month}-01`, end: `${month}-28`, currency: "SGD", totals: [], by_category: [] }
            : path === "/transactions"
              ? { items: [], next_cursor: null }
              : path === "/spending/months"
                ? { currency: "SGD", months: [], last_month_to_date: sgd("0"), budget: null }
                : [];
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  });
  return calls;
}

/** Opens the chat, sends one message and waits for the reply to land. */
async function chatOnce() {
  const user = userEvent.setup();
  await user.click((await screen.findAllByRole("button", { name: "Ask Prime" }))[0]);
  await user.type(await screen.findByLabelText("Message"), "add a day to Kyoto");
  await user.click(screen.getByRole("button", { name: "Send" }));
  await screen.findByText("Added a day to Kyoto.");
}

afterEach(() => window.history.pushState({}, "", "/"));

describe("pages catching up after a chat reply", () => {
  it("marks an open trip, the trip list, its places and hops, the next trip and research as out of date", async () => {
    const calls = serve();
    window.history.pushState({}, "", "/accounting");
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 60_000 } } });
    render(<App client={client} />);
    await screen.findByRole("heading", { level: 1 });
    await vi.waitFor(() => expect(calls).toContain("/summary"));
    const keys = [["trip", "t1"], ["trips"], ["trip-places", "t1"], ["trip-hops", "t1", null], ["next-trip"], ["research", "r1"]];
    for (const key of keys) client.setQueryData(key, { fresh: true });
    await chatOnce();
    const stale = keys.filter((key) => !client.getQueryState(key)?.isInvalidated).map((key) => key.join("/"));
    expect(stale).toEqual([]);
  });

  it("asks for who is signed in again, so a menu section Prime just added shows up", async () => {
    const calls = serve();
    window.history.pushState({}, "", "/accounting");
    render(<App client={new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 60_000 } } })} />);
    await screen.findByRole("heading", { level: 1 });
    await vi.waitFor(() => expect(calls).toContain("/summary"));
    const before = calls.filter((c) => c === "/me").length;
    await chatOnce();
    await vi.waitFor(() => expect(calls.filter((c) => c === "/me").length).toBeGreaterThan(before));
  });
});
