import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { mockApi, renderWithProviders } from "../testing";
import type { Meal } from "./bodyApi";
import { consented, day, hiddenDay, lunch, weight } from "./bodyFixtures";
import { ESTIMATE_DISCLAIMER } from "./estimateNote";
import { HealthHome } from "./HealthHome";

afterEach(() => vi.restoreAllMocks());

const laksa: Meal = {
  ...lunch,
  id: "m2",
  meal: "dinner",
  items: [
    {
      id: "i2",
      food_id: null,
      source_detail: "ai_estimate",
      name: "Laksa",
      grams: "400",
      label: "1 bowl",
      kind: "ai_estimate",
      cooking: null,
      note: null,
      nutrients: { kcal: "600", protein_g: "25", carbs_g: "70", fat_g: "25", fibre_g: null },
    },
  ],
};
const home = (over: Record<string, (body: unknown, url: URL) => unknown> = {}) =>
  mockApi({
    "GET /health/consent": () => consented,
    "GET /health/preferences": () => ({ unit: "kg" }),
    "GET /health/today": () => ({ routine: null, in_progress: null }),
    "GET /health/day": () => day({ meals: [lunch, laksa] }),
    "GET /health/weight": () => weight(),
    ...over,
  });

describe("estimated food", () => {
  it("says the figures are estimates in the Today food section, and not for a database food alone", async () => {
    home();
    renderWithProviders(<HealthHome />);
    await screen.findByRole("list", { name: "Meals today" });
    expect(screen.getByText(ESTIMATE_DISCLAIMER)).toBeInTheDocument();
  });

  it("says nothing of the kind with no estimate, or in numbers-free mode", async () => {
    home({ "GET /health/day": () => day({ meals: [lunch] }) });
    const first = renderWithProviders(<HealthHome />);
    await screen.findByRole("list", { name: "Meals today" });
    expect(screen.queryByText(ESTIMATE_DISCLAIMER)).toBeNull();
    first.unmount();
    vi.restoreAllMocks();
    home({ "GET /health/day": () => ({ ...hiddenDay(), meals: [{ ...laksa, totals: null, items: [{ ...laksa.items[0], nutrients: null }] }] }) });
    renderWithProviders(<HealthHome />);
    await screen.findByRole("list", { name: "Meals today" });
    expect(screen.queryByText(ESTIMATE_DISCLAIMER)).toBeNull();
  });

  it("edits the figures in the sheet: the grams rescale them, and saving sends them with the item's id", async () => {
    const calls = home({ "PATCH /health/meals/m2": () => laksa });
    renderWithProviders(<HealthHome />, "/health?meal=m2");
    const sheet = await screen.findByRole("dialog", { name: "Edit meal" });
    expect(within(sheet).getByText(ESTIMATE_DISCLAIMER)).toBeInTheDocument();
    const figures = within(sheet).getByRole("group", { name: "Figures for Laksa" });
    const grams = within(figures).getByLabelText("Grams");
    await userEvent.clear(grams);
    await userEvent.type(grams, "200");
    expect(within(figures).getByLabelText("kcal")).toHaveValue(300);
    expect(within(figures).getByLabelText("Protein (g)")).toHaveValue(12.5);
    const kcal = within(figures).getByLabelText("kcal");
    await userEvent.clear(kcal);
    await userEvent.type(kcal, "350");
    await userEvent.click(within(sheet).getByRole("button", { name: "Save meal" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
    expect(calls.find((c) => c.method === "PATCH")?.body).toMatchObject({
      meal: "dinner",
      items: [{ id: "i2", food_id: null, name: "Laksa", grams: "200", source_detail: "ai_estimate", estimate: { kcal: "350", protein_g: "12.5", carbs_g: "35", fat_g: "12.5" } }],
    });
  });

  it("changes only the slot without sending the foods when they weren't touched", async () => {
    const calls = home({ "PATCH /health/meals/m2": () => laksa });
    renderWithProviders(<HealthHome />, "/health?meal=m2");
    const sheet = await screen.findByRole("dialog", { name: "Edit meal" });
    await userEvent.click(within(sheet).getByRole("radio", { name: "Snack" }));
    await userEvent.click(within(sheet).getByRole("button", { name: "Save meal" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
    expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({ meal: "snack" });
  });

  it("won't save a figure that isn't a number", async () => {
    home();
    renderWithProviders(<HealthHome />, "/health?meal=m2");
    const sheet = await screen.findByRole("dialog", { name: "Edit meal" });
    const kcal = within(sheet).getByLabelText("kcal");
    await userEvent.clear(kcal);
    expect(within(sheet).getByRole("button", { name: "Save meal" })).toBeDisabled();
  });
});
