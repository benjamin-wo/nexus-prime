import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Link, MemoryRouter, useLocation, useNavigate } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Me } from "../api";
import { BackLink } from "./BackLink";
import { Shell } from "./Shell";

type Menu = NonNullable<Me["preferences"]>;
const everything: Menu = { track_cards: false, show_invest: true, show_travel: true };

const user = (role: Me["user"]["role"], display_name?: string | null, preferences?: Menu): Me => ({
  user: { telegram_user_id: 1, role, home_currency: "SGD", timezone: "Asia/Singapore", display_name },
  csrf_token: "c",
  preferences,
});

/** A member with Invest and Travel set as given (true shown; false, null or absent hidden). */
const member = (show_invest?: boolean | null, show_travel?: boolean | null): Me =>
  user("member", undefined, { track_cards: false, show_invest, show_travel });

function shell(me: Me, at = "/travel") {
  return render(
    <MemoryRouter initialEntries={[at]}>
      <Shell me={me} onOpenChat={() => {}} onLogout={() => {}}>
        <p>The trips</p>
      </Shell>
    </MemoryRouter>,
  );
}

describe("the shell", () => {
  it("gives a member every department, Settings and the chat", () => {
    shell(user("member", undefined, everything));
    for (const name of ["Today (Home)", "Money", "Investment", "Travel", "Settings"]) {
      expect(screen.getAllByRole("link", { name }).length).toBeGreaterThan(0);
    }
    expect(screen.getAllByRole("button", { name: "Ask Prime" }).length).toBeGreaterThan(0);
  });

  it("keeps three stable controls and opens a searchable Library", async () => {
    shell(user("member", undefined, { ...everything, show_health: true }), "/health");
    const bar = screen.getByRole("navigation", { name: "Main (mobile)" });
    expect([...bar.querySelectorAll("a, button")].map((el) => el.textContent)).toEqual(["Today", "Ask Prime", "Library"]);
    expect(within(bar).getByRole("button", { name: "Ask Prime" }).querySelector("svg.nexus-mark")).not.toBeNull();
    const library = within(bar).getByRole("button", { name: "Library" });
    expect(library).toHaveAttribute("aria-current", "page");
    await userEvent.click(library);
    const sheet = screen.getByRole("dialog", { name: "Library" });
    const links = () => within(sheet).getAllByRole("link").map((a) => a.getAttribute("href"));
    expect(links()).toEqual(["/accounting", "/investment", "/travel", "/health", "/settings"]);
    const search = within(sheet).getByRole("searchbox");
    await userEvent.type(search, "family");
    expect(links()).toEqual(["/travel", "/settings"]);
    await userEvent.clear(search);
    await userEvent.type(search, "history");
    expect(links()).toEqual(["/health/gym/history", "/settings"]);
    await userEvent.click(within(sheet).getByRole("link", { name: /Workout history/ }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("lets people explore hidden areas without changing their preferences", async () => {
    shell(member(false, false), "/accounting/ledger");
    const bar = screen.getByRole("navigation", { name: "Main (mobile)" });
    expect(within(bar).getByRole("link", { name: "Today (Home)" })).not.toHaveAttribute("aria-current");
    await userEvent.click(within(bar).getByRole("button", { name: "Library" }));
    const sheet = screen.getByRole("dialog", { name: "Library" });
    expect(within(sheet).queryByRole("link", { name: /Travel/ })).toBeNull();
    await userEvent.click(within(sheet).getByRole("button", { name: "Browse all" }));
    expect(within(sheet).getByRole("link", { name: /Travel/ })).toHaveAttribute("href", "/travel");
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("keeps Settings current on the pages inside it, with no department tabs", () => {
    shell(user("member"), "/settings/email");
    const rail = screen.getByRole("navigation", { name: "Main" });
    expect(within(rail).getByRole("link", { name: "Settings" })).toHaveAttribute("aria-current", "page");
    expect(within(rail).getByRole("link", { name: "Money" })).not.toHaveAttribute("aria-current");
    expect(screen.queryByRole("navigation", { name: "Money pages" })).toBeNull();
  });

  it("lists Money's tabs without Email, and Investment's as Trade plans", () => {
    const { unmount } = shell(user("member", undefined, everything), "/accounting/budgets");
    const tabs = screen.getByRole("navigation", { name: "Money pages" });
    expect(within(tabs).getAllByRole("link").map((l) => l.textContent)).toEqual(["Overview", "Ledger", "Budgets", "Cash flow"]);
    expect(within(tabs).getByRole("link", { name: "Budgets" })).toHaveAttribute("href", "/accounting/budgets");
    expect(within(tabs).getByRole("link", { name: "Budgets" })).toHaveAttribute("aria-current", "page");
    unmount();
    shell(user("member", undefined, everything), "/investment/plans");
    const invest = screen.getByRole("navigation", { name: "Investment pages" });
    expect(within(invest).getAllByRole("link").map((l) => l.textContent)).toEqual(["Portfolio", "Watchlist", "Trade plans"]);
  });

  it("gives a guest only their trips, a way out and no chat", () => {
    shell(user("guest"));
    expect(screen.getByText("The trips")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign out" })).toBeInTheDocument();
    for (const name of ["Today (Home)", "Money", "Investment", "Settings"]) {
      expect(screen.queryByRole("link", { name })).toBeNull();
    }
    expect(screen.queryByRole("button", { name: "Ask Prime" })).toBeNull();
    expect(screen.queryByRole("navigation", { name: "Main" })).toBeNull();
    expect(screen.queryByRole("navigation", { name: "Main (mobile)" })).toBeNull();
    // The app's name is the only link, and it goes to Travel.
    expect(screen.getAllByRole("link").map((l) => l.getAttribute("href"))).toEqual(["/travel"]);
  });

  it("shows a guest who is signed in beside Sign out, and nothing when they have no name", () => {
    const { unmount } = shell(user("guest", "Gus L."));
    expect(screen.getByText("Gus L.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign out" })).toBeInTheDocument();
    unmount();
    shell(user("guest", null));
    expect(screen.queryByText("Gus L.")).toBeNull();
    expect(screen.getByRole("button", { name: "Sign out" })).toBeInTheDocument();
  });
});

describe("Invest and Travel in the menu", () => {
  const bar = () => screen.getByRole("navigation", { name: "Main (mobile)" });
  const rail = () => screen.getByRole("navigation", { name: "Main" });
  const labels = (nav: HTMLElement) => within(nav).getAllByRole("link").map((l) => l.textContent);

  it("hides both until they are on: not decided, absent and switched off all read as hidden", () => {
    for (const me of [member(null, null), member(), member(false, false), user("member")]) {
      const { unmount } = shell(me, "/accounting");
      expect(labels(bar())).toEqual(["Today"]);
      expect(labels(rail())).toEqual(["Today", "Money", "Settings"]);
      unmount();
    }
  });

  it("shows just Invest when only it is on", () => {
    shell(member(true, null), "/accounting");
    expect(labels(bar())).toEqual(["Today"]);
    expect(labels(rail())).toEqual(["Today", "Money", "Investment", "Settings"]);
  });

  it("shows just Travel in the rail, when only it is on", () => {
    shell(member(false, true), "/accounting");
    expect(labels(bar())).toEqual(["Today"]);
    expect(labels(rail())).toEqual(["Today", "Money", "Travel", "Settings"]);
  });

  it("shows both", () => {
    shell(member(true, true), "/accounting");
    expect(labels(rail())).toEqual(["Today", "Money", "Investment", "Travel", "Settings"]);
    expect(labels(bar())).toEqual(["Today"]);
  });

  it("keeps a hidden section's pages open, with its own tabs and Library as the place you are", () => {
    shell(member(null, null), "/investment/plans");
    expect(screen.getByText("The trips")).toBeInTheDocument();
    expect(within(screen.getByRole("navigation", { name: "Investment pages" })).getAllByRole("link")).toHaveLength(3);
    for (const nav of [bar(), rail()]) {
      expect(within(nav).queryByRole("link", { current: "page" })).toBeNull();
      expect(within(nav).getByRole("button", { name: "Library" })).toHaveAttribute("aria-current", "page");
    }
  });

  it("marks Library on the phone for a section in the menu, and the rail's own link on the rail", () => {
    shell(member(true, null), "/investment/plans");
    expect(within(bar()).getByRole("button", { name: "Library" })).toHaveAttribute("aria-current", "page");
    expect(within(rail()).getByRole("button", { name: "Library" })).not.toHaveAttribute("aria-current");
    expect(within(rail()).getByRole("link", { name: "Investment" })).toHaveAttribute("aria-current", "page");
  });

  it("marks neither Library nor a department on the rail at Settings, only Settings", () => {
    shell(member(true, null), "/settings");
    expect(within(rail()).getByRole("button", { name: "Library" })).not.toHaveAttribute("aria-current");
    expect(within(rail()).getByRole("link", { name: "Settings" })).toHaveAttribute("aria-current", "page");
    expect(within(bar()).getByRole("button", { name: "Library" })).toHaveAttribute("aria-current", "page");
  });

  it("does not mark Library on Today", () => {
    shell(member(true, null), "/app");
    expect(within(bar()).getByRole("button", { name: "Library" })).not.toHaveAttribute("aria-current");
    expect(within(rail()).getByRole("button", { name: "Library" })).not.toHaveAttribute("aria-current");
  });

  it("does not hide a guest's trips or give them the menu", () => {
    shell(user("guest", "Gus L.", { track_cards: false, show_invest: null, show_travel: null }));
    expect(screen.queryByRole("navigation", { name: "Main (mobile)" })).toBeNull();
  });
});

describe("the offline notice", () => {
  const notice = (waiting?: number) =>
    render(
      <MemoryRouter initialEntries={["/"]}>
        <Shell me={user("member")} onOpenChat={() => {}} onLogout={() => {}} offlineWaiting={waiting}>
          <p>The page</p>
        </Shell>
      </MemoryRouter>,
    );

  it("says how many expenses will sync, above the page and not over it", () => {
    notice(1);
    const text = screen.getByRole("status");
    expect(text).toHaveTextContent("You're offline. 1 expense will sync when you're back.");
    // In the flow before the page, not positioned over it.
    expect(text.compareDocumentPosition(screen.getByText("The page")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(text.className).toBe("offline-notice");
  });

  it("uses the plural", () => {
    notice(3);
    expect(screen.getByRole("status")).toHaveTextContent("3 expenses will sync");
  });

  it.each([undefined, 0])("is not there with %s waiting", (waiting) => {
    notice(waiting);
    expect(screen.queryByText(/You're offline/)).toBeNull();
  });
});

describe("the way into chat", () => {
  it("opens the chat from the bar and from the rail", async () => {
    const onOpenChat = vi.fn();
    render(
      <MemoryRouter initialEntries={["/accounting"]}>
        <Shell me={user("member")} onOpenChat={onOpenChat} onLogout={() => {}}>
          <p>The page</p>
        </Shell>
      </MemoryRouter>,
    );
    const user_ = userEvent.setup();
    for (const nav of ["Main (mobile)", "Main"]) {
      await user_.click(within(screen.getByRole("navigation", { name: nav })).getByRole("button", { name: "Ask Prime" }));
    }
    expect(onOpenChat).toHaveBeenCalledTimes(2);
  });
});

describe("scroll between pages", () => {
  function Pages() {
    const navigate = useNavigate();
    const { pathname } = useLocation();
    return (
      <>
        <p>at {pathname}</p>
        <Link to="/investment">Go to Invest</Link>
        <button onClick={() => navigate(-1)}>Back</button>
      </>
    );
  }
  const open = () => {
    render(
      <MemoryRouter initialEntries={["/accounting"]}>
        <Shell me={user("member", undefined, everything)} onOpenChat={() => {}} onLogout={() => {}}>
          <Pages />
        </Shell>
      </MemoryRouter>,
    );
    return document.querySelector("main.main-viewport") as HTMLElement;
  };
  const scrollTo = (el: HTMLElement, top: number) => {
    el.scrollTop = top;
    el.dispatchEvent(new Event("scroll"));
  };

  it("opens a new page at the top and restores a page's place when going back", async () => {
    const main = open();
    scrollTo(main, 420);
    await userEvent.click(screen.getByRole("link", { name: "Go to Invest" }));
    expect(screen.getByText("at /investment")).toBeInTheDocument();
    expect(main.scrollTop).toBe(0);
    scrollTo(main, 90);
    await userEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.getByText("at /accounting")).toBeInTheDocument();
    expect(main.scrollTop).toBe(420);
  });
});

describe("the in-app back control and Telegram's own", () => {
  afterEach(() => {
    delete (window as { Telegram?: unknown }).Telegram;
  });

  it("marks the shell while Telegram's back button shows, on a page inside a section only", () => {
    const BackButton = { show: vi.fn(), hide: vi.fn(), onClick: vi.fn(), offClick: vi.fn() };
    (window as { Telegram?: unknown }).Telegram = { WebApp: { BackButton } };
    const { unmount } = shell(user("member", undefined, everything), "/travel/trips/t1");
    expect(BackButton.show).toHaveBeenCalled();
    expect(document.querySelector(".shell")).toHaveAttribute("data-native-back");
    unmount();
    shell(user("member", undefined, everything), "/travel");
    expect(document.querySelector(".shell")).not.toHaveAttribute("data-native-back");
  });

  it("does not mark the shell outside Telegram", () => {
    shell(user("member", undefined, everything), "/travel/trips/t1");
    expect(document.querySelector(".shell")).not.toHaveAttribute("data-native-back");
  });

  it("goes back to where you came from, and falls back to the parent page when there is none", async () => {
    const Page = () => {
      const { pathname } = useLocation();
      return pathname === "/settings/email" ? <BackLink to="/settings">Back to Settings</BackLink> : <Link to="/settings/email">Open email</Link>;
    };
    const home = render(
      <MemoryRouter initialEntries={["/app"]}>
        <Shell me={user("member")} onOpenChat={() => {}} onLogout={() => {}}>
          <Page />
        </Shell>
      </MemoryRouter>,
    );
    await userEvent.click(screen.getByRole("link", { name: "Open email" }));
    // Came from Home, not Settings: goes there and says only "Back".
    const back = screen.getByRole("link", { name: "Back" });
    expect(back).toHaveAttribute("href", "/settings");
    await userEvent.click(back);
    expect(screen.getByRole("link", { name: "Open email" })).toBeInTheDocument();
    home.unmount();
    // Opened directly: the parent page, named.
    render(
      <MemoryRouter initialEntries={["/settings/email"]}>
        <Shell me={user("member")} onOpenChat={() => {}} onLogout={() => {}}>
          <Page />
        </Shell>
      </MemoryRouter>,
    );
    expect(screen.getByRole("link", { name: "Back to Settings" })).toHaveAttribute("href", "/settings");
  });

  it("keeps the parent's name when the previous page is that parent", async () => {
    const Page = () => {
      const { pathname } = useLocation();
      return pathname === "/settings/email" ? <BackLink to="/settings">Back to Settings</BackLink> : <Link to="/settings/email">Open email</Link>;
    };
    render(
      <MemoryRouter initialEntries={["/settings"]}>
        <Shell me={user("member")} onOpenChat={() => {}} onLogout={() => {}}>
          <Page />
        </Shell>
      </MemoryRouter>,
    );
    await userEvent.click(screen.getByRole("link", { name: "Open email" }));
    await userEvent.click(screen.getByRole("link", { name: "Back to Settings" }));
    expect(screen.getByRole("link", { name: "Open email" })).toBeInTheDocument();
  });
});

describe("Settings in the new navigation", () => {
  it("marks Library on the bottom bar for Settings and the pages inside it", () => {
    for (const at of ["/settings", "/settings/email"]) {
      const { unmount } = shell(user("member", undefined, everything), at);
      const bar = screen.getByRole("navigation", { name: "Main (mobile)" });
      expect(within(bar).getByRole("button", { name: "Library" })).toHaveAttribute("aria-current", "page");
      unmount();
    }
  });

  it("marks Settings in the open Library", async () => {
    shell(user("member", undefined, everything), "/settings");
    await userEvent.click(within(screen.getByRole("navigation", { name: "Main (mobile)" })).getByRole("button", { name: "Library" }));
    expect(within(screen.getByRole("dialog", { name: "Library" })).getByRole("link", { name: /Settings/ })).toHaveAttribute("aria-current", "page");
  });
});
