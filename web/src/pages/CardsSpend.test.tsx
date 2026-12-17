import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { AllCardSpend, Me, Spending, Summary, Wallet } from "../api";
import { mockApi, renderWithProviders } from "../testing";
import { Dashboard } from "./Dashboard";

const me: Me = {
  user: { telegram_user_id: 1, role: "owner", home_currency: "SGD", timezone: "Asia/Singapore" },
  csrf_token: "csrf",
  preferences: { track_cards: true },
};
const sgd = (amount: string) => ({ amount, currency: "SGD" });
const wallet = (over: Partial<Wallet>): Wallet => ({ id: "w", name: "Wallet", kind: "card", match_words: [], ...over });
const wallets: Wallet[] = [
  wallet({ id: "w-spending", name: "Main account", kind: "spending" }),
  wallet({ id: "w-citi", name: "Citi PremierMiles", last4: "4321" }),
  wallet({ id: "w-dbs", name: "DBS Altitude" }),
];
const summary: Summary = {
  start: "2026-10-01",
  end: "2026-10-31",
  currency: "SGD",
  totals: [{ direction: "out", total: sgd("700.00"), count: 8, converted: [], unconverted: [] }],
  by_category: [],
};
const spending: Spending = { currency: "SGD", months: [], last_month_to_date: sgd("0"), budget: null };
const cards: AllCardSpend = {
  month: "2026-10",
  wallets: [
    { wallet_id: "w-dbs", total: sgd("300.0000"), count: 1, unconverted: [] },
    { wallet_id: "w-citi", total: sgd("1240.0000"), count: 38, unconverted: [{ amount: "5000.0000", currency: "JPY" }] },
  ],
  no_card: { total: sgd("60.0000"), count: 2, unconverted: [] },
};

function serve(all: () => unknown = () => cards, list: Wallet[] = wallets) {
  return mockApi({
    "GET /summary": () => summary,
    "GET /spending/months": () => spending,
    "GET /budgets": () => [],
    "GET /transactions": () => ({ items: [], next_cursor: null }),
    "GET /ious": () => [],
    "GET /wallets": () => list,
    "GET /wallets/spend": all,
  });
}
const renderOverview = (who: Me) => renderWithProviders(<Dashboard me={who} onAsk={() => {}} />);
const section = async () => within(await screen.findByRole("region", { name: "Cards" }));

describe("Cards on the Money overview", () => {
  it("lists each card that has spending, one request in all, each opening the ledger for it and the month", async () => {
    const calls = serve();
    renderOverview(me);
    const rows = within(await screen.findByRole("list", { name: "What each card paid for" }));
    const links = rows.getAllByRole("link");
    expect(links.map((l) => l.textContent)).toEqual([
      expect.stringContaining("DBS Altitude"),
      expect.stringContaining("Citi PremierMiles ·· 4321"),
      expect.stringContaining("No card noted"),
    ]);
    expect(links[1]).toHaveTextContent("38 purchases");
    expect(links[1]).toHaveTextContent("left out: no rate");
    expect(links[0]).toHaveTextContent("1 purchase");
    expect(links[1].getAttribute("href")).toMatch(/paid_with=w-citi&start=\d{4}-\d{2}-01&end=\d{4}-\d{2}-\d{2}$/);
    expect(links[2].getAttribute("href")).toMatch(/paid_with=none&start=/);
    expect(calls.filter((c) => c.path === "/wallets/spend")).toHaveLength(1);
    expect(calls.some((c) => /^\/wallets\/[^/]+\/spend$/.test(c.path) && c.path !== "/wallets/spend")).toBe(false);
  });

  it("asks for the month picked", async () => {
    const calls = serve();
    renderWithProviders(<Dashboard me={me} onAsk={() => {}} />, "/accounting?month=2026-08");
    const rows = within(await screen.findByRole("list", { name: "What each card paid for" }));
    expect(calls.find((c) => c.path === "/wallets/spend")).toBeDefined();
    expect(rows.getAllByRole("link")[0].getAttribute("href")).toBe("/accounting/ledger?paid_with=w-dbs&start=2026-08-01&end=2026-08-31");
  });

  it("says when there is nothing", async () => {
    serve(() => ({ month: "2026-10", wallets: [], no_card: { total: sgd("0"), count: 0, unconverted: [] } }));
    renderOverview(me);
    expect(await screen.findByText("Nothing on your cards this month")).toBeVisible();
  });

  it("shows an error with a Retry", async () => {
    let fail = true;
    serve(() => {
      if (fail) return new Response(JSON.stringify({ detail: "no" }), { status: 500 });
      return cards;
    });
    renderOverview(me);
    const region = await section();
    expect(await region.findByText("Couldn't load what your cards paid for.")).toBeVisible();
    fail = false;
    await userEvent.click(region.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(screen.getByRole("list", { name: "What each card paid for" })).toBeVisible());
  });

  it("is not there without card tracking, or without a card wallet", async () => {
    const calls = serve();
    const first = renderOverview({ ...me, preferences: { track_cards: false } });
    await screen.findByRole("heading", { name: "This month" });
    expect(screen.queryByRole("region", { name: "Cards" })).toBeNull();
    expect(calls.some((c) => c.path === "/wallets/spend")).toBe(false);
    first.unmount();

    const none = serve(() => cards, [wallets[0]]);
    renderOverview(me);
    await screen.findByRole("heading", { name: "This month" });
    await waitFor(() => expect(none.some((c) => c.path === "/wallets")).toBe(true));
    expect(screen.queryByRole("region", { name: "Cards" })).toBeNull();
    expect(none.some((c) => c.path === "/wallets/spend")).toBe(false);
  });
});
