import { cloneElement, type CSSProperties, type ReactElement, type ReactNode, type RefObject, useEffect, useRef, useState } from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router-dom";

import type { Me } from "../api";
import { DEPARTMENTS, departmentFor, inMenu } from "../departments";
import { useCurrentDot, useReveal } from "../motion";
import { DemoBanner } from "./DemoBanner";
import { pullIsSafe, withMiniApp } from "../telegram";
import { CHROME, useScheme } from "../theme";
import { type PullStatus, usePullToRefresh } from "../usePullToRefresh";
import { InviteButton } from "./InviteButton";
import { NexusMark } from "./NexusMark";
import { Sheet } from "./Sheet";
import { Button, Row, RowList, Tabs } from "./ui";
import "./shell.css";

/** Places in the phone's bottom bar, two each side of the Nexus mark (DESIGN.md §5 "The bottom bar"). */
const BAR_SLOTS = 4;

/** True while the page is being scrolled down (past its top, short of its end):
 * the floating buttons step aside then, so they never sit on what's being read,
 * and come back on the way up or at the end of the page. */
function useScrollingDown(area: RefObject<HTMLElement | null>, page: string): boolean {
  const [down, setDown] = useState(false);
  useEffect(() => {
    const el = area.current;
    setDown(false);
    if (!el) return;
    let last = el.scrollTop;
    const onScroll = () => {
      const top = el.scrollTop;
      const atEnd = top + el.clientHeight >= el.scrollHeight - 24;
      if (atEnd || top < 80 || top < last - 6) setDown(false);
      else if (top > last + 6) setDown(true);
      if (Math.abs(top - last) > 6 || atEnd) last = top;
    };
    el.addEventListener("scroll", onScroll, { passive: true });
    return () => el.removeEventListener("scroll", onScroll);
  }, [area, page]);
  return down;
}

/** The bottom bar's height (its safe-area padding too), kept in --bar-h on the shell so the page's
 * bottom padding always clears the bar, whatever the text size or the device's inset. */
function useBarHeight(shell: RefObject<HTMLElement | null>, bar: RefObject<HTMLElement | null>) {
  useEffect(() => {
    const root = shell.current;
    const el = bar.current;
    if (!root || !el) return;
    const measure = () => root.style.setProperty("--bar-h", `${el.offsetHeight}px`);
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const watcher = new ResizeObserver(measure);
    watcher.observe(el);
    return () => watcher.disconnect();
  }, [shell, bar]);
}

/** A page inside a section (a trip, a stock, a plan) and where "back" goes when
 * there's no earlier page to return to. */
const DETAIL: [RegExp, string][] = [
  [/^\/travel\/(trips|research)\/./, "/travel"],
  [/^\/investment\/stocks\/./, "/investment/watchlist"],
  [/^\/investment\/plans\/./, "/investment/plans"],
  [/^\/settings\/./, "/settings"],
];

/** In Telegram, its own back button (top left) on a page inside a section. */
function useTelegramBack(pathname: string, first: boolean) {
  const navigate = useNavigate();
  const parent = DETAIL.find(([pattern]) => pattern.test(pathname))?.[1];
  useEffect(() => {
    let undo = () => {};
    const stop = withMiniApp((app) => {
      const back = app.BackButton;
      if (!back) return;
      if (!parent) {
        back.hide();
        return;
      }
      const go = () => (first ? navigate(parent) : navigate(-1));
      back.onClick(go);
      back.show();
      undo = () => back.offClick(go);
    });
    return () => {
      stop();
      undo();
    };
  }, [parent, first, navigate]);
}

/** Telegram's header (and the bar under the app) in the page's own colour (Paper has no hero). */
function useTelegramColours() {
  const scheme = useScheme();
  useEffect(
    () =>
      withMiniApp((app) => {
        const colours = CHROME[scheme];
        app.setHeaderColor?.(colours.shell);
        app.setBackgroundColor?.(colours.shell);
        app.setBottomBarColor?.(colours.bar);
      }),
    [scheme],
  );
}

/** The pages of money data that can be pulled down to refresh: Home, the Money overview, the Ledger and Budgets. */
const PULLABLE = new Set(["/app", "/accounting", "/accounting/ledger", "/accounting/budgets"]);

/** The spinner that shows while a page is pulled down and refreshed, announced as "Refreshing…" and
 * "Updated". The button is for keyboards and screen readers (it shows only while focused). */
