import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { mockApi, renderWithProviders } from "../testing";
import { ESTIMATE_DISCLAIMER } from "../health/estimateNote";
import { ViewCard } from "./ViewCard";
import { viewPath } from "./paths";
import type { CardView } from "./types";

const sgd = (amount: string) => ({ amount, currency: "SGD" });
const answer = (kind: string, caption: string, summary: unknown, params: Record<string, unknown> = {}) => ({
  view_id: kind,
  kind,
  params,
  caption,
  summary,
});

const NOV = { month: "2026-11" };

function draw(view: CardView, handlers: Record<string, (body: unknown, url: URL) => unknown>, onOpen = vi.fn()) {
  const calls = mockApi(handlers);
  renderWithProviders(<ViewCard view={view} onOpen={onOpen} />);
  return { calls, onOpen };
}

describe("a card for each kind of view", () => {
  it("shows the month outlook with its in and out bars", async () => {
    draw(
      { kind: "finance.month_outlook", params: NOV, focus: true },
      {
        "GET /views/finance.month_outlook": () =>
          answer("finance.month_outlook", "Your outlook for November 2026", {
            status: "ok",
            received: sgd("5000.00"),
            spent: sgd("2100.50"),
            overall: sgd("2899.50"),
            headroom: sgd("900.00"),
            shortfall: null,
          }, NOV),
      },
    );
    const card = await screen.findByRole("region", { name: "Your outlook for November 2026" });
    expect(await within(card).findByText("Left at month end")).toBeInTheDocument();
    expect(within(card).getByText(/2,899\.50/)).toBeInTheDocument();
    expect(within(card).getByRole("img", { name: /Received SGD\s?5,000\.00, spent SGD\s?2,100\.50/ })).toBeInTheDocument();
    expect(within(card).getByText(/In · SGD\s?5,000\.00/)).toBeInTheDocument();
    expect(within(card).getByText(/Out · SGD\s?2,100\.50/)).toBeInTheDocument();
    expect(within(card).getByText("Room to spare")).toBeInTheDocument();
  });

  it("names a shortfall as short, in words", async () => {
    draw(
      { kind: "finance.month_outlook", params: NOV, focus: false },
      {
        "GET /views/finance.month_outlook": () =>
          answer("finance.month_outlook", "Your outlook", { status: "short", received: sgd("100"), spent: sgd("300"), overall: sgd("-200"), headroom: null, shortfall: sgd("200") }),
      },
    );
    expect(await screen.findByText("Short at month end")).toBeInTheDocument();
  });

  it("shows budgets as what is left to spend, close ones in rust and over ones in words", async () => {
    draw(
      { kind: "finance.budgets", params: NOV, focus: false },
      {
        "GET /categories/colours": () => ({ Transport: 1, Dining: 2, Fun: 3 }),
        "GET /views/finance.budgets": () =>
          answer("finance.budgets", "Your budgets for November 2026", {
            count: 6,
            over: 1,
            budgets: [
              { name: "Dining", spent: sgd("240"), limit: sgd("200"), left: sgd("-40"), percent: 120 },
              { name: "Groceries", spent: sgd("341.80"), limit: sgd("375"), left: sgd("33.20"), percent: 91 },
              { name: "Transport", spent: sgd("50"), limit: sgd("100"), left: sgd("50"), percent: 50 },
              { name: "Fun", spent: sgd("10"), limit: sgd("100"), left: sgd("90"), percent: 10 },
              { name: "Gifts", spent: sgd("0"), limit: sgd("100"), left: sgd("100"), percent: 0 },
              { name: "Health", spent: sgd("0"), limit: sgd("100"), left: sgd("100"), percent: 0 },
            ],
          }),
      },
    );
    const card = await screen.findByRole("region", { name: "Your budgets for November 2026" });
    expect(await within(card).findByText("Left to spend")).toBeInTheDocument();
    expect(within(card).getByText(/SGD\s?40(\.00)? over/)).toHaveClass("vc-over");
    expect(within(card).getByText(/SGD\s?33\.20 left/)).toHaveClass("vc-warn");
    expect(within(card).getByText(/SGD\s?50(\.00)? left/)).not.toHaveClass("vc-warn", "vc-over");
    expect(within(card).getByText(/SGD\s?341\.80 of SGD\s?375/)).toBeInTheDocument();
    expect(within(card).getAllByRole("meter")).toHaveLength(4);
    // Each budget's track is filled in its category's own colour, not its place in the list.
    await waitFor(() =>
      expect([...card.querySelectorAll(".vc-track i")].map((i) => i.className)).toEqual(["sw-2", "rest", "sw-1", "sw-3"]),
    );
    expect(within(card).queryByText("Gifts")).toBeNull(); // compact: the first four
    expect(within(card).getByText(/2 more/)).toBeInTheDocument();
  });

  it("says a budget's share used when an older server sends no left", async () => {
    draw(
      { kind: "finance.budgets", params: NOV, focus: false },
      {
        "GET /views/finance.budgets": () =>
          answer("finance.budgets", "Your budgets", {
            count: 1,
            over: 0,
            budgets: [{ name: "Dining", spent: sgd("100"), limit: sgd("200"), percent: 50 }],
          }),
      },
    );
    expect(await screen.findByText("50% used")).toBeInTheDocument();
  });

  it("shows spending by category, a bar and its rows", async () => {
    draw(
      { kind: "finance.spending", params: NOV, focus: true },
      {
        "GET /categories/colours": () => ({ Transport: 1, Dining: 3 }),
        "GET /views/finance.spending": () =>
          answer("finance.spending", "Where your money went in November 2026", {
            spent: sgd("300"),
            count: 12,
            categories: [
              { name: "Dining", total: sgd("200") },
              { name: "Transport", total: sgd("100") },
            ],
          }),
      },
    );
    const card = await screen.findByRole("region", { name: "Where your money went in November 2026" });
    expect(await within(card).findByText("12 entries")).toBeInTheDocument();
    expect(within(card).getByRole("list", { name: "Spending by category" })).toBeInTheDocument();
    expect(card.querySelectorAll(".split-bar span")).toHaveLength(2);
    // The legend names each category with its own swatch, and the bar's segments match.
    await waitFor(() =>
      expect([...card.querySelectorAll(".vc-legend .swatch")].map((i) => i.className)).toEqual(["swatch sw-3", "swatch sw-1"]),
    );
    expect([...card.querySelectorAll(".split-bar span")].map((i) => i.className)).toEqual(["sw-3", "sw-1"]);
  });

  it("shows a trip's budget", async () => {
    draw(
      { kind: "travel.trip_budget", params: { trip_id: "t1" }, focus: false },
      {
        "GET /views/travel.trip_budget": () =>
          answer("travel.trip_budget", "Your trip's budget", { budget: sgd("3000"), spent: sgd("1200"), left: sgd("1800"), percent: 40, to_spend: sgd("1500") }),
      },
    );
    const card = await screen.findByRole("region", { name: "Your trip's budget" });
    expect(await within(card).findByText("Left in the budget")).toBeInTheDocument();
    expect(within(card).getByText("40% spent")).toBeInTheDocument();
  });

  describe("a trip's plan", () => {
    const plan = (over: Record<string, unknown> = {}) => ({
      destination: "Tokyo", start: "2027-01-21", end: "2027-01-23", days: 3, planned: 4, todos_open: 2,
      next: [{ day: "2027-01-21", items: ["10:00 teamLab", "Dinner in Shinjuku"] }], shared_by: null, ...over,
    });
    const show = (figures: Record<string, unknown>) =>
      draw(
        { kind: "travel.trip_plan", params: { trip_id: "t1" }, focus: false },
        { "GET /views/travel.trip_plan": () => answer("travel.trip_plan", "Your Tokyo plan", figures) },
      );

    it("shows the destination, dates, counts and the next day's items", async () => {
      show(plan());
      const card = await screen.findByRole("region", { name: "Your Tokyo plan" });
      expect(await within(card).findByText("Tokyo")).toBeInTheDocument();
      expect(within(card).getByText("21–23 Jan")).toBeInTheDocument();
      expect(within(card).getByText("4 plans over 3 days · 2 to-dos")).toBeInTheDocument();
      expect(within(card).getByText("Thu 21 Jan")).toBeInTheDocument();
      expect(within(card).getByText("10:00 teamLab · Dinner in Shinjuku")).toBeInTheDocument();
      expect(within(card).queryByText(/Shared by/)).toBeNull();
    });

    it("says so when nothing is planned", async () => {
      show(plan({ planned: 0, todos_open: 0, next: [] }));
      const card = await screen.findByRole("region", { name: "Your Tokyo plan" });
      expect(await within(card).findByText("Nothing planned yet")).toBeInTheDocument();
    });

    it("says who shared it", async () => {
      show(plan({ shared_by: "Mei" }));
      const card = await screen.findByRole("region", { name: "Your Tokyo plan" });
      expect(await within(card).findByText("Shared by Mei")).toBeInTheDocument();
    });

    it("uses the singular and leaves out zero to-dos", async () => {
      show(plan({ days: 1, planned: 1, todos_open: 0, end: "2027-01-21" }));
      const card = await screen.findByRole("region", { name: "Your Tokyo plan" });
      expect(await within(card).findByText("1 plan over 1 day")).toBeInTheDocument();
    });
  });

  it("shows the portfolio with signed changes", async () => {
    draw(
      { kind: "invest.portfolio", params: {}, focus: false },
      {
        "GET /views/invest.portfolio": () =>
          answer("invest.portfolio", "Your portfolio", { holdings: 3, value: sgd("10000"), cost: sgd("9000"), gain: sgd("1000"), day_change: sgd("-50"), as_of: null }),
      },
    );
    const card = await screen.findByRole("region", { name: "Your portfolio" });
    expect(await within(card).findByText(/\+SGD\s?1,000/)).toBeInTheDocument();
    expect(within(card).getByText(/−SGD\s?50/)).toBeInTheDocument();
  });

  it("shows the day's change big and a bar for each mover, to one scale", async () => {
    draw(
      { kind: "invest.portfolio", params: {}, focus: false },
      {
        "GET /views/invest.portfolio": () =>
          answer("invest.portfolio", "Your portfolio", {
            holdings: 5,
            value: sgd("20000"),
            cost: sgd("19000"),
            gain: sgd("1000"),
            day_change: sgd("-544.52"),
            as_of: "2026-11-27",
            movers: [
              { symbol: "NVDA", change_pct: "-8.23", price: { amount: "120.5", currency: "USD" } },
              { symbol: "MSFT", change_pct: "-2.59", price: { amount: "410", currency: "USD" } },
              { symbol: "VOO", change_pct: "-2.28", price: { amount: "500", currency: "USD" } },
              { symbol: "AAPL", change_pct: "1.4", price: { amount: "200", currency: "USD" } },
            ],
          }),
      },
    );
    const card = await screen.findByRole("region", { name: "Your portfolio" });
    expect(await within(card).findByText(/−SGD\s?544\.52/)).toBeInTheDocument();
    const movers = within(within(card).getByRole("list", { name: "Biggest moves" })).getAllByRole("listitem");
    expect(movers).toHaveLength(3); // compact: the top three
    expect(movers[0]).toHaveTextContent("NVDA");
    expect(movers[0]).toHaveTextContent("−8.23%");
    expect(movers[0].querySelector("i")).toHaveStyle({ width: "100%" });
    expect(movers[1].querySelector("i")).toHaveStyle({ width: `${(2.59 / 8.23) * 100}%` });
    expect(movers[1].querySelector("i")).toHaveClass("vc-down-bar");
  });

  it("shows today's food and workout", async () => {
    draw(
      { kind: "health.today", params: {}, focus: true },
      {
        "GET /views/health.today": () =>
          answer("health.today", "Your day", { day: "2026-11-27", meals: 2, kcal: "1600", protein_g: "90", kcal_target: "2200", estimated: true, workout: { state: "planned", routine: "Push day", exercises: 5 } }),
      },
    );
    const card = await screen.findByRole("region", { name: "Your day" });
    expect(await within(card).findByText("2 logged")).toBeInTheDocument();
    expect(within(card).getByText(/about 1,600 kcal/)).toBeInTheDocument();
    expect(within(card).getByText("Push day")).toBeInTheDocument();
    expect(within(card).getByText(ESTIMATE_DISCLAIMER)).toBeInTheDocument();
  });

  it("doesn't call the user's own or the database's figures an estimate", async () => {
    draw(
      { kind: "health.today", params: {}, focus: true },
      { "GET /views/health.today": () => answer("health.today", "Your day", { day: "2026-11-27", meals: 1, kcal: "600", estimated: false }) },
    );
    const card = await screen.findByRole("region", { name: "Your day" });
    expect(await within(card).findByText(/about 600 kcal/)).toBeInTheDocument();
    expect(within(card).queryByText(ESTIMATE_DISCLAIMER)).toBeNull();
  });

  it("says today's food in words and no numbers in numbers-free mode", async () => {
    draw(
      { kind: "health.today", params: {}, focus: true },
      { "GET /views/health.today": () => answer("health.today", "Your day", { day: "2026-11-27", meals: 1 }) },
    );
    const card = await screen.findByRole("region", { name: "Your day" });
    expect(await within(card).findByText("1 logged")).toBeInTheDocument();
    expect(within(card).queryByText(/kcal/)).toBeNull();
    expect(within(card).queryByText(/\bg\b/)).toBeNull();
    expect(within(card).queryByText(ESTIMATE_DISCLAIMER)).toBeNull();
  });

  it("shows the weight trend with a sparkline", async () => {
    draw(
      { kind: "health.weight_trend", params: {}, focus: false },
      {
        "GET /views/health.weight_trend": () =>
          answer("health.weight_trend", "Your weight trend", { hidden: false, trend_words: "slowly down", trend_kg: "82.4", kg_a_week: "-0.3", weigh_ins: 3 }),
        "GET /health/weight": () => ({
          hidden: false,
          trend_words: "slowly down",
          points: [
            { date: "2026-11-10", scale_kg: "83.2", trend_kg: "83.0" },
            { date: "2026-11-17", scale_kg: "82.6", trend_kg: "82.7" },
            { date: "2026-11-24", scale_kg: "82.1", trend_kg: "82.4" },
          ],
        }),
        "GET /health/preferences": () => ({ unit: "kg" }),
      },
    );
    const card = await screen.findByRole("region", { name: "Your weight trend" });
    expect(await within(card).findByText(/82\.4 kg/)).toBeInTheDocument();
    expect(await within(card).findByRole("img", { name: "Weight trend, slowly down" })).toBeInTheDocument();
  });

  it("gives only the direction in words in numbers-free mode", async () => {
    draw(
      { kind: "health.weight_trend", params: {}, focus: false },
      { "GET /views/health.weight_trend": () => answer("health.weight_trend", "Your weight trend", { hidden: true, trend_words: "slowly down" }) },
    );
    const card = await screen.findByRole("region", { name: "Your weight trend" });
    expect(await within(card).findByText("Slowly down")).toBeInTheDocument();
    expect(card.querySelector("svg")).toBeNull();
    expect(within(card).queryByText(/kg/)).toBeNull();
  });

  it("resumes an open workout by opening its page", async () => {
    const user = userEvent.setup();
    const { onOpen } = draw(
      { kind: "health.workout", params: {}, focus: false },
      { "GET /views/health.workout": () => answer("health.workout", "Your workout", { state: "open", started_at: "2026-11-27T08:00:00Z" }) },
    );
    await user.click(await screen.findByRole("button", { name: "Resume" }));
    expect(onOpen).toHaveBeenCalledWith("/health/gym");
  });

  it("starts the planned routine with the same call as the Gym page, then opens it", async () => {
    const user = userEvent.setup();
    const routine = { id: "r1", name: "Push day", slots: [] };
    const calls = mockApi({
      "GET /views/health.workout": () => answer("health.workout", "Your workout", { state: "planned", routine: "Push day", exercises: 5 }),
      "GET /health/today": () => ({ routine, in_progress: null }),
      "POST /health/workouts": () => ({ id: "w1" }),
    });
    const onOpen = vi.fn();
    renderWithProviders(<ViewCard view={{ kind: "health.workout", params: {}, focus: false }} onOpen={onOpen} />);
    await user.click(await screen.findByRole("button", { name: "Start" }));
    await waitFor(() => expect(onOpen).toHaveBeenCalledWith("/health/gym"));
    expect(calls.find((c) => c.method === "POST" && c.path === "/health/workouts")?.body).toEqual({ routine_id: "r1" });
  });

  it("has no Start on a rest day", async () => {
    draw(
      { kind: "health.workout", params: {}, focus: false },
      { "GET /views/health.workout": () => answer("health.workout", "Your workout", { state: "rest" }) },
    );
    await screen.findByText("Rest day");
    expect(screen.queryByRole("button", { name: "Start" })).toBeNull();
  });

  it("shows records", async () => {
    draw(
      { kind: "health.records", params: {}, focus: false },
      {
        "GET /views/health.records": () =>
          answer("health.records", "Your records", { records: [{ exercise: "Barbell bench press", heaviest_kg: "100", e1rm_kg: "112.5", sessions: 6 }] }),
        "GET /health/preferences": () => ({ unit: "kg" }),
      },
    );
    const card = await screen.findByRole("region", { name: "Your records" });
    expect(await within(card).findByText("Barbell bench press")).toBeInTheDocument();
    expect(within(card).getByText("6 sessions")).toBeInTheDocument();
  });
});

