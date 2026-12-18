import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Memory } from "../api";
import { mockApi, renderWithProviders } from "../testing";
import { MemorySection } from "./Memory";

const annSister: Memory = {
  id: "m1",
  kind: "fact",
  text: "Ann is my sister",
  happened_on: null,
  updated_at: "2026-10-01T00:00:00Z",
  subjects: [{ name: "Ann", kind: "person" }],
};
const annKyoto: Memory = {
  id: "m2",
  kind: "episode",
  text: "Met Ann in Kyoto for ramen",
  happened_on: "2026-11-05",
  updated_at: "2026-11-06T00:00:00Z",
  subjects: [
    { name: "Ann", kind: "person" },
    { name: "Kyoto", kind: "trip" },
  ],
};
const windowSeat: Memory = {
  id: "m3",
  kind: "preference",
  text: "Likes window seats",
  happened_on: null,
  updated_at: "2026-10-02T00:00:00Z",
  subjects: [{ name: "Travel", kind: "habit" }],
};
const aboutMeUnsorted: Memory = {
  id: "m4",
  kind: "fact",
  text: "Goes by Benji",
  happened_on: null,
  updated_at: "2026-10-03T00:00:00Z",
  subjects: null,
};
const aboutMeGeneral: Memory = {
  id: "m5",
  kind: "preference",
  text: "Prefers oat milk",
  happened_on: null,
  updated_at: "2026-10-04T00:00:00Z",
  subjects: [],
};
const octEpisode1: Memory = {
  id: "m6",
  kind: "episode",
  text: "The Grab ride was for work",
  happened_on: "2026-10-12",
  updated_at: "2026-10-12T10:00:00Z",
  subjects: [],
};
const octEpisode2: Memory = {
  id: "m7",
  kind: "episode",
  text: "Dentist check-up",
  happened_on: "2026-10-03",
  updated_at: "2026-10-03T10:00:00Z",
  subjects: null,
};

afterEach(() => vi.restoreAllMocks());

