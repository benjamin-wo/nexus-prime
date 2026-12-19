import { type ReactNode, type RefObject, useEffect, useRef, useState } from "react";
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
import { Library } from "./Library";
import { Button, Tabs } from "./ui";
import "./shell.css";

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
  /** Opens the chat: Ask Prime in either navigation. */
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
  const shell = useRef<HTMLDivElement>(null);
  const bar = useRef<HTMLElement>(null);
  useBarHeight(shell, bar);
  // One dot per bar: under the current label in the bottom bar, beside the current item in the rail.
  const barDot = useCurrentDot<HTMLElement>({ axis: "x", gap: 2 }, bar);
  const railDot = useCurrentDot<HTMLElement>({ axis: "y", gap: 4 });
  useReveal(content);
  const pullable = onRefresh && PULLABLE.has(pathname) ? onRefresh : undefined;
  const pull = usePullToRefresh(viewport, pullable, pullIsSafe);
  const menu = DEPARTMENTS.filter((d) => inMenu(d, me.preferences));
  const [libraryOpen, setLibraryOpen] = useState(false);
  useEffect(() => setLibraryOpen(false), [pathname]);
  const today = (
    <NavLink to="/app" end className="nav-link" aria-label="Today (Home)">
      <span className="nav-label" data-dot-label>Today</span>
    </NavLink>
  );
  const library = (mobile: boolean) => {
    const current = mobile && !!here && menu.includes(here);
    return (
      <button type="button" className={`nav-link nav-library${current ? " active" : ""}`}
        aria-current={current ? "page" : undefined} aria-haspopup="dialog" aria-expanded={libraryOpen}
        onClick={() => setLibraryOpen(true)}>
        <span className="nav-label" data-dot-label>Library</span>
      </button>
    );
  };
  const settings = (
    <NavLink to="/settings" className={({ isActive }) => `nav-link${isActive ? " active" : ""}`}>
      <span className="nav-label" data-dot-label>Settings</span>
    </NavLink>
  );
  if (me.user.role === "guest") {
    return (
      <div className="shell guest-shell">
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
  const ask = (
    <button type="button" className="nav-link nav-ask" onClick={onOpenChat}>
      <NexusMark size={20} state="idle" />
      <span className="nav-label">Ask Prime</span>
    </button>
  );
  return (
    <div className="shell" ref={shell}>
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
        {today}
        {ask}
        {library(false)}
        <div className="rail-shortcuts">
          {menu.map((d) => (
            <NavLink key={d.name} to={d.path} className="nav-link">
              <span className="nav-label" data-dot-label>{d.label}</span>
            </NavLink>
          ))}
        </div>
        {settings}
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
      <nav className="bottom-nav" aria-label="Main (mobile)" ref={bar}>
        {today}
        {ask}
        {library(true)}
        <i ref={barDot.dot} className="current-dot" aria-hidden="true" />
      </nav>
      {libraryOpen && <Library preferences={me.preferences} close={() => setLibraryOpen(false)} />}
    </div>
  );
}
