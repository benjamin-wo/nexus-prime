import { screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { Me, Summary } from "../api";
import { mockApi, renderWithProviders } from "../testing";
import { Dashboard } from "./Dashboard";

const me: Me = {
  user: { telegram_user_id: 1, role: "owner", home_currency: "SGD", timezone: "Asia/Singapore" },
  csrf_token: "csrf",
};
const sgd = (amount: string) => ({ amount, currency: "SGD" });
const summary: Summary = {
  start: "2026-12-01",
  end: "2026-12-19",
  currency: "SGD",
  totals: [{ direction: "out", total: sgd("700.00"), count: 8, converted: [], unconverted: [] }],
  by_category: [{ category_id: "food", category_name: "Dining Out", total: sgd("300.00"), count: 5 }],
};

describe("Money while it loads", () => {
  it("holds the place of the date line, headline and sections, so nothing is inserted above them later", async () => {
    let answer!: (s: Summary) => void;
    mockApi({
      "GET /summary": () => new Promise((resolve) => (answer = resolve)),
      "GET /spending/months": () => ({ currency: "SGD", months: [], last_month_to_date: sgd("0"), budget: null }),
      "GET /budgets": () => [],
      "GET /transactions": () => new Promise(() => undefined),
      "GET /ious": () => [],
      "GET /wallets": () => [],
    });
    renderWithProviders(<Dashboard me={me} onAsk={() => {}} />);

    // No bare "Loading…" paragraph: placeholders the size of what is coming.
    expect(document.querySelectorAll("p.state")).toHaveLength(0);
    const head = document.querySelector(".page-head .muted");
    expect(head?.querySelector(".skeleton")).not.toBeNull();
    expect(document.querySelector(".overview-headline .skeleton")).not.toBeNull();
    expect(document.querySelector("#by-category .skeleton, [aria-labelledby='by-category'] .skeleton")).not.toBeNull();

    answer(summary);
    await waitFor(() => expect(document.querySelector(".overview-headline .skeleton")).toBeNull());
    // The same elements, filled in: the line under the title and the headline were there all along.
    expect(document.querySelector(".page-head .muted")).toBe(head);
    expect(head).toHaveTextContent("2026");
    expect(document.querySelector(".overview-headline")).toHaveTextContent("700.00");
    expect(await screen.findByText("Dining Out")).toBeInTheDocument();
  });

  it("holds a line for the conversion note, and fills that same line when the month has foreign spending", async () => {
    let answer!: (s: Summary) => void;
    mockApi({
      "GET /summary": () => new Promise((resolve) => (answer = resolve)),
      "GET /spending/months": () => ({ currency: "SGD", months: [], last_month_to_date: sgd("0"), budget: null }),
      "GET /budgets": () => [],
      "GET /transactions": () => new Promise(() => undefined),
      "GET /ious": () => [],
      "GET /wallets": () => [],
    });
    renderWithProviders(<Dashboard me={me} onAsk={() => {}} />);

    const held = document.querySelector(".overview-headline + p.caption");
    expect(held?.querySelector(".skeleton")).not.toBeNull();

    answer({
      ...summary,
      totals: [{ direction: "out", total: sgd("700.00"), count: 8, converted: [{ amount: "10.34", currency: "USD" }], unconverted: [] }],
    });
    await waitFor(() => expect(document.querySelector(".overview-headline")).toHaveTextContent("700.00"));
    const note = document.querySelector(".overview-headline + p.caption");
    expect(note).toBe(held);
    expect(note?.querySelector(".skeleton")).toBeNull();
    expect(note).toHaveTextContent(/Includes USD\s10\.34, converted/);
  });

  it("shows no note line once a month with no foreign spending has loaded", async () => {
    mockApi({
      "GET /summary": () => summary,
      "GET /spending/months": () => ({ currency: "SGD", months: [], last_month_to_date: sgd("0"), budget: null }),
      "GET /budgets": () => [],
      "GET /transactions": () => new Promise(() => undefined),
      "GET /ious": () => [],
      "GET /wallets": () => [],
    });
    renderWithProviders(<Dashboard me={me} onAsk={() => {}} />);
    await waitFor(() => expect(document.querySelector(".overview-headline")).toHaveTextContent("700.00"));
    expect(document.querySelector(".overview-headline + p.caption")).toBeNull();
  });
});
