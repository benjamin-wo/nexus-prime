import { cleanup, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { Me } from "./api";
import { Dashboard } from "./pages/Dashboard";
import { BudgetsPage } from "./pages/BudgetsPage";
import { mockApi, renderWithProviders } from "./testing";
import { ViewCard } from "./views/ViewCard";

const me: Me = {
  user: { telegram_user_id: 1, role: "owner", home_currency: "SGD", timezone: "Asia/Singapore" },
  csrf_token: "csrf",
};
const sgd = (amount: string) => ({ amount, currency: "SGD" });
const budget = (id: string, name: string, spent: string) => ({
  id,
  category_id: name === "Overall" ? null : id,
  name,
  limit: sgd("1000.00"),
  spent: sgd(spent),
  remaining: sgd(String(1000 - Number(spent))),
  percent: Math.round(Number(spent) / 10),
  unconverted: [],
});

// Dining Out is the second-biggest spender, but third in every list that is not ordered by spending.
const COLOURS = { Groceries: 1, "Dining Out": 2 };
const BUDGETS = [budget("o", "Overall", "500.00"), budget("t", "Transport", "100.00"), budget("d", "Dining Out", "300.00"), budget("g", "Groceries", "400.00")];
const ranked = (names: string[]) => names.map((name, i) => ({ name, total: sgd(String(100 - i)) }));

function serve() {
  mockApi({
    "GET /categories/colours": () => COLOURS,
    "GET /summary": () => ({
      start: "2026-10-01",
      end: "2026-10-31",
      currency: "SGD",
      totals: [
        { direction: "out", total: sgd("800.00"), count: 8, converted: [], unconverted: [] },
        { direction: "in", total: sgd("5000.00"), count: 1, converted: [], unconverted: [] },
      ],
      by_category: [
        { category_id: "g", category_name: "Groceries", total: sgd("400.00"), count: 4 },
        { category_id: "d", category_name: "Dining Out", total: sgd("300.00"), count: 3 },
        { category_id: "t", category_name: "Transport", total: sgd("100.00"), count: 1 },
      ],
    }),
    "GET /spending/months": () => ({ currency: "SGD", months: [], last_month_to_date: sgd("0"), budget: null }),
    "GET /budgets": () => BUDGETS,
    "GET /budgets/month": () => ({
      currency: "SGD", total_out: sgd("800"), left_to_spend: sgd("200"), still_due_out: sgd("0"), income: sgd("5000"), budget_left: null,
      spending_due: sgd("0"), budget_left_after_due: null, tighter: null, plan_warning: null, skipped: [],
    }),
    "GET /categories": () => [],
    "GET /bills": () => [],
    "GET /salary": () => null,
    "GET /subscriptions": () => ({ tracked: [], proposed: [], monthly_totals: [] }),
    "GET /wallets": () => [],
    "GET /transactions": () => ({ items: [], next_cursor: null }),
    "GET /ious": () => [],
    "GET /views/finance.budgets": () => ({
      view_id: "b", kind: "finance.budgets", params: {}, caption: "Your budgets",
      summary: {
        count: 3, over: 0,
        budgets: [
          { name: "Transport", spent: sgd("100"), limit: sgd("1000"), left: sgd("900"), percent: 10 },
          { name: "Dining Out", spent: sgd("300"), limit: sgd("1000"), left: sgd("700"), percent: 30 },
          { name: "Groceries", spent: sgd("400"), limit: sgd("1000"), left: sgd("600"), percent: 40 },
        ],
      },
    }),
    "GET /views/finance.spending": () => ({
      view_id: "s", kind: "finance.spending", params: {}, caption: "Where it went",
      summary: { spent: sgd("800"), count: 8, categories: ranked(["Transport", "Dining Out", "Groceries"]) },
    }),
  });
}

describe("one colour per category, on every screen", () => {
  it("gives Dining Out the same colour on Money, Budgets and the chat's budgets and spending cards", async () => {
    serve();

    renderWithProviders(<Dashboard me={me} onAsk={() => {}} />);
    const went = await screen.findByRole("region", { name: "Where it went" });
    const row = (await within(went).findByText("Dining Out")).closest("li")!;
    await waitFor(() => expect(row.querySelector(".swatch")).toHaveClass("sw-2"));
    expect(within(went).getByText("Groceries").closest("li")!.querySelector(".swatch")).toHaveClass("sw-1");
    expect(within(went).getByText("Transport").closest("li")!.querySelector(".swatch")).toHaveClass("rest");
    cleanup();

    renderWithProviders(<BudgetsPage me={me} />, "/accounting/budgets");
    const meter = await screen.findByRole("meter", { name: "Dining Out budget used" });
    await waitFor(() => expect(meter).toHaveClass("meter-sw-2"));
    expect(screen.getByRole("meter", { name: "Groceries budget used" })).toHaveClass("meter-sw-1");
    expect(screen.getByRole("meter", { name: "Transport budget used" })).toHaveClass("meter-rest");
    expect(screen.getByRole("meter", { name: "Overall budget used" })).toHaveClass("meter-rest");
    cleanup();

    renderWithProviders(<ViewCard view={{ kind: "finance.budgets", params: {}, focus: false }} onOpen={() => {}} />);
    const card = await screen.findByRole("region", { name: "Your budgets" });
    await waitFor(() => expect(card.querySelector('[aria-label="Dining Out budget used"] i')).toHaveClass("sw-2"));
    expect(card.querySelector('[aria-label="Groceries budget used"] i')).toHaveClass("sw-1");
    expect(card.querySelector('[aria-label="Transport budget used"] i')).toHaveClass("rest");
    cleanup();

    renderWithProviders(<ViewCard view={{ kind: "finance.spending", params: {}, focus: false }} onOpen={() => {}} />);
    const spent = await screen.findByRole("region", { name: "Where it went" });
    const legend = (name: string) => within(spent).getByText(name).closest("li")!.querySelector(".swatch");
    await waitFor(() => expect(legend("Dining Out")).toHaveClass("sw-2"));
    expect(legend("Groceries")).toHaveClass("sw-1");
    expect(legend("Transport")).toHaveClass("rest");
  });
});
