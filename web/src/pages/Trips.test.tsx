import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Booking, Trip, TripActivity, TripDetail, TripMember } from "../api";
import { mockApi, renderWithProviders } from "../testing";
import { EntryEditor } from "./TripEntry";
import { nextUp, stillToSort } from "./TripStage";
import { TripPage, TripsPage } from "./Trips";

const me = (role: "owner" | "member" | "guest") => ({ user: { telegram_user_id: 1, role, home_currency: "SGD", timezone: "Asia/Singapore" }, csrf_token: "c" });

// Made-up trips with only the fields the cards and the page read.
const trip = (over: Partial<Trip> = {}): Trip =>
  ({
    id: "t1", destination: "Tokyo", start: "2027-04-02", end: "2027-04-05", days: 4, currency: "JPY", budget: null, companions: [], set_aside: null,
    planned: {}, status: "upcoming", days_until: 120, day_number: null, notes: null, day_labels: {}, stops: [], split_evenly: true,
    role: "owner", owner_name: "Ben", packing: [], ...over,
  }) as Trip;
const mine = trip({ id: "t1", destination: "Tokyo", budget: { amount: "3000.0000", currency: "SGD" } });
const shared = trip({ id: "t2", destination: "Lisbon", role: "member", owner_name: "Alex T.", start: "2027-05-02", end: "2027-05-05" });

