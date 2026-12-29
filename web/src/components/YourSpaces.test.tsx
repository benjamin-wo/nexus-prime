import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { mockApi, renderWithProviders } from "../testing";
import { Library } from "./Library";

afterEach(() => vi.restoreAllMocks());

const spaces = [
  { id: "s1", title: "Spring 10K", look: "track", goal_date: null, goal_text: "Run 10 km under 55 minutes", status: "active", updated_at: "2026-12-28T00:00:00Z" },
  { id: "s2", title: "Old party", look: "party", goal_date: null, goal_text: null, status: "archived", updated_at: "2026-11-01T00:00:00Z" },
];

describe("Library's Your spaces", () => {
  it("shows nothing and asks for nothing when Spaces is off", async () => {
    const calls = mockApi({ "GET /spaces": () => ({ spaces }) });
    renderWithProviders(<Library close={() => {}} />);
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.queryByText("Your spaces")).toBeNull();
    expect(calls).toEqual([]);
  });

  it("lists each space with its goal and links to its page", async () => {
    mockApi({ "GET /spaces": () => ({ spaces }) });
    renderWithProviders(<Library spaces close={() => {}} />);
    const link = await screen.findByRole("link", { name: /Spring 10K/ });
    expect(link).toHaveAttribute("href", "/spaces/s1");
    expect(link).toHaveTextContent("Run 10 km under 55 minutes");
    expect(screen.getByRole("link", { name: /Old party/ })).toHaveTextContent("Archived");
  });

  it("narrows with the search box", async () => {
    mockApi({ "GET /spaces": () => ({ spaces }) });
    renderWithProviders(<Library spaces close={() => {}} />);
    await screen.findByRole("link", { name: /Spring 10K/ });
    await userEvent.type(screen.getByRole("searchbox", { name: "Search Library" }), "party");
    await waitFor(() => expect(screen.queryByRole("link", { name: /Spring 10K/ })).toBeNull());
    expect(screen.getByRole("link", { name: /Old party/ })).toBeInTheDocument();
  });

  it("says how to get a space when there are none", async () => {
    mockApi({ "GET /spaces": () => ({ spaces: [] }) });
    renderWithProviders(<Library spaces close={() => {}} />);
    expect(await screen.findByText("No spaces yet. Ask Prime to make one.")).toBeInTheDocument();
  });
});
