import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import type { MenuPreferences } from "../departments";
import { Library } from "./Library";

function open(preferences?: MenuPreferences, at = "/app") {
  render(
    <MemoryRouter initialEntries={[at]}>
      <Library preferences={preferences} close={() => {}} />
    </MemoryRouter>,
  );
  return screen.getByRole("navigation", { name: "Library pages" });
}
const names = (nav: HTMLElement) => within(nav).getAllByRole("link").map((a) => a.querySelector("strong")?.textContent);

describe("Library", () => {
  it("finds a page by what you type: 'budget' finds Budgets", async () => {
    const pages = open({ show_invest: true, show_travel: true, show_health: true });
    await userEvent.type(screen.getByRole("searchbox", { name: "Search Library" }), "budget");
    const link = within(pages).getByRole("link", { name: /Budgets/ });
    expect(link).toHaveAttribute("href", "/accounting/budgets");
    expect(within(pages).queryByRole("link", { name: /Investment/ })).toBeNull();
  });

  it("searches areas hidden from the menu too", async () => {
    const pages = open({ show_invest: false, show_travel: false });
    await userEvent.type(screen.getByRole("searchbox", { name: "Search Library" }), "trips");
    expect(within(pages).getAllByRole("link").some((a) => a.getAttribute("href")?.startsWith("/travel"))).toBe(true);
  });

  it("lists only the menu's areas until Browse all, and toggles back", async () => {
    const pages = open({ show_invest: true, show_travel: false, show_health: false });
    expect(names(pages)).toEqual(["Money", "Investment"]);
    expect(screen.getByText("In your menu")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Browse all" }));
    expect(names(pages)).toEqual(["Money", "Investment", "Travel", "Health"]);
    expect(screen.getByText("All areas")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Show my menu" }));
    expect(names(pages)).toEqual(["Money", "Investment"]);
  });

  it("offers no Browse all when every area is already in the menu", () => {
    open({ show_invest: true, show_travel: true, show_health: true });
    expect(screen.queryByRole("button", { name: "Browse all" })).toBeNull();
  });

  it("says so when nothing matches", async () => {
    const pages = open({ show_invest: true, show_travel: true, show_health: true });
    await userEvent.type(screen.getByRole("searchbox", { name: "Search Library" }), "zzzz");
    expect(within(pages).queryAllByRole("link")).toHaveLength(0);
    expect(within(pages).getByRole("status")).toHaveTextContent("No pages found. Try “budget”, “trips” or “workout”.");
  });

  it("marks the area you are in", () => {
    const pages = open({ show_invest: true }, "/investment/plans");
    expect(within(pages).getByRole("link", { name: /Investment/ })).toHaveAttribute("aria-current", "page");
    expect(within(pages).getByRole("link", { name: /Money/ })).not.toHaveAttribute("aria-current");
  });
});