describe("how a card loads", () => {
  it("shows the frame's summary while the figures load, then the fresh ones", async () => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => (release = resolve));
    mockApi({
      "GET /views/invest.portfolio": async () => {
        await gate;
        return answer("invest.portfolio", "Your portfolio", { holdings: 3, value: sgd("10500"), cost: sgd("9000"), gain: sgd("1500"), day_change: null, as_of: null });
      },
    });
    renderWithProviders(
      <ViewCard
        view={{ kind: "invest.portfolio", params: {}, focus: false, caption: "Your portfolio", summary: { holdings: 3, value: sgd("10000"), cost: sgd("9000"), gain: sgd("1000"), day_change: null, as_of: null } }}
        onOpen={() => {}}
      />,
    );
    expect(await screen.findByText(/10,000/)).toBeInTheDocument();
    release();
    expect(await screen.findByText(/10,500/)).toBeInTheDocument();
  });

  it("says it couldn't load, with a Retry that fetches again", async () => {
    const user = userEvent.setup();
    let fail = true;
    mockApi({
      "GET /views/finance.budgets": () =>
        fail ? new Response(JSON.stringify({ detail: "no" }), { status: 500 }) : answer("finance.budgets", "Your budgets", { count: 0, over: 0, budgets: [] }),
    });
    renderWithProviders(<ViewCard view={{ kind: "finance.budgets", params: NOV, focus: false }} onOpen={() => {}} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't load this view.");
    fail = false;
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("No budgets set for this month.")).toBeInTheDocument();
  });

  it("sends the params as the query and Open gives the page's path", async () => {
    const user = userEvent.setup();
    const { calls, onOpen } = draw(
      { kind: "finance.budgets", params: NOV, focus: false },
      { "GET /views/finance.budgets": () => answer("finance.budgets", "Your budgets for November 2026", { count: 0, over: 0, budgets: [] }, NOV) },
    );
    await screen.findByRole("region", { name: "Your budgets for November 2026" });
    expect(calls[0]).toMatchObject({ method: "GET", path: "/views/finance.budgets" });
    await user.click(screen.getByRole("button", { name: "Open Your budgets for November 2026" }));
    expect(onOpen).toHaveBeenCalledWith("/accounting/budgets?month=2026-11");
  });

  it("waits to fetch a history card until it is scrolled to", async () => {
    let seen: ((entries: { isIntersecting: boolean }[]) => void) | undefined;
    vi.stubGlobal(
      "IntersectionObserver",
      class {
        constructor(cb: typeof seen) {
          seen = cb;
        }
        observe() {}
        disconnect() {}
      },
    );
    const calls = mockApi({ "GET /views/finance.budgets": () => answer("finance.budgets", "Your budgets", { count: 0, over: 0, budgets: [] }) });
    renderWithProviders(<ViewCard view={{ kind: "finance.budgets", params: NOV, focus: false }} lazy onOpen={() => {}} />);
    expect(screen.getByRole("region", { name: "Your budgets" })).toBeInTheDocument(); // the kind's name stands in for the caption
    expect(calls).toHaveLength(0);
    seen?.([{ isIntersecting: true }]);
    await waitFor(() => expect(calls.filter((c) => c.path.startsWith("/views/"))).toHaveLength(1));
    vi.unstubAllGlobals();
  });
});

