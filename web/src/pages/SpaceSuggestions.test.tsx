import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { mockApi, renderWithProviders } from "../testing";
import { type SpaceSuggestions, SpaceSuggestionsSection } from "./SpaceSuggestions";

/** The server for the row: a switch and a count of what was said no to, that a reset takes back to nothing. */
function server(start: SpaceSuggestions) {
  let now = start;
  return {
    "GET /spaces/suggestions": () => now,
    "PATCH /spaces/suggestions": (body: unknown) => (now = { ...now, enabled: (body as { enabled: boolean }).enabled }),
    "DELETE /spaces/suggestions": () => (now = { ...now, blocked: 0 }),
  };
}

describe("SpaceSuggestionsSection", () => {
  it("shows the switch and what has been said no to", async () => {
    mockApi(server({ enabled: true, blocked: 2, shown: true }));
    renderWithProviders(<SpaceSuggestionsSection />);
    expect(await screen.findByRole("switch", { name: "Suggest spaces in chat" })).toBeChecked();
    expect(screen.getByText("You've said no to 2 things.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reset what I said no to" })).toBeEnabled();
  });

  it("turning it off PATCHes the switch and says so", async () => {
    const calls = mockApi(server({ enabled: true, blocked: 0, shown: true }));
    renderWithProviders(<SpaceSuggestionsSection />);
    await userEvent.click(await screen.findByRole("switch", { name: "Suggest spaces in chat" }));
    await waitFor(() => expect(screen.getByRole("switch")).not.toBeChecked());
    expect(calls.filter((c) => c.method === "PATCH").map((c) => c.body)).toEqual([{ enabled: false }]);
    expect(screen.getByRole("status")).toHaveTextContent("Suggestions are off.");
  });

  it("has nothing to reset until something was said no to, then forgets it", async () => {
    const calls = mockApi(server({ enabled: true, blocked: 1, shown: true }));
    renderWithProviders(<SpaceSuggestionsSection />);
    expect(await screen.findByText("You've said no to 1 thing.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Reset what I said no to" }));
    expect(await screen.findByText("You haven't said no to anything.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reset what I said no to" })).toBeDisabled();
    expect(calls.some((c) => c.method === "DELETE")).toBe(true);
    expect(screen.getByRole("switch")).toBeChecked(); // the switch stays as it was
  });

  it("says why when it could not save, and keeps the switch where it was", async () => {
    mockApi({
      ...server({ enabled: true, blocked: 0, shown: true }),
      "PATCH /spaces/suggestions": () => new Response(JSON.stringify({ detail: "Not now" }), { status: 500 }),
    });
    renderWithProviders(<SpaceSuggestionsSection />);
    await userEvent.click(await screen.findByRole("switch"));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.getByRole("switch")).toBeChecked();
  });
});