describe("the trips list", () => {
  it("puts trips shared with you in their own section, saying whose they are", async () => {
    mockApi({
      "GET /me": () => me("owner"),
      "GET /travel/trips": () => [mine, shared],
      "GET /travel/bookings": () => [],
      "GET /runs": () => [],
    });
    renderWithProviders(<TripsPage />);
    const own = await screen.findByRole("region", { name: "Coming up" });
    expect(within(own).getByRole("link", { name: "Tokyo" })).toBeInTheDocument();
    expect(within(own).queryByText("Lisbon")).toBeNull();
    const section = screen.getByRole("region", { name: "Shared with you" });
    expect(within(section).getByRole("link", { name: "Lisbon" })).toBeInTheDocument();
    expect(within(section).getByText("Shared by Alex T.")).toBeInTheDocument();
    expect(within(section).queryByText("Tokyo")).toBeNull();
    expect(screen.getByRole("button", { name: "New trip" })).toBeInTheDocument();
  });

  it("draws a trip with no photo as its route once two stops have a place, else as the strip", async () => {
    const at = (name: string, lat: number | null, lon: number | null) => ({ name, start: "2027-04-02", end: "2027-04-03", lat, lon });
    const placed = trip({ id: "p1", destination: "Japan", stops: [at("Tokyo", 35.68, 139.69), at("Kyoto", 35.01, 135.77)] });
    const waiting = trip({ id: "p2", destination: "Korea", stops: [at("Seoul", null, null), at("Busan", null, null)] });
    const one = trip({ id: "p3", destination: "Peru", stops: [at("Lima", -12.05, -77.04), at("Cusco", null, null)] });
    const photo = trip({ id: "p4", destination: "Italy", photo: { url: "/p.jpg", credit: "c", page: null, spot: null, licence_url: null }, stops: [at("Rome", 41.9, 12.5), at("Milan", 45.46, 9.19)] });
    mockApi({ "GET /me": () => me("owner"), "GET /travel/trips": () => [placed, waiting, one, photo], "GET /travel/bookings": () => [], "GET /runs": () => [] });
    const { container } = renderWithProviders(<TripsPage />);
    await screen.findByRole("link", { name: "Japan" });
    const card = (name: string) => screen.getByRole("link", { name }).closest(".trip-card") as HTMLElement;
    expect(card("Japan").querySelector("svg.route-drawing")).not.toBeNull();
    expect(card("Japan").querySelector(".trip-card-route")).toBeNull();
    expect(card("Korea").querySelector("svg.route-drawing")).toBeNull();
    expect(card("Korea").querySelector(".trip-card-route")).not.toBeNull(); // the strip, until its places are found
    expect(card("Peru").querySelector(".trip-card-route")).not.toBeNull(); // only one stop has a place
    expect(card("Italy").querySelector("svg.route-drawing")).toBeNull(); // a photo wins
    expect(card("Italy").querySelector(".trip-card-photo")).not.toBeNull();
    expect(container.querySelectorAll("svg.route-drawing")).toHaveLength(1);
  });

  it("has no Shared with you section when nothing is shared", async () => {
    mockApi({ "GET /me": () => me("owner"), "GET /travel/trips": () => [mine], "GET /travel/bookings": () => [], "GET /runs": () => [] });
    renderWithProviders(<TripsPage />);
    await screen.findByRole("link", { name: "Tokyo" });
    expect(screen.queryByRole("region", { name: "Shared with you" })).toBeNull();
  });

  it("heads the list 'Your trips' with a count of what is on and coming up, leaving out zero parts", async () => {
    const now = trip({ id: "n1", destination: "Osaka", status: "ongoing", day_number: 2, days_until: 0 });
    const soon = trip({ id: "s1", destination: "Seoul", days_until: 10 });
    mockApi({ "GET /me": () => me("owner"), "GET /travel/trips": () => [now, mine, soon], "GET /travel/bookings": () => [], "GET /runs": () => [] });
    renderWithProviders(<TripsPage />);
    expect(await screen.findByRole("heading", { level: 1, name: "Your trips" })).toBeInTheDocument();
    expect(await screen.findByText("1 on now · 2 coming up")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "New trip" })).toBeInTheDocument();
  });

  it("omits a zero part of the count, and the whole line when there are no trips on or ahead", async () => {
    mockApi({ "GET /me": () => me("owner"), "GET /travel/trips": () => [mine], "GET /travel/bookings": () => [], "GET /runs": () => [] });
    const first = renderWithProviders(<TripsPage />);
    expect(await screen.findByText("1 coming up")).toBeInTheDocument();
    first.unmount();

    mockApi({ "GET /me": () => me("owner"), "GET /travel/trips": () => [], "GET /travel/bookings": () => [], "GET /runs": () => [] });
    const { container } = renderWithProviders(<TripsPage />);
    await screen.findByRole("heading", { name: "Where to next?" });
    expect(container.querySelector(".trips-summary")).toBeNull();
  });

  it("with no trips leads with Where to next and New trip, and has no second empty-state card", async () => {
    mockApi({ "GET /me": () => me("owner"), "GET /travel/trips": () => [], "GET /travel/bookings": () => [], "GET /runs": () => [] });
    renderWithProviders(<TripsPage onAsk={() => {}} />);
    await screen.findByRole("heading", { name: "Where to next?" });
    expect(screen.getByRole("button", { name: "New trip" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Japan in spring" })).toBeInTheDocument();
    expect(screen.getByText(/Nexus looks up when to go/)).toBeInTheDocument();
    expect(screen.queryByText(/No trips yet/)).toBeNull();
    expect(screen.getByRole("heading", { level: 1 }).closest(".page-head")?.nextElementSibling?.getAttribute("aria-labelledby")).toBe("where-next");
  });

  it("says the list could not be loaded, with a Retry, instead of reading as if there were no trips", async () => {
    let up = false;
    mockApi({
      "GET /me": () => me("owner"),
      "GET /travel/trips": () => (up ? [mine] : new Response(JSON.stringify({ detail: "boom" }), { status: 500 })),
      "GET /travel/bookings": () => [],
      "GET /runs": () => [],
    });
    renderWithProviders(<TripsPage onAsk={() => {}} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't load your trips.");
    expect(screen.queryByRole("heading", { name: "Where to next?" })).toBeNull();
    up = true;
    await userEvent.setup().click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("link", { name: "Tokyo" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("keeps past trips behind a button, shut at first, and opens them as rows linking to each trip", async () => {
    const old = trip({ id: "p1", destination: "Paris", status: "finished", start: "2026-01-02", end: "2026-01-05", days_until: -200 });
    const older = trip({ id: "p2", destination: "Rome", status: "finished", start: "2025-01-02", end: "2025-01-05", days_until: -500 });
    mockApi({ "GET /me": () => me("owner"), "GET /travel/trips": () => [mine, old, older], "GET /travel/bookings": () => [], "GET /runs": () => [] });
    renderWithProviders(<TripsPage />);
    const toggle = await screen.findByRole("button", { name: "Past trips · 2" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("link", { name: "Paris" })).toBeNull();
    await userEvent.setup().click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(toggle.getAttribute("aria-controls")).toBe(screen.getByRole("link", { name: "Paris" }).closest("ul")?.id);
    expect(screen.getByRole("link", { name: "Rome" })).toHaveAttribute("href", "/travel/trips/p2");
    await userEvent.setup().click(toggle);
    expect(screen.queryByRole("link", { name: "Paris" })).toBeNull();
  });

  it("has no Past trips button when there are none", async () => {
    mockApi({ "GET /me": () => me("owner"), "GET /travel/trips": () => [mine], "GET /travel/bookings": () => [], "GET /runs": () => [] });
    renderWithProviders(<TripsPage />);
    await screen.findByRole("link", { name: "Tokyo" });
    expect(screen.queryByRole("button", { name: /Past trips/ })).toBeNull();
  });

  it("stacks the sections: on now, coming up, shared, where to next, bookings to sort, research, then past", async () => {
    const now = trip({ id: "n1", destination: "Osaka", status: "ongoing", day_number: 2, days_until: 0 });
    const old = trip({ id: "p1", destination: "Paris", status: "finished", start: "2026-01-02", end: "2026-01-05", days_until: -200 });
    const loose = { id: "b1", kind: "hotel", title: "Hotel Sakura", provider: null, segments: [], starts: "2027-04-02", cost: null, logged: false } as unknown as Booking;
    const run = { id: "rs1", kind: "travel.research", title: "Research: Tokyo", status: "done", progress: "done", created_at: "2026-09-28T03:00:00Z", finished_at: "2026-09-28T03:03:00Z" };
    mockApi({
      "GET /me": () => me("owner"),
      "GET /travel/trips": () => [old, shared, mine, now],
      "GET /travel/bookings": () => [loose],
      "GET /runs": () => [run],
    });
    renderWithProviders(<TripsPage onAsk={() => {}} />);
    await screen.findByRole("region", { name: "Research" });
    await screen.findByRole("region", { name: "Bookings not on a trip" });
    expect(screen.getAllByRole("region").map((r) => r.getAttribute("aria-label") ?? document.getElementById(r.getAttribute("aria-labelledby") ?? "")?.textContent)).toEqual([
      "On now",
      "Coming up",
      "Shared with you",
      "Where to next?",
      "Bookings not on a trip",
      "Research",
      "Past trips",
    ]);
  });

  it("makes each trip card one link named by the destination, with the when pill, dates, days and nights, and no budget", async () => {
    mockApi({ "GET /me": () => me("owner"), "GET /travel/trips": () => [{ ...mine, companions: ["Ann Lee"] }], "GET /travel/bookings": () => [], "GET /runs": () => [] });
    renderWithProviders(<TripsPage />);
    const card = (await screen.findByRole("link", { name: "Tokyo" })).closest("li") as HTMLElement;
    expect(within(card).getAllByRole("link")).toHaveLength(1);
    expect(within(card).getByText("In 120 days")).toBeInTheDocument();
    expect(card).toHaveTextContent("Apr 2 to Apr 5 · 4 days · 3 nights");
    expect(within(card).getByLabelText("With Ann Lee")).toBeInTheDocument();
    expect(card).not.toHaveTextContent(/Budget/);
  });

  it("gives a guest only the trips they are on, and never asks for what a guest can't have", async () => {
    const calls = mockApi({
      "GET /me": () => me("guest"),
      "GET /travel/trips": () => [shared],
      "GET /travel/bookings": () => [],
      "GET /runs": () => [],
      "GET /travel/next": () => null,
    });
    renderWithProviders(<TripsPage onAsk={() => {}} />);
    const section = await screen.findByRole("region", { name: "Shared with you" });
    expect(within(section).getByRole("link", { name: "Lisbon" })).toBeInTheDocument();
    expect(screen.getByText("The trips you were invited to.")).toBeInTheDocument();
    for (const name of ["New trip", "Add a trip", "Research it"]) expect(screen.queryByRole("button", { name })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Where to next?" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Bookings not on a trip" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Research" })).toBeNull();
    // Give the page time to ask for anything else it would.
    await new Promise((resolve) => setTimeout(resolve, 30));
    const asked = calls.map((c) => c.path);
    expect(asked).toContain("/travel/trips");
    expect(asked.filter((p) => ["/travel/bookings", "/runs", "/travel/next"].includes(p) || p.startsWith("/travel/research"))).toEqual([]);
  });
});

// A trip as a member gets it: the plan, no budget, spending or costs.
const planOnly = (t: Trip, over: Partial<TripDetail> = {}): TripDetail =>
  ({
    trip: t, bookings: [], days: [], places_order: [], places: false, ideas: false, suggested_stops: [], routes: false, map_key: null,
    booked: null, booked_unlogged: null, to_spend: null,
    ready: { nights_without_stay: [], has_transport: true, has_budget: false, done: 2, total: 3 },
    spending: null, saving: null, owed: [], to_split: [], just_mine: [], paid_by_others: [], balances: [], items: [], ...over,
  }) as unknown as TripDetail;

const owner: TripMember = { id: "u1", name: "Alex T.", role: "owner", added_at: null, you: false };
const sam: TripMember = { id: "u3", name: "Sam R.", role: "member", added_at: "2026-09-21T03:00:00Z", you: true };

function renderTrip(path: string, onAsk?: (text: string) => void) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/travel/trips/:id" element={<TripPage onAsk={onAsk} />} />
          <Route path="/travel" element={<p>Trips list</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("a trip you were added to", () => {
  const handlers = (over: Record<string, () => unknown> = {}) => ({
    "GET /me": () => me("member"),
    "GET /travel/trips/t2": () => planOnly(shared),
    "GET /travel/trips/t2/members": () => [owner, sam],
    "GET /travel/trips/t2/activity": () => [] as TripActivity[],
    ...over,
  });

  it("has no Money tab, opens Plan for a Money address, and says whose trip it is", async () => {
    mockApi(handlers());
    renderTrip("/travel/trips/t2?tab=money");
    const tabs = await screen.findByRole("navigation", { name: "Trip sections" });
    expect(within(tabs).getAllByRole("button").map((b) => b.textContent)).toEqual(["Plan", "Ideas", "Prep"]);
    await waitFor(() => expect(within(tabs).getByRole("button", { name: "Plan" })).toHaveAttribute("aria-current", "page"));
    expect(screen.getByText("Shared by Alex T.")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: /Spending|Budget/ })).toBeNull();
  });

  it("has no owner actions in the header: Share becomes People, and there is no menu", async () => {
    mockApi(handlers());
    renderTrip("/travel/trips/t2");
    await screen.findByRole("navigation", { name: "Trip sections" });
    expect(screen.getByRole("button", { name: "People on this trip" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Share the plan" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Trip options" })).toBeNull();
    expect(screen.queryByRole("menuitem", { name: "Delete trip" })).toBeNull();
  });

  it("lets a member ask Nexus about the plan, with no budget in the question", async () => {
    mockApi(handlers());
    const asked: string[] = [];
    renderTrip("/travel/trips/t2", (text) => asked.push(text));
    await userEvent.setup().click(await screen.findByRole("button", { name: /Ask Nexus about this trip/ }));
    expect(asked).toEqual(["How's the Lisbon trip shared with me looking? What's booked and what's missing?"]);
  });

  it("shows the people on the trip as the faces, owner first", async () => {
    mockApi(handlers());
    renderTrip("/travel/trips/t2");
    expect(await screen.findByLabelText("With Alex T., Sam R.")).toBeInTheDocument();
  });

  it("never offers to set a budget", () => {
    const detail = planOnly(shared);
    expect(stillToSort(detail)).toEqual([]);
    expect(nextUp(detail, () => 0)?.text ?? "").not.toMatch(/budget/i);
    // The owner of the same trip, with no budget, is still told.
    expect(stillToSort({ ...detail, trip: mine, ready: { ...detail.ready, has_budget: false } }).map((i) => i.text)).toEqual(["No budget yet"]);
  });

  it("has no cost or currency field on an entry", async () => {
    mockApi({});
    const user = userEvent.setup();
    const { unmount } = render(<EntryEditor trip={shared} home="SGD" preset={{ kind: "activity" }} onDone={() => {}} />);
    await user.click(screen.getByText("More details"));
    expect(screen.getByLabelText("Booking reference")).toBeInTheDocument();
    expect(screen.queryByLabelText("Cost")).toBeNull();
    expect(screen.queryByLabelText("Currency")).toBeNull();
    unmount();
    render(<EntryEditor trip={mine} home="SGD" preset={{ kind: "activity" }} onDone={() => {}} />);
    await user.click(screen.getByText("More details"));
    expect(screen.getByLabelText("Cost")).toBeInTheDocument();
  });

  it("sends no cost when a member saves an entry", async () => {
    const calls = mockApi({ "POST /travel/trips/t2/bookings": () => ({}) });
    const user = userEvent.setup();
    const flight = { id: "b1", kind: "activity", title: "Dinner", cost: null } as unknown as Booking;
    render(<EntryEditor trip={shared} home="SGD" entry={{ ...flight, name: "Dinner", scheduled: true, day: "2027-05-03", segments: [] } as unknown as Booking} onDone={() => {}} />);
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    expect(calls.find((c) => c.method === "PUT")?.body).toMatchObject({ cost: null, currency: null });
  });

  it("says the trip isn't there any more when it has gone, to its owner or a member, with a way back", async () => {
    // The mock answers 404 for anything it has no handler for, as the server does for a trip you aren't on.
    const calls = mockApi({ "GET /me": () => me("member") });
    renderTrip("/travel/trips/t2");
    expect(await screen.findByText("This trip isn't here any more.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to your trips" })).toHaveAttribute("href", "/travel");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(calls.some((c) => c.path === "/travel/trips/t2")).toBe(true);
  });
});

describe("the activity line on a trip", () => {
  const recent: TripActivity[] = [{ actor: "Alex T.", summary: "added Dinner at Sushi Ten", at: new Date(Date.now() - 5 * 60_000 - 5_000).toISOString() }];

  it("shows under Next up on the Plan tab of a shared trip", async () => {
    mockApi({
      "GET /me": () => me("member"),
      "GET /travel/trips/t2": () => planOnly(shared),
      "GET /travel/trips/t2/members": () => [owner, sam],
      "GET /travel/trips/t2/activity": () => recent,
    });
    renderTrip("/travel/trips/t2");
    expect(await screen.findByRole("button", { name: /Alex T\. added Dinner at Sushi Ten/ })).toHaveTextContent("Alex T. added Dinner at Sushi Ten · 5 min ago");
  });

  it("is not there on a trip nobody else is on, and doesn't ask for it", async () => {
    const calls = mockApi({
      "GET /me": () => me("owner"),
      "GET /travel/trips/t1": () => planOnly(mine),
      "GET /travel/trips/t1/members": () => [{ ...owner, you: true }],
      "GET /travel/trips/t1/activity": () => recent,
    });
    renderTrip("/travel/trips/t1");
    await screen.findByRole("navigation", { name: "Trip sections" });
    await new Promise((resolve) => setTimeout(resolve, 30));
    expect(screen.queryByRole("button", { name: /added Dinner/ })).toBeNull();
    expect(calls.some((c) => c.path.endsWith("/activity"))).toBe(false);
  });
});

describe("the trip page's header", () => {
  const handlers = (t: Trip, role: "owner" | "member" = "owner") => ({
    "GET /me": () => me(role),
    [`GET /travel/trips/${t.id}`]: () => planOnly(t),
    [`GET /travel/trips/${t.id}/members`]: () => [owner, sam],
    [`GET /travel/trips/${t.id}/activity`]: () => [] as TripActivity[],
  });
  afterEach(() => vi.unstubAllGlobals());

  it("shows the big cover on Plan, with the title below the photo and no slim bar", async () => {
    mockApi(handlers(mine));
    const { container } = renderTrip("/travel/trips/t1");
    await screen.findByRole("navigation", { name: "Trip sections" });
    const hero = container.querySelector(".trip-hero") as HTMLElement;
    expect(hero).not.toBeNull();
    expect(container.querySelector(".trip-slim")).toBeNull();
    // The title is under the photo, not on it.
    expect(within(hero).getByRole("heading", { level: 1, name: "Tokyo" })).toBeInTheDocument();
    expect(hero.querySelector(".trip-hero-photo")).not.toContainElement(within(hero).getByRole("heading", { level: 1 }));
    expect(within(hero).getByRole("link", { name: "Back to trips" })).toHaveAttribute("href", "/travel");
    expect(within(hero).getByRole("button", { name: "Share the plan" })).toBeInTheDocument();
    expect(within(hero).getByRole("button", { name: "Trip options" })).toBeInTheDocument();
  });

  it("swaps the cover for a slim bar on the other tabs", async () => {
    mockApi(handlers(mine));
    for (const tab of ["ideas", "money", "prep"]) {
      const { container, unmount } = renderTrip(`/travel/trips/t1?tab=${tab}`);
      await screen.findByRole("navigation", { name: "Trip sections" });
      expect(container.querySelector(".trip-hero")).toBeNull();
      const bar = container.querySelector(".trip-slim") as HTMLElement;
      expect(bar).not.toBeNull();
      expect(within(bar).getByRole("heading", { level: 1, name: "Tokyo" })).toBeInTheDocument();
      expect(within(bar).getByRole("link", { name: "Back to trips" })).toBeInTheDocument();
      expect(within(bar).getByRole("button", { name: "Share the plan" })).toBeInTheDocument();
      expect(within(bar).getByRole("button", { name: "Trip options" })).toBeInTheDocument();
      unmount();
    }
  });

  it("shows the slim bar on Plan once the cover has scrolled out of view, and only one set of buttons", async () => {
    let seen: IntersectionObserverCallback = () => {};
    class Seen {
      constructor(callback: IntersectionObserverCallback) {
        seen = callback;
      }
      observe() {}
      disconnect() {}
      unobserve() {}
      takeRecords() {
        return [];
      }
    }
    vi.stubGlobal("IntersectionObserver", Seen);
    mockApi(handlers(mine));
    const { container } = renderTrip("/travel/trips/t1");
    await screen.findByRole("navigation", { name: "Trip sections" });
    expect(container.querySelector(".trip-slim")).toBeNull();
    act(() => seen([{ isIntersecting: false } as IntersectionObserverEntry], {} as IntersectionObserver));
    const bar = container.querySelector(".trip-slim") as HTMLElement;
    expect(bar).not.toBeNull();
    // The cover stays in place, but its buttons step aside for the bar's.
    expect(container.querySelector(".trip-hero")).not.toBeNull();
    expect(screen.getAllByRole("link", { name: "Back to trips" })).toEqual([within(bar).getByRole("link", { name: "Back to trips" })]);
    expect(screen.getAllByRole("button", { name: "Share the plan" })).toHaveLength(1);
    act(() => seen([{ isIntersecting: true } as IntersectionObserverEntry], {} as IntersectionObserver));
    expect(container.querySelector(".trip-slim")).toBeNull();
    expect(screen.getAllByRole("button", { name: "Share the plan" })).toHaveLength(1);
  });

  it("puts Next up in the header on Plan only", async () => {
    mockApi(handlers(shared, "member"));
    const { container, unmount } = renderTrip("/travel/trips/t2");
    const strip = await screen.findByRole("region", { name: "Next up" });
    expect(container.querySelector(".trip-hero")).toContainElement(strip);
    expect(within(strip).getByRole("button")).toBeInTheDocument();
    unmount();
    renderTrip("/travel/trips/t2?tab=prep");
    await screen.findByRole("navigation", { name: "Trip sections" });
    expect(screen.queryByRole("region", { name: "Next up" })).toBeNull();
  });

  it("marks the open tab with aria-current", async () => {
    mockApi(handlers(mine));
    renderTrip("/travel/trips/t1?tab=ideas");
    const tabs = await screen.findByRole("navigation", { name: "Trip sections" });
    expect(within(tabs).getAllByRole("button").map((b) => b.textContent)).toEqual(["Plan", "Ideas", "Money", "Prep"]);
    expect(within(tabs).getByRole("button", { name: "Ideas" })).toHaveAttribute("aria-current", "page");
    expect(within(tabs).getByRole("button", { name: "Plan" })).not.toHaveAttribute("aria-current");
    await userEvent.setup().click(within(tabs).getByRole("button", { name: "Plan" }));
    await waitFor(() => expect(within(tabs).getByRole("button", { name: "Plan" })).toHaveAttribute("aria-current", "page"));
    expect(within(tabs).getByRole("button", { name: "Ideas" })).not.toHaveAttribute("aria-current");
  });

  it("has the one Add button in the header row beside Share, named for what it adds", async () => {
    mockApi(handlers(mine));
    const { container, unmount } = renderTrip("/travel/trips/t1");
    await screen.findByRole("navigation", { name: "Trip sections" });
    const add = container.querySelector(".trip-hero .trip-actions .trip-add-desktop") as HTMLElement;
    expect(add).toHaveAttribute("aria-label", "Add to Day 1");
    expect(add).toHaveClass("btn-primary");
    expect(add).toHaveTextContent(/^Add$/);
    expect(add.previousElementSibling).toBe(within(add.parentElement as HTMLElement).getByRole("button", { name: "Share the plan" }));
    // Not in the tab bar any more.
    expect(container.querySelector(".trip-tabbar .trip-add-desktop")).toBeNull();
    unmount();
    const other = renderTrip("/travel/trips/t1?tab=ideas");
    await screen.findByRole("navigation", { name: "Trip sections" });
    expect(other.container.querySelector(".trip-slim .trip-add-desktop")).toHaveAttribute("aria-label", "Add an idea");
  });

  it("gives a member People and no menu, and 'Shared by' under the title", async () => {
    mockApi(handlers(shared, "member"));
    const { container } = renderTrip("/travel/trips/t2");
    await screen.findByRole("navigation", { name: "Trip sections" });
    const hero = container.querySelector(".trip-hero") as HTMLElement;
    expect(within(hero).getByRole("button", { name: "People on this trip" })).toHaveTextContent("People");
    expect(within(hero).queryByRole("button", { name: "Trip options" })).toBeNull();
    expect(within(hero).getByText("Shared by Alex T.")).toBeInTheDocument();
  });
});

describe("a plan row on Plan", () => {
  const dinner = {
    id: "b1", trip_id: "t2", kind: "activity", title: "Dinner at Sushi Ten", provider: null, starts: "2027-05-03", ends: null, segments: [], hotel: null,
    address: "1-2-3 Ginza", check_in: null, check_out: null, name: "Dinner at Sushi Ten", day: "2027-05-03", at: "19:00", note: "Ask for the counter",
    reference: "SUSHI42", booked_via: null, category: "Food", place_id: null, scheduled: true, cost: null, logged: false, manual: true,
  } as unknown as Booking;
  const handlers = () => ({
    "GET /me": () => me("member"),
    "GET /travel/trips/t2": () => planOnly(shared, { bookings: [dinner] }),
    "GET /travel/trips/t2/members": () => [owner, sam],
    "GET /travel/trips/t2/activity": () => [] as TripActivity[],
  });
  const open = () => screen.findByRole("button", { name: "Open Dinner at Sushi Ten" });

  it("opens on a tap, showing the address, note and reference, and not the editor", async () => {
    mockApi(handlers());
    renderTrip("/travel/trips/t2?day=2027-05-03");
    const row = await open();
    expect(row).toHaveAttribute("aria-expanded", "false");
    // Folded: only the time, name and kind; the details wait.
    expect(screen.queryByText("1-2-3 Ginza")).toBeNull();
    expect(screen.queryByRole("button", { name: "Change Dinner at Sushi Ten" })).toBeNull();
    await userEvent.setup().click(row);
    expect(row).toHaveAttribute("aria-expanded", "true");
    expect(row).toHaveAttribute("aria-controls");
    expect(screen.getByText("1-2-3 Ginza")).toBeInTheDocument();
    expect(screen.getByText("Ask for the counter")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Copy reference SUSHI42" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Change Dinner at Sushi Ten" })).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Change the entry" })).toBeNull();
  });

  it("opens the editor from Change, for a member too", async () => {
    mockApi(handlers());
    renderTrip("/travel/trips/t2?day=2027-05-03");
    const user = userEvent.setup();
    await user.click(await open());
    await user.click(screen.getByRole("button", { name: "Change Dinner at Sushi Ten" }));
    const form = await screen.findByRole("form", { name: "Change the entry" });
    expect(within(form).getByLabelText("Name")).toHaveValue("Dinner at Sushi Ten");
    expect(screen.queryByRole("button", { name: "Open Dinner at Sushi Ten" })).toBeNull();
  });

  it("folds on a second tap", async () => {
    mockApi(handlers());
    renderTrip("/travel/trips/t2?day=2027-05-03");
    const user = userEvent.setup();
    const row = await open();
    await user.click(row);
    await user.click(row);
    expect(row).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("button", { name: "Change Dinner at Sushi Ten" })).toBeNull();
    expect(screen.queryByText("1-2-3 Ginza")).toBeNull();
  });

  it("opens from the keyboard, the toggle being a real button", async () => {
    mockApi(handlers());
    renderTrip("/travel/trips/t2?day=2027-05-03");
    const user = userEvent.setup();
    const row = await open();
    row.focus();
    await user.keyboard("{Enter}");
    expect(row).toHaveAttribute("aria-expanded", "true");
    await user.keyboard(" ");
    expect(row).toHaveAttribute("aria-expanded", "false");
  });

  it("ignores a press that moved: a swipe, not a tap", async () => {
    mockApi(handlers());
    renderTrip("/travel/trips/t2?day=2027-05-03");
    const row = await open();
    fireEvent.pointerDown(row, { clientX: 100, clientY: 50, pointerId: 1 });
    fireEvent.click(row, { clientX: 120, clientY: 50, detail: 1 });
    expect(row).toHaveAttribute("aria-expanded", "false");
    // A press that stayed put is a tap.
    fireEvent.pointerDown(row, { clientX: 100, clientY: 50, pointerId: 1 });
    fireEvent.click(row, { clientX: 103, clientY: 52, detail: 1 });
    expect(row).toHaveAttribute("aria-expanded", "true");
  });

  it("ignores a tap while the days are scrolling", async () => {
    mockApi(handlers());
    const { container } = renderTrip("/travel/trips/t2?day=2027-05-03");
    const row = await open();
    const track = container.querySelector(".day-track") as HTMLElement;
    fireEvent.scroll(track);
    expect(track).toHaveAttribute("data-scrolling", "true");
    fireEvent.pointerDown(row, { clientX: 100, clientY: 50, pointerId: 1 });
    fireEvent.click(row, { clientX: 100, clientY: 50, detail: 1 });
    expect(row).toHaveAttribute("aria-expanded", "false");
    // It settles, and a tap opens the row again.
    await waitFor(() => expect(track).not.toHaveAttribute("data-scrolling"));
    fireEvent.pointerDown(row, { clientX: 100, clientY: 50, pointerId: 1 });
    fireEvent.click(row, { clientX: 100, clientY: 50, detail: 1 });
    expect(row).toHaveAttribute("aria-expanded", "true");
  });
});

describe("while a trip loads, and when it is opened again", () => {
  const answers = {
    "GET /me": () => me("member"),
    "GET /travel/trips/t2": () => planOnly(shared),
    "GET /travel/trips/t2/members": () => [owner, sam],
    "GET /travel/trips/t2/activity": () => [] as TripActivity[],
  };

  it("holds the title, the dates line and the plan's rows as placeholders, not a bare 'Trip / Loading…'", async () => {
    mockApi({ ...answers, "GET /travel/trips/t2": () => new Promise(() => undefined) });
    renderTrip("/travel/trips/t2");
    expect(document.querySelector(".trip-hero-title .skeleton")).not.toBeNull();
    expect(document.querySelector(".trip-hero-meta .skeleton")).not.toBeNull();
    expect(document.querySelectorAll("p.state")).toHaveLength(0);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Trip");
  });

  it("opens straight on the trip's last answer on a second visit, and refreshes it behind", async () => {
    const calls = mockApi(answers);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const view = () => (
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={["/travel/trips/t2"]}>
          <Routes>
            <Route path="/travel/trips/:id" element={<TripPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    );
    const first = render(view());
    await screen.findByRole("navigation", { name: "Trip sections" });
    first.unmount();
    const before = calls.filter((c) => c.path === "/travel/trips/t2").length;
    render(view());
    // The first frame already has the trip: no placeholder, no 'Trip' title.
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Lisbon");
    expect(document.querySelector(".trip-hero-title .skeleton")).toBeNull();
    await waitFor(() => expect(calls.filter((c) => c.path === "/travel/trips/t2").length).toBeGreaterThan(before));
  });
});

describe("the trips list while it loads", () => {
  it("holds a card's place above Where to next, so the trips do not push it down when they arrive", async () => {
    mockApi({ "GET /me": () => me("owner"), "GET /travel/trips": () => new Promise(() => undefined), "GET /travel/bookings": () => [], "GET /runs": () => [] });
    renderWithProviders(<TripsPage />);
    expect(document.querySelector(".trip-cards .trip-card .skeleton")).not.toBeNull();
    expect(document.querySelectorAll("p.state")).toHaveLength(0);
    const group = document.querySelector(".trip-group");
    const next = await screen.findByRole("heading", { name: "Where to next?" });
    expect(group?.compareDocumentPosition(next)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });
});
