import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it } from "vitest";

import type { Me } from "../api";
import type { SpaceDetail, SpaceFinish } from "../api/spaces";
import { mockApi } from "../testing";
import { SpacePage } from "./Space";

/** The space page when a space has a pace, is done or its date has passed (invented data): the sentence near the title,
 * the finish in the hero with its buttons, what each button does, and nothing of it for an archived space. */

const me = { user: { home_currency: "SGD" } } as unknown as Me;

const BOOKS = {
  id: "m1",
  kind: "measure" as const,
  data: { kind: "measure" as const, label: "Books read", unit: "count" as const, better: "higher" as const, target: "12.0000", distance_m: null, currency: null, adds_up: true, unit_label: null },
};

function detail(over: Partial<SpaceDetail> = {}): SpaceDetail {
  return {
    id: "s1",
    title: "Spring reading",
    look: "track",
    goal_date: "2027-01-20",
    goal_text: "in 23 days",
    status: "active",
    updated_at: "2026-12-28T00:00:00Z",
    version: 4,
    today: "2026-12-28",
    budget: null,
    tracks_body: false,
    blocks: [],
    plans: {},
    pace: null,
    finish: null,
    items: [BOOKS],
    ...over,
  };
}

const REACHED: SpaceFinish = { state: "reached", title: "Target reached, 23 days early", recap: null, ask: false, measure_id: "m1" };
const PASSED: SpaceFinish = { state: "passed", title: "The date has passed", recap: "Best 8 of 12.", ask: true, measure_id: null };

function open(space: SpaceDetail, extra: Record<string, (body: unknown) => unknown> = {}) {
  const calls = mockApi({ "GET /spaces/s1": () => space, ...extra });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/spaces/s1"]}>
        <Routes>
          <Route path="/spaces/:id" element={<SpacePage me={me} />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return calls;
}

describe("a space with a pace", () => {
  it("says it in the hero, next to the title and the goal", async () => {
    open(detail({ pace: "At this pace you reach 12 around 9 Jan, 11 days before your date." }));
    const pace = await screen.findByText("At this pace you reach 12 around 9 Jan, 11 days before your date.");
    expect(pace.closest("header")).toContainElement(screen.getByRole("heading", { level: 1, name: "Spring reading" }));
    expect(screen.getByText(/days left/).closest("p")).toHaveTextContent("23 days left"); // the countdown stays
  });

  it("says nothing when the server has nothing to say", async () => {
    open(detail());
    await screen.findByRole("heading", { level: 1, name: "Spring reading" });
    expect(document.querySelector(".space-pace")).toBeNull();
    expect(screen.queryByRole("button", { name: "Archive" })).toBeNull();
  });
});

describe("a space that is done", () => {
  it("shows the finish, keeps the countdown to the day, and offers a new target and Archive", async () => {
    open(detail({ finish: REACHED }));
    const finish = await screen.findByRole("region", { name: "Target reached, 23 days early" });
    expect(within(finish).getByRole("button", { name: "Set a new target" })).toBeEnabled();
    expect(within(finish).getByRole("button", { name: "Archive" })).toBeEnabled();
    expect(within(finish).queryByRole("button", { name: "How did it go?" })).toBeNull();
    expect(screen.getByText(/days left/)).toBeInTheDocument(); // the day itself is still ahead
    expect(document.querySelector('[data-finish="reached"]')).not.toBeNull();
    expect(finish.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
    expect(finish.querySelector('[data-art="chequer"]')).not.toBeNull(); // the track look
  });

  it("hangs bunting in the party look", async () => {
    open(detail({ look: "party", finish: REACHED }));
    const finish = await screen.findByRole("region", { name: "Target reached, 23 days early" });
    expect(finish.querySelector('[data-art="bunting"]')).not.toBeNull();
  });

  it("opens the measure's own form for a new target", async () => {
    open(detail({ finish: REACHED }));
    await userEvent.click(await screen.findByRole("button", { name: "Set a new target" }));
    const sheet = await screen.findByRole("dialog");
    expect(within(sheet).getByDisplayValue("Books read")).toBeInTheDocument();
    expect(within(sheet).getByLabelText(/Target/)).toHaveValue("12");
  });

  it("archives only when asked, with Undo", async () => {
    const archived = detail({ status: "archived", finish: null });
    const calls = open(detail({ finish: REACHED }), {
      "POST /spaces/s1/archive": () => ({ space: archived, undo: { token: "tok", label: "Archived Spring reading." }, changed: [] }),
    });
    await screen.findByRole("region", { name: "Target reached, 23 days early" });
    expect(calls.filter((c) => c.method === "POST")).toEqual([]);
    await userEvent.click(screen.getByRole("button", { name: "Archive" }));
    expect(await screen.findByText("Archived Spring reading.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Undo" })).toBeInTheDocument();
    expect(calls.filter((c) => c.method === "POST").map((c) => c.path)).toEqual(["/spaces/s1/archive"]);
    expect(screen.queryByRole("region", { name: "Target reached, 23 days early" })).toBeNull();
    expect(screen.getByRole("button", { name: "Restore" })).toBeInTheDocument();
  });
});

describe("a space whose date passed", () => {
  it("says it plainly, with the recap and the question", async () => {
    open(detail({ goal_date: "2026-12-20", goal_text: "8 days ago", finish: PASSED }));
    const finish = await screen.findByRole("region", { name: "The date has passed" });
    expect(within(finish).getByText("Best 8 of 12.")).toBeInTheDocument();
    expect(within(finish).getByRole("button", { name: "How did it go?" })).toBeEnabled();
    expect(within(finish).getByRole("button", { name: "Archive" })).toBeEnabled();
    expect(within(finish).queryByRole("button", { name: "Set a new target" })).toBeNull();
    expect(finish.querySelector("svg")).toBeNull(); // no decoration
    expect(screen.getByText("Passed")).toBeInTheDocument(); // the countdown still says so
  });

  it("opens the add-note form from the question", async () => {
    open(detail({ finish: PASSED }));
    await userEvent.click(await screen.findByRole("button", { name: "How did it go?" }));
    const sheet = await screen.findByRole("dialog");
    expect(within(sheet).getByLabelText("Note")).toBeInTheDocument();
  });

  it("no longer asks once a note was written, and keeps the recap and Archive", async () => {
    open(detail({ finish: { ...PASSED, ask: false } }));
    const finish = await screen.findByRole("region", { name: "The date has passed" });
    expect(within(finish).queryByRole("button", { name: "How did it go?" })).toBeNull();
    expect(within(finish).getByText("Best 8 of 12.")).toBeInTheDocument();
    expect(within(finish).getByRole("button", { name: "Archive" })).toBeInTheDocument();
  });

  it("shows no recap line when the server sent none", async () => {
    open(detail({ finish: { ...PASSED, recap: null } }));
    const finish = await screen.findByRole("region", { name: "The date has passed" });
    expect(finish.querySelector(".space-finish-recap")).toBeNull();
  });
});

describe("an archived space", () => {
  it("shows neither the question nor the buttons, even if a finish were sent", async () => {
    open(detail({ status: "archived", pace: null, finish: PASSED }));
    await screen.findByText("Archived");
    await waitFor(() => expect(screen.queryByRole("region", { name: "The date has passed" })).toBeNull());
    expect(screen.queryByRole("button", { name: "How did it go?" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Archive" })).toBeNull();
    expect(screen.getByRole("button", { name: "Restore" })).toBeInTheDocument();
  });
});