function PullIndicator({ status, onRefresh }: { status: PullStatus; onRefresh?: () => void }) {
  return (
    <div className={`ptr ptr-${status}`}>
      <div className="ptr-spinner" aria-hidden="true" />
      <p className="sr-only" role="status">
        {status === "refreshing" ? "Refreshing…" : status === "done" ? "Updated" : ""}
      </p>
      {onRefresh && (
        <Button variant="secondary" className="ptr-button" onClick={onRefresh}>
          Refresh
        </Button>
      )}
    </div>
  );
}

/** The brand mark, as the rail and a guest's header show it. */
function BrandMark() {
  return (
    <span className="brand-mark" aria-hidden="true">
      <NexusMark size={34} />
    </span>
  );
}

/** The front desk (Home), a switcher for the departments behind it, Settings and
 * Nexus: a rail on wide screens; on phones a bottom bar of text labels with the Nexus mark in the middle. A department's own pages are tabs along the top of its section.
 *
 * A guest (someone a trip's owner brought in) gets none of that: a slim header with
 * the app's name and Sign out above their trips, and no chat. */
export function Shell({
  me,
  onOpenChat,
  onLogout,
  onRefresh,
  offlineWaiting = 0,
  children,
}: {
  me: Me;
  /** Opens the chat: the "Ask" tab in the bottom bar and "Ask Nexus" in the rail. */
  onOpenChat: () => void;
  onLogout: () => void;
  /** Refetches what the page shows; given, Home, Money overview, Ledger and Budgets can be pulled down to refresh. */
  onRefresh?: () => Promise<unknown>;
  /** While the phone is offline: how many expenses saved on it are waiting to sync. A notice shows above the page. */
  offlineWaiting?: number;
  children: ReactNode;
}) {
  const { pathname, key } = useLocation();
  useTelegramBack(pathname, key === "default");
  useTelegramColours();
  const here = departmentFor(pathname);
  const content = useRef<HTMLDivElement>(null);
  const viewport = useRef<HTMLElement>(null);
  const scrolling = useScrollingDown(viewport, pathname);
  const shell = useRef<HTMLDivElement>(null);
  const bar = useRef<HTMLElement>(null);
  useBarHeight(shell, bar);
  // One dot per bar: under the current label in the bottom bar, beside the current item in the rail.
  const barDot = useCurrentDot<HTMLElement>({ axis: "x", gap: 2 }, bar);
  const railDot = useCurrentDot<HTMLElement>({ axis: "y", gap: 4 });
  useReveal(content);
  const pullable = onRefresh && PULLABLE.has(pathname) ? onRefresh : undefined;
  const pull = usePullToRefresh(viewport, pullable, pullIsSafe);
  // The rail names each place in full; the bottom bar on a phone uses a short word (Home reads "Today"),
  // and its accessible name keeps the full one ("Invest (Investment)"). Text only, no icons.
  const links = (bar: boolean) => [
    <NavLink
      key="home"
      to="/app"
      end
      className={({ isActive }) => `nav-link${isActive ? " active" : ""}`}
      aria-label={bar ? "Today (Home)" : undefined}
    >
      <span className="nav-label" data-dot-label>{bar ? "Today" : "Home"}</span>
    </NavLink>,
    ...DEPARTMENTS.filter((d) => inMenu(d, me.preferences)).map((d) => (
      <NavLink
        key={d.name}
        to={d.path}
        className={({ isActive }) => `nav-link${isActive ? " active" : ""}`}
        aria-label={bar && d.short !== d.label ? `${d.short} (${d.label})` : undefined}
      >
        <span className="nav-label" data-dot-label>{bar ? d.short : d.label}</span>
      </NavLink>
    )),
  ];
  const barLinks = links(true);
  // The bottom bar has four slots around the Nexus mark, two on each side, so the mark is always in the
  // middle. With more places than that (Today and four departments), the fourth slot is More, a sheet with
  // the rest; More carries the dot when the page is one of them.
  const menu = DEPARTMENTS.filter((d) => inMenu(d, me.preferences));
  const crowded = barLinks.length > BAR_SLOTS;
  const more = crowded ? menu.slice(BAR_SLOTS - 2) : [];
  const [moreOpen, setMoreOpen] = useState(false);
  useEffect(() => setMoreOpen(false), [pathname]);
  const inMore = here !== undefined && more.some((d) => d.name === here.name);
  const barItems: ReactElement[] = crowded ? barLinks.slice(0, BAR_SLOTS - 1) : barLinks.slice(0, BAR_SLOTS);
  if (crowded) {
    barItems.push(
      <button
        key="more"
        type="button"
        className={`nav-link nav-more${inMore ? " active" : ""}`}
        aria-current={inMore ? "page" : undefined}
        aria-haspopup="dialog"
        aria-label={`More (${more.map((d) => d.label).join(", ")})`}
        onClick={() => setMoreOpen(true)}
      >
        <span className="nav-label" data-dot-label>More</span>
      </button>,
    );
  }
  // Columns 1 and 2, then the mark in 3, then 4 and 5: placed, so three places leave the last slot empty
  // rather than pull the mark off centre.
  const slot = (item: ReactElement, column: number) =>
    cloneElement(item as ReactElement<{ style?: CSSProperties }>, { style: { gridColumn: column } });
  const settings = (
    <NavLink to="/settings" className={({ isActive }) => `nav-link${isActive ? " active" : ""}`}>
      <span className="nav-label" data-dot-label>Settings</span>
    </NavLink>
  );
  if (me.user.role === "guest") {
    return (
      <div className={`shell guest-shell${scrolling ? " scrolling-down" : ""}`}>
        <header className="guest-bar">
          <Link className="guest-brand" to="/travel">
            <BrandMark />
            <span>Nexus</span>
          </Link>
          <div className="guest-user">
            {me.user.display_name && <span className="guest-name">{me.user.display_name}</span>}
            <Button variant="text" onClick={onLogout}>
              Sign out
            </Button>
          </div>
        </header>
        <main className="main-viewport" ref={viewport}>
          <div className="content" ref={content}>
            {children}
          </div>
        </main>
      </div>
    );
  }
  // The way into chat: the one-colour Nexus mark. In the bar it sits in the middle (no fill, glow or shadow);
  // in the rail it is a small mark before the text "Ask Nexus".
  const ask = (inBar: boolean) => (
    <button type="button" className={inBar ? "bar-nexus" : "nav-link nav-ask"} aria-label="Ask Nexus" onClick={onOpenChat}>
      <NexusMark size={inBar ? 30 : 20} state={inBar ? "idle" : undefined} />
      {!inBar && <span className="nav-label">Ask Nexus</span>}
    </button>
  );
  return (
    <div className={`shell${scrolling ? " scrolling-down" : ""}`} ref={shell}>
      {me.demo && <DemoBanner expiresAt={me.demo.expires_at} onSignIn={onLogout} />}
      {offlineWaiting > 0 && (
        <div className="offline-notice" role="status">
          <p>
            You're offline. {offlineWaiting} {offlineWaiting === 1 ? "expense" : "expenses"} will sync when you're
            back.
          </p>
        </div>
      )}
      <nav className="rail" aria-label="Main" ref={railDot.host}>
        <div className="brand">
          <BrandMark />
          <span>Nexus</span>
        </div>
        {links(false)}
        {settings}
        {ask(false)}
        <i ref={railDot.dot} className="current-dot" aria-hidden="true" />
        <div className="spacer" />
        {me.user.role === "owner" && !me.demo && <InviteButton />}
        <Button variant="text" onClick={onLogout}>
          Sign out
        </Button>
      </nav>
      <main className="main-viewport" ref={viewport}>
        {pullable && <PullIndicator status={pull.status} onRefresh={pull.refresh} />}
        <div className="content" ref={content}>
          {/* One tab is no choice: only show the bar when there are two or more. */}
          {here && here.tabs.length > 1 && (
            <Tabs label={`${here.label} pages`} items={here.tabs} />
          )}
          {children}
        </div>
      </main>
      {/* Two places, the Nexus mark, two places: equal-width text labels, the current one in ink with a dot
          under it; More holds the rest when there are more than four. Settings is on Home (top right). */}
      <nav className="bottom-nav" aria-label="Main (mobile)" ref={bar}>
        {barItems.slice(0, 2).map((item, i) => slot(item, i + 1))}
        {ask(true)}
        {barItems.slice(2).map((item, i) => slot(item, i + 4))}
        <i ref={barDot.dot} className="current-dot" aria-hidden="true" />
      </nav>
      {moreOpen && (
        <Sheet title="More" onClose={() => setMoreOpen(false)}>
          <RowList aria-label="More places">
            {more.map((d) => (
              <Row key={d.name} to={d.path} title={d.label} />
            ))}
          </RowList>
        </Sheet>
      )}
    </div>
  );
}
