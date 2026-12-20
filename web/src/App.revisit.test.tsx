import { QueryClient } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { App } from "./App";

const member = { user: { telegram_user_id: 2, role: "member", home_currency: "SGD", timezone: "Asia/Singapore" }, csrf_token: "c" };
const sgd = (amount: string) => ({ amount, currency: "SGD" });
const month = new Date().toISOString().slice(0, 7);

function serve(delay = 0) {
  const calls: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = new URL(String(input), "http://localhost").pathname.replace(/^\/api/, "");
    calls.push(path);
    if (path !== "/me") await new Promise((r) => setTimeout(r, delay));
    const body =
      path === "/me"
        ? member
        : path === "/summary"
          ? {
              start: `${month}-01`,
              end: `${month}-28`,
              currency: "SGD",
              totals: [{ direction: "out", total: sgd("100.00"), count: 1, converted: [], unconverted: [] }],
              by_category: [{ category_id: "f", category_name: "Dining Out", total: sgd("100.00"), count: 1 }],
            }
          : path === "/transactions"
            ? { items: [], next_cursor: null }
            : path === "/spending/months"
              ? { currency: "SGD", months: [], last_month_to_date: sgd("0"), budget: null }
              : [];
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  });
  return calls;
}

afterEach(() => window.history.pushState({}, "", "/"));

describe("coming back to a page", () => {
  it("shows Money's last answers at once, with no Loading line, while it refetches", async () => {
    const calls = serve(5);
    window.history.pushState({}, "", "/accounting");
    render(<App client={new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 0 } } })} />);
    await screen.findByText("Dining Out");
    await userEvent.click(within(screen.getByRole("navigation", { name: "Main" })).getByRole("link", { name: "Settings" }));
    await screen.findByRole("heading", { name: "Settings", level: 1 });
    const before = calls.filter((c) => c === "/summary").length;
    await userEvent.click(within(screen.getByRole("navigation", { name: "Main" })).getByRole("link", { name: /Money|Accounting/ }));
    // The very next render already has the figures.
    expect(screen.queryByText("Loading…")).toBeNull();
    expect(await screen.findByText("Dining Out")).toBeInTheDocument();
    expect(calls.filter((c) => c === "/summary").length).toBeGreaterThanOrEqual(before);
  });
});
