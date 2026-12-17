import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { mockApi, renderWithProviders } from "../testing";
import { HealthSettings } from "./HealthSettings";

afterEach(() => vi.restoreAllMocks());

describe("Settings > Health data", () => {
  it("withdraws consent after asking", async () => {
    const calls = mockApi({
      "GET /health/consent": () => ({ consented_at: "2026-11-20T08:00:00Z" }),
      "DELETE /health/consent": () => null,
    });
    renderWithProviders(<HealthSettings />);
    await userEvent.click(await screen.findByRole("button", { name: "Turn off Health" }));
    const box = screen.getByRole("group", { name: "Turn off Health" });
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    await userEvent.click(within(box).getByRole("button", { name: "Turn off Health" }));
    expect(await screen.findByText(/Health is off/)).toBeInTheDocument();
    expect(calls.filter((c) => c.method === "DELETE")).toHaveLength(1);
  });

  it("says Health is off when there is no consent", async () => {
    mockApi({ "GET /health/consent": () => ({ consented_at: null }) });
    renderWithProviders(<HealthSettings />);
    expect(await screen.findByRole("link", { name: "Turn it on" })).toHaveAttribute("href", "/health");
  });

  it("chooses the weight unit", async () => {
    let unit = "kg";
    const calls = mockApi({
      "GET /health/consent": () => ({ consented_at: null }),
      "GET /health/preferences": () => ({ unit }),
      "PUT /health/preferences": (b) => {
        unit = (b as { unit: string }).unit;
        return { unit };
      },
    });
    renderWithProviders(<HealthSettings />);
    const lb = await screen.findByRole("button", { name: "lb" });
    expect(screen.getByRole("button", { name: "kg" })).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(lb);
    expect(await screen.findByRole("button", { name: "lb" })).toHaveAttribute("aria-pressed", "true");
    expect(calls.filter((c) => c.method === "PUT")).toHaveLength(1);
  });
});

describe("Settings > Health data: your dishes", () => {
  const dish = { id: "d1", name: "chicken rice", aliases: [], kcal_per_100g: "200", protein_g_per_100g: "10", carbs_g_per_100g: "25.7", fat_g_per_100g: "6", usual_grams: "350" };
  const given = { "GET /health/consent": () => ({ consented_at: "2026-11-20T08:00:00Z" }), "GET /health/preferences": () => ({ unit: "kg" }), "GET /health/profile": () => null };

  it("lists the dishes, deletes one, and Undo puts it back", async () => {
    let dishes = [dish];
    const calls = mockApi({
      ...given,
      "GET /health/user-foods": () => dishes,
      "DELETE /health/user-foods/d1": () => {
        dishes = [];
        return null;
      },
      "POST /health/user-foods": () => {
        dishes = [dish];
        return dish;
      },
    });
    renderWithProviders(<HealthSettings />);
    const list = await screen.findByRole("list", { name: "Your dishes" });
    expect(list).toHaveTextContent("chicken rice");
    expect(list).toHaveTextContent("200 kcal per 100 g · usually 350 g");
    await userEvent.click(within(list).getByRole("button", { name: "Delete chicken rice" }));
    expect(await screen.findByText("Removed chicken rice.")).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "Your dishes" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(await screen.findByRole("list", { name: "Your dishes" })).toHaveTextContent("chicken rice");
    expect(calls.find((c) => c.method === "POST")?.body).toMatchObject({ name: "chicken rice", kcal_per_100g: "200", usual_grams: "350" });
  });

  it("shows nothing when there are no dishes or the list can't load", async () => {
    mockApi({ ...given, "GET /health/user-foods": () => [] });
    renderWithProviders(<HealthSettings />);
    await screen.findByText(/Nexus keeps your workouts/);
    expect(screen.queryByText("Your dishes")).toBeNull();
  });

  it("has no Undo in numbers-free mode, where the figures aren't sent", async () => {
    mockApi({
      ...given,
      "GET /health/user-foods": () => [{ ...dish, kcal_per_100g: null, protein_g_per_100g: null, carbs_g_per_100g: null, fat_g_per_100g: null, usual_grams: null }],
      "DELETE /health/user-foods/d1": () => null,
    });
    renderWithProviders(<HealthSettings />);
    const list = await screen.findByRole("list", { name: "Your dishes" });
    expect(list).not.toHaveTextContent("kcal");
    await userEvent.click(within(list).getByRole("button", { name: "Delete chicken rice" }));
    expect(await screen.findByText("Removed chicken rice.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });
});
