import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Me } from "../api";
import { mockApi, renderWithProviders } from "../testing";
import { BudgetsPage } from "./BudgetsPage";

const me: Me = {
  user: { telegram_user_id: 1, role: "owner", home_currency: "SGD", timezone: "Asia/Singapore" },
  csrf_token: "csrf",
};
const sgd = (amount: string) => ({ amount, currency: "SGD" });

describe("the Budgets page for a past month", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-11-02T04:00:00Z"));
  });
  afterEach(() => vi.useRealTimers());

  it("shows each budget's spend that month against its limit, read-only", async () => {
    const asked: string[] = [];
    mockApi({
      "GET /budgets": (_, url) => {
        asked.push(url.search);
        return [
          { id: "b1", category_id: null, name: "Overall", limit: sgd("2000.00"), spent: sgd("2140.00"), remaining: sgd("-140.00"), percent: 107, unconverted: [] },
          { id: "b2", category_id: "food", name: "Dining Out", limit: sgd("1000.00"), spent: sgd("900.00"), remaining: sgd("100.00"), percent: 90, unconverted: [] },
        ];
      },
    });
    renderWithProviders(<BudgetsPage me={me} />, "/accounting/budgets?month=2026-10");
    expect(screen.getByRole("group", { name: "Month" })).toHaveTextContent(/October.*2026/);
    const card = await screen.findByRole("region", { name: "Monthly limits" });
    const rows = await within(card).findAllByRole("listitem");
    expect(rows[0]).toHaveTextContent(/Overall.*SGD.2,140\.00 of SGD.2,000\.00.*Over by SGD.140\.00/s);
    expect(rows[1]).toHaveTextContent(/Dining Out.*SGD.900\.00 of SGD.1,000\.00.*SGD.100\.00 under/s);
    expect(asked).toEqual(["?month=2026-10"]);
    // Limits are changed on this month, not here.
    expect(screen.queryByRole("button", { name: "Change" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Remove" })).toBeNull();
    expect(screen.queryByRole("form", { name: "Add a budget" })).toBeNull();
    // This month's own page is a step forward.
    expect(screen.getByRole("button", { name: "Next month" })).toBeEnabled();
    await userEvent.click(screen.getByRole("button", { name: "Next month" }));
    expect(screen.getByRole("group", { name: "Month" })).toHaveTextContent(/November.*2026/);
  });
});

describe("the Budgets page for this month", () => {
  const plan = {
    currency: "SGD",
    total_out: sgd("2600.00"),
    left_to_spend: sgd("1100.00"),
    still_due_out: sgd("1300.00"),
    income: sgd("5000.00"),
    budget_left: null,
    spending_due: sgd("0.00"),
    budget_left_after_due: null,
    tighter: null,
    plan_warning: null,
    skipped: [],
  };
  const overall = { id: "b1", category_id: null, name: "Overall", limit: sgd("2000.00"), spent: sgd("600.00"), remaining: sgd("1400.00"), percent: 30, unconverted: [] };
  const serve = (budgets: unknown[], month: object = plan) =>
    mockApi({
      "GET /budgets": () => budgets,
      "GET /budgets/month": () => month,
      "GET /categories": () => [{ id: "food", name: "Dining Out" }],
      "GET /bills": () => [],
      "GET /salary": () => null,
      "GET /subscriptions": () => ({ tracked: [], proposed: [], monthly_totals: [] }),
      "GET /wallets": () => [],
    });

  it("starts as a short Set a monthly limit form, with no summary cards, until there is a budget", async () => {
    serve([]);
    renderWithProviders(<BudgetsPage me={me} />, "/accounting/budgets");
    expect(await screen.findByRole("heading", { name: "Set a monthly limit" })).toBeInTheDocument();
    const form = screen.getByRole("form", { name: "Add a budget" });
    expect(within(form).getByLabelText("Category")).toHaveDisplayValue("All spending");
    expect(within(form).getByLabelText(/Monthly limit/)).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Total spent" })).toBeNull();
    expect(screen.queryByRole("group", { name: "Income after bills" })).toBeNull();
    expect(screen.queryByText(/No budgets yet/)).toBeNull();
    // The month picker stays.
    expect(screen.getByRole("group", { name: "Month" })).toBeInTheDocument();
  });

  it("behaves as before once there is a budget: the summary cards come back", async () => {
    serve([overall]);
    renderWithProviders(<BudgetsPage me={me} />, "/accounting/budgets");
    expect(await screen.findByRole("group", { name: "Total spent" })).toHaveTextContent(/SGD.2,600\.00/);
    expect(screen.getByRole("group", { name: "Income after bills" })).toHaveTextContent(/SGD.1,100\.00/);
    expect(screen.queryByRole("heading", { name: "Set a monthly limit" })).toBeNull();
    expect(screen.getByRole("meter", { name: "Overall budget used" })).toBeInTheDocument();
  });

  it("shows what the budget has left once the spending bills still due are paid", async () => {
    serve([overall], {
      ...plan,
      budget_left: sgd("1400.00"),
      spending_due: sgd("1500.00"),
      budget_left_after_due: sgd("-100.00"),
      tighter: "budget",
    });
    renderWithProviders(<BudgetsPage me={me} />, "/accounting/budgets");
    const card = await screen.findByRole("group", { name: "Budget after bills" });
    expect(card).toHaveTextContent(/SGD.1,400\.00/);
    expect(card.querySelector(".mini-value")).toHaveTextContent(/-SGD.100\.00|SGD.-100\.00/);
    expect(within(card).getByText("Watch this")).toHaveClass("budget-watch");
    expect(screen.getAllByRole("heading", { name: "Budgets" })).toHaveLength(1);
    expect(screen.getByText(/Use the lower amount/)).toBeInTheDocument();
  });
});

describe("the Budgets page and a month's own limit", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-11-02T04:00:00Z"));
  });
  afterEach(() => vi.useRealTimers());

  const budget = (over: Record<string, unknown> = {}) => ({
    id: "b1",
    category_id: null,
    name: "Overall",
    limit: sgd("600.00"),
    usual_limit: sgd("600.00"),
    overridden: false,
    override_months: [],
    spent: sgd("0.00"),
    remaining: sgd("600.00"),
    percent: 0,
    unconverted: [],
    ...over,
  });

  it("steps up to twelve months ahead and no further", async () => {
    mockApi({ "GET /budgets": () => [budget()] });
    const { unmount } = renderWithProviders(<BudgetsPage me={me} />, "/accounting/budgets?month=2027-11");
    expect(screen.getByRole("group", { name: "Month" })).toHaveTextContent(/November.*2027/);
    expect(screen.getByRole("button", { name: "Next month" })).toBeDisabled();
    unmount();
    // Thirteen months ahead is not a month the page takes: this month instead.
    renderWithProviders(<BudgetsPage me={me} />, "/accounting/budgets?month=2027-12");
    expect(screen.getByRole("group", { name: "Month" })).toHaveTextContent(/November.*2026/);
    expect(screen.getByRole("button", { name: "Next month" })).toBeEnabled();
  });

  it("shows a coming month's limits and sets one for just that month", async () => {
    let overridden = false;
    const calls = mockApi({
      "GET /budgets": () => [
        overridden
          ? budget({ limit: sgd("900.00"), overridden: true, override_months: ["2026-12-01"], remaining: sgd("900.00") })
          : budget(),
      ],
      "PUT /budgets/b1/months/2026-12": () => {
        overridden = true;
        return null;
      },
    });
    renderWithProviders(<BudgetsPage me={me} />, "/accounting/budgets?month=2026-12");
    expect(screen.getByRole("group", { name: "Month" })).toHaveTextContent(/December.*2026/);
    const list = await screen.findByRole("list", { name: /Budgets for December/ });
    expect(within(list).getByText(/The usual limit/)).toBeInTheDocument();
    // Past months' controls are not here; limits of this month are not either.
    expect(screen.queryByRole("form", { name: "Add a budget" })).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: /Set for December.*2026/ }));
    const form = screen.getByRole("form", { name: /Limit for December/ });
    await userEvent.clear(within(form).getByLabelText(/Limit for December/));
    await userEvent.type(within(form).getByLabelText(/Limit for December/), "900");
    await userEvent.click(within(form).getByRole("button", { name: "Save" }));

    expect(calls.find((c) => c.method === "PUT")).toMatchObject({ path: "/budgets/b1/months/2026-12", body: { amount: "900" } });
    expect(await screen.findByText(/Usual.*SGD.600\.00.*December.*2026.*SGD.900\.00/s)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Change for December/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Use usual" })).toBeInTheDocument();
  });

  it("clears a month's own limit with Use usual, and names the other months that have one", async () => {
    let cleared = false;
    const calls = mockApi({
      "GET /budgets": () => [
        cleared
          ? budget({ override_months: ["2027-02-01"] })
          : budget({ limit: sgd("900.00"), overridden: true, override_months: ["2026-12-01", "2027-02-01"] }),
      ],
      "DELETE /budgets/b1/months/2026-12": () => {
        cleared = true;
        return null;
      },
    });
    renderWithProviders(<BudgetsPage me={me} />, "/accounting/budgets?month=2026-12");
    expect(await screen.findByText(/Own limit also for.*February.*2027/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Use usual" }));
    expect(calls.some((c) => c.method === "DELETE" && c.path === "/budgets/b1/months/2026-12")).toBe(true);
    expect(await screen.findByRole("button", { name: /Set for December/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Use usual" })).toBeNull();
  });

  it("offers a limit for this month on its own page, beside the usual Change", async () => {
    mockApi({
      "GET /budgets": () => [budget()],
      "GET /budgets/month": () => ({
        currency: "SGD", total_out: sgd("0"), left_to_spend: sgd("0"), still_due_out: sgd("0"), income: sgd("0"),
        budget_left: null, spending_due: sgd("0"), budget_left_after_due: null, tighter: null, plan_warning: null, skipped: [],
      }),
      "GET /categories": () => [],
      "GET /bills": () => [],
      "GET /salary": () => null,
      "GET /subscriptions": () => ({ tracked: [], proposed: [], monthly_totals: [] }),
      "GET /wallets": () => [],
    });
    renderWithProviders(<BudgetsPage me={me} />, "/accounting/budgets");
    expect(await screen.findByRole("button", { name: /Set for November.*2026/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Change" })).toBeInTheDocument();
  });
});