describe("a logged entry", () => {
  const ENTRY = { transaction_id: "tx-1" };
  const entry = (over: Record<string, unknown> = {}) =>
    answer(
      "finance.entry",
      "Logged entry",
      {
        id: "tx-1",
        merchant: "Kopi Corner",
        note: null,
        category: "Dining Out",
        amount: sgd("5.50"),
        direction: "out",
        date: "2026-11-27",
        days_ago: 0,
        split: null,
        undone: false,
        undoable: true,
        ...over,
      },
      ENTRY,
    );

  it("is one compact row: merchant, category and day, the amount and an Undo, with no heading or Open", async () => {
    draw({ kind: "finance.entry", params: ENTRY, focus: true }, { "GET /views/finance.entry": () => entry() });
    const card = await screen.findByRole("region", { name: "Logged: Kopi Corner" });
    expect(within(card).getByText("Kopi Corner")).toBeInTheDocument();
    expect(within(card).getByText("Dining Out · today")).toBeInTheDocument();
    expect(within(card).getByText(/SGD\s?5\.50/)).toBeInTheDocument();
    expect(within(card).getByRole("button", { name: "Undo Kopi Corner" })).toBeInTheDocument();
    expect(screen.queryByRole("heading")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Open/ })).not.toBeInTheDocument();
  });

  it("says yesterday, an older day, who it was split with and money in", async () => {
    draw(
      { kind: "finance.entry", params: ENTRY, focus: false },
      { "GET /views/finance.entry": () => entry({ days_ago: 1, split: { people: ["Ann"], owed: [] } }) },
    );
    expect(await screen.findByText("Dining Out · yesterday · split with Ann")).toBeInTheDocument();
  });

  it("shows money in with a plus and a plain title when there is no merchant", async () => {
    draw(
      { kind: "finance.entry", params: ENTRY, focus: false },
      { "GET /views/finance.entry": () => entry({ merchant: null, category: null, direction: "in", days_ago: 5, date: "2026-11-22" }) },
    );
    const card = await screen.findByRole("region", { name: "Logged: Income" });
    expect(within(card).getByText(/^\+SGD/)).toBeInTheDocument();
    // The date is in the reader's locale: "22 Nov" (en-SG, en-GB) or "Nov 22" (en-US, as on CI).
    expect(within(card).getByText(/^Money in · (22 Nov|Nov 22)$/)).toBeInTheDocument();
  });

  it("Undo removes that entry only, tells the page and then shows it undone, with no button", async () => {
    const user = userEvent.setup();
    let undone = false;
    const onChanged = vi.fn();
    const calls = mockApi({
      "GET /views/finance.entry": () => entry({ undone, undoable: !undone }),
      "DELETE /transactions/tx-1": () => {
        undone = true;
        return { id: "tx-1" };
      },
    });
    renderWithProviders(<ViewCard view={{ kind: "finance.entry", params: ENTRY, focus: true }} onOpen={() => {}} onChanged={onChanged} />);
    await user.click(await screen.findByRole("button", { name: "Undo Kopi Corner" }));
    expect(await screen.findByText("Undone")).toBeInTheDocument();
    expect(calls.filter((c) => c.method === "DELETE")).toEqual([{ method: "DELETE", path: "/transactions/tx-1", body: undefined }]);
    expect(onChanged).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("button", { name: /Undo/ })).not.toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Logged: Kopi Corner" })).toHaveAttribute("data-undone", "true");
  });

  it("opens already undone when it was removed before (a history line)", async () => {
    draw({ kind: "finance.entry", params: ENTRY, focus: false }, { "GET /views/finance.entry": () => entry({ undone: true, undoable: false }) });
    expect(await screen.findByText("Undone")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Undo/ })).not.toBeInTheDocument();
  });

  it("says when Undo fails and leaves the button", async () => {
    const user = userEvent.setup();
    mockApi({
      "GET /views/finance.entry": () => entry(),
      "DELETE /transactions/tx-1": () => new Response(JSON.stringify({ detail: "That's gone" }), { status: 404 }),
    });
    renderWithProviders(<ViewCard view={{ kind: "finance.entry", params: ENTRY, focus: true }} onOpen={() => {}} />);
    await user.click(await screen.findByRole("button", { name: "Undo Kopi Corner" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Undo Kopi Corner" })).toBeEnabled();
  });

  it("loads, and fails with a Retry", async () => {
    const user = userEvent.setup();
    let fail = true;
    draw(
      { kind: "finance.entry", params: ENTRY, focus: true },
      { "GET /views/finance.entry": () => (fail ? new Response("{}", { status: 500 }) : entry()) },
    );
    expect(screen.getByText("Loading…")).toBeInTheDocument();
    expect(await screen.findByText("Couldn't load this entry.")).toBeInTheDocument();
    fail = false;
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Kopi Corner")).toBeInTheDocument();
  });
});

describe("where Open goes", () => {
  it.each([
    ["finance.month_outlook", { month: "2026-10" }, "/accounting?month=2026-10"],
    ["finance.spending", { month: "2026-10" }, "/accounting?month=2026-10"],
    ["finance.budgets", { month: "2026-10" }, "/accounting/budgets?month=2026-10"],
    ["finance.entry", { transaction_id: "x" }, "/accounting/ledger"],
    ["travel.trip_budget", { trip_id: "abc" }, "/travel/trips/abc?tab=money"],
    ["travel.trip_plan", { trip_id: "abc" }, "/travel/trips/abc?tab=plan"],
    ["travel.trip_plan", {}, "/travel"],
    ["invest.portfolio", {}, "/investment"],
    ["health.today", { day: "2026-11-20" }, "/health?day=2026-11-20"],
    ["health.today", {}, "/health"],
    ["health.weight_trend", {}, "/health?weight=trend"],
    ["health.workout", { state: "open" }, "/health/gym"],
    ["health.records", {}, "/health/gym/history"],
  ])("%s %j -> %s", (kind, params, path) => {
    expect(viewPath(kind, params)).toBe(path);
  });

  it("has no page for a kind it doesn't know", () => {
    expect(viewPath("finance.nothing", {})).toBeNull();
  });
});