describe("what Nexus remembers", () => {
  it("groups memories into People, Places and trips, Habits, About you, and What happened with no per-line Forget buttons", async () => {
    mockApi({
      "GET /memories": () => [annSister, annKyoto, windowSeat, aboutMeUnsorted, aboutMeGeneral, octEpisode1, octEpisode2],
    });
    renderWithProviders(<MemorySection onPrefillChat={() => {}} />, "/settings/memory");

    expect(await screen.findByRole("heading", { name: "People" })).toBeInTheDocument();
    expect(
      screen.getByText("Only from what you tell it. To change or forget one thing, tell Nexus in chat."),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Ann.*2 notes/ })).toHaveAttribute(
      "href",
      "/settings/memory?note=person:Ann",
    );
    expect(screen.getByRole("heading", { name: "Places and trips" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Kyoto.*1 note/ })).toHaveAttribute(
      "href",
      "/settings/memory?note=trip:Kyoto",
    );
    expect(screen.getByRole("heading", { name: "Habits" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Travel.*1 note/ })).toHaveAttribute(
      "href",
      "/settings/memory?note=habit:Travel",
    );

    const aboutYou = screen.getByRole("region", { name: "About you" });
    expect(within(aboutYou).getByText("Goes by Benji")).toBeInTheDocument();
    expect(within(aboutYou).getByText("Prefers oat milk")).toBeInTheDocument();

    // What happened: latest month open, earlier months folded with their count.
    const happened = screen.getByRole("region", { name: "What happened" });
    const novBtn = within(happened).getByRole("button", { name: "November 2026 · 1" });
    expect(novBtn).toHaveAttribute("aria-expanded", "true");
    expect(within(happened).getByText("Met Ann in Kyoto for ramen")).toBeInTheDocument();

    const octBtn = within(happened).getByRole("button", { name: "October 2026 · 2" });
    expect(octBtn).toHaveAttribute("aria-expanded", "false");
    expect(within(happened).queryByText("The Grab ride was for work")).toBeNull();

    const user = userEvent.setup();
    await user.click(octBtn);
    expect(octBtn).toHaveAttribute("aria-expanded", "true");
    expect(within(happened).getByText("The Grab ride was for work")).toBeInTheDocument();
    expect(within(happened).getByText("Dentist check-up")).toBeInTheDocument();

    // No per-line Forget or Edit buttons anywhere.
    expect(screen.queryByRole("button", { name: /^Forget:/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Edit/i })).toBeNull();
  });

  it("hides empty groups and truncates long groups at 8 with a Show all button", async () => {
    const manyPeople: Memory[] = Array.from({ length: 10 }, (_, i) => ({
      id: `p${i}`,
      kind: "fact",
      text: `Person ${i} is a colleague`,
      happened_on: null,
      updated_at: `2026-10-${String(10 + i).padStart(2, "0")}T00:00:00Z`,
      subjects: [{ name: `Friend ${i}`, kind: "person" }],
    }));
    mockApi({ "GET /memories": () => manyPeople });
    renderWithProviders(<MemorySection />, "/settings/memory");

    const people = await screen.findByRole("region", { name: "People" });
    expect(within(people).getAllByRole("link")).toHaveLength(8);
    expect(screen.queryByRole("heading", { name: "Habits" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "About you" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "What happened" })).toBeNull();

    const user = userEvent.setup();
    const showAll = within(people).getByRole("button", { name: "Show all 10" });
    await user.click(showAll);
    expect(within(people).getAllByRole("link")).toHaveLength(10);
    expect(within(people).getByRole("button", { name: "Show fewer" })).toBeInTheDocument();
  });

  it("searches matching lines directly and shows Nothing matches when none do", async () => {
    mockApi({ "GET /memories": () => [annSister, windowSeat, octEpisode1] });
    renderWithProviders(<MemorySection />, "/settings/memory");

    const search = await screen.findByLabelText("Search what Nexus remembers");
    const user = userEvent.setup();
    await user.type(search, "window");
    expect(screen.getByText("Likes window seats")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "People" })).toBeNull();
    expect(screen.queryByText("Ann is my sister")).toBeNull();

    await user.clear(search);
    await user.type(search, "unmatchedterm");
    expect(screen.getByText("Nothing matches")).toBeInTheDocument();
  });

  it("opens a note in the address, shows lines newest last and linked notes, manages focus, and falls back for unknown notes", async () => {
    const annEarly: Memory = {
      id: "a1",
      kind: "fact",
      text: "Ann is my sister",
      happened_on: null,
      updated_at: "2026-09-01T00:00:00Z",
      subjects: [{ name: "Ann", kind: "person" }],
    };
    const annLater: Memory = {
      id: "a2",
      kind: "episode",
      text: "Dinner with Ann in Kyoto",
      happened_on: "2026-11-05",
      updated_at: "2026-11-06T00:00:00Z",
      subjects: [
        { name: "Ann", kind: "person" },
        { name: "Kyoto", kind: "trip" },
      ],
    };
    mockApi({ "GET /memories": () => [annLater, annEarly] });
    renderWithProviders(<MemorySection onPrefillChat={() => {}} />, "/settings/memory");

    const user = userEvent.setup();
    const annRow = await screen.findByRole("link", { name: /Ann.*2 notes/ });
    await user.click(annRow);

    const heading = await screen.findByRole("heading", { name: "Ann" });
    expect(heading).toHaveFocus();

    // Newest last, date in front of dated lines, no Forget button on note or lines.
    const lines = screen.getAllByRole("listitem").map((li) => li.textContent);
    expect(lines).toEqual(["Ann is my sister", "5 Nov 2026 · Dinner with Ann in Kyoto"]);
    expect(screen.queryByRole("button", { name: /Forget/i })).toBeNull();

    // Linked note opens its own note.
    expect(screen.getByText("Linked:")).toBeInTheDocument();
    const kyotoLink = screen.getByRole("link", { name: "Kyoto" });
    expect(kyotoLink).toHaveAttribute("href", "/settings/memory?note=trip:Kyoto");
    await user.click(kyotoLink);
    const kyotoHeading = await screen.findByRole("heading", { name: "Kyoto" });
    expect(kyotoHeading).toHaveFocus();

    // Back link returns to list and moves focus back to the note's row.
    await user.click(screen.getByRole("link", { name: "All notes" }));
    const kyotoRow = await screen.findByRole("link", { name: /Kyoto.*1 note/ });
    expect(kyotoRow).toHaveFocus();
  });

  it("shows the list when a note address does not exist", async () => {
    mockApi({ "GET /memories": () => [annSister] });
    renderWithProviders(<MemorySection />, "/settings/memory?note=person:Nobody");

    expect(await screen.findByRole("heading", { name: "People" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Nobody" })).toBeNull();
  });

  it("prefills chat on Change something (note and About you), and hides it when read-only", async () => {
    const prefill = vi.fn();
    mockApi({ "GET /memories": () => [annSister, aboutMeGeneral] });
    const { unmount } = renderWithProviders(
      <MemorySection onPrefillChat={prefill} />,
      "/settings/memory",
    );

    const user = userEvent.setup();
    const aboutYou = await screen.findByRole("region", { name: "About you" });
    await user.click(within(aboutYou).getByRole("button", { name: "Change something" }));
    expect(prefill).toHaveBeenCalledWith("About me: ");

    await user.click(screen.getByRole("link", { name: /Ann.*1 note/ }));
    await screen.findByRole("heading", { name: "Ann" });
    await user.click(screen.getByRole("button", { name: "Change something" }));
    expect(prefill).toHaveBeenCalledWith("About Ann: ");
    unmount();

    // Read-only (no onPrefillChat): no Change something button.
    renderWithProviders(<MemorySection />, "/settings/memory");
    await screen.findByRole("region", { name: "About you" });
    expect(screen.queryByRole("button", { name: "Change something" })).toBeNull();
  });

  it("confirms Forget everything and reports errors", async () => {
    let list: Memory[] = [annSister];
    const calls = mockApi({
      "GET /memories": () => list,
      "DELETE /memories": () => {
        list = [];
        return undefined;
      },
    });
    renderWithProviders(<MemorySection />, "/settings/memory");

    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Forget everything" }));
    await user.click(screen.getByRole("button", { name: "Keep" }));
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);

    await user.click(screen.getByRole("button", { name: "Forget everything" }));
    await user.click(screen.getByRole("button", { name: "Forget all" }));
    await waitFor(() => expect(screen.getByText(/Nothing yet/)).toBeInTheDocument());
    expect(calls.filter((c) => c.method === "DELETE")).toHaveLength(1);
  });

  it("says so when forgetting everything fails", async () => {
    mockApi({
      "GET /memories": () => [annSister],
      "DELETE /memories": () => new Response(JSON.stringify({ detail: "Nexus is busy" }), { status: 500 }),
    });
    renderWithProviders(<MemorySection />, "/settings/memory");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Forget everything" }));
    await user.click(screen.getByRole("button", { name: "Forget all" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Ann.*1 note/ })).toBeInTheDocument();
  });

  it("shows LoadError with Retry when loading fails, and examples when empty", async () => {
    let fail = true;
    mockApi({
      "GET /memories": () =>
        fail ? new Response(JSON.stringify({ detail: "down" }), { status: 500 }) : [],
    });
    renderWithProviders(<MemorySection />, "/settings/memory");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Couldn't load what Nexus remembers.");
    fail = false;
    await userEvent.setup().click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText(/we split dinners 50\/50/)).toBeInTheDocument();
  });

  it("gives storable examples when nothing is remembered yet", async () => {
    mockApi({ "GET /memories": () => [] });
    renderWithProviders(<MemorySection />);
    const empty = await screen.findByText(/we split dinners 50\/50/);
    expect(empty).toBeInTheDocument();
    expect(screen.queryByText(/keep replies short/i)).toBeNull();
  });
});
