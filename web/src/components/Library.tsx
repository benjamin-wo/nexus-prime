import { Suspense, useState } from "react";
import { Link, useLocation } from "react-router-dom";

import { DEPARTMENTS, inMenu, type MenuPreferences } from "../departments";
import { lazyNamed } from "../lazyPage";
import { Icon, type IconName } from "./Icon";
import { Sheet } from "./Sheet";
import { Button } from "./ui";

// Fetched only when Spaces is on for the person and the Library is opened, so the main bundle holds none of it.
const YourSpaces = lazyNamed(() => import("./YourSpaces"), "YourSpaces");

const areas: Record<string, { icon: IconName; hint: string; keywords?: string }> = {
  accounting: { icon: "accounting", hint: "Spending, bills and budgets" },
  investment: { icon: "investment", hint: "Portfolio, watchlist and trade plans" },
  travel: { icon: "travel", hint: "Trips, family time and Personal Radar", keywords: "weather forecast flight rail exchange rate" },
  health: { icon: "walk", hint: "Food, weight and workouts" },
};

/** A local index of destinations. Searches never leave this component. `spaces` is the per-person switch for
 * Spaces: without it the list is not asked for and nothing about spaces shows. */
export function Library({ preferences, spaces = false, close }: { preferences?: MenuPreferences; spaces?: boolean; close: () => void }) {
  const { pathname } = useLocation();
  const inSettings = pathname === "/settings" || pathname.startsWith("/settings/");
  const [query, setQuery] = useState("");
  const [all, setAll] = useState(false);
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const matches = (text: string) => words.every((word) => text.toLowerCase().includes(word));
  const pinned = DEPARTMENTS.filter((d) => inMenu(d, preferences));
  const searching = words.length > 0;
  const links = (all || searching ? DEPARTMENTS : pinned).flatMap((d) => {
    const { hint, icon, keywords } = areas[d.name] ?? { icon: "home", hint: d.blurb };
    const pages = [...d.tabs];
    if (d.name === "health") pages.push(
      { to: "/health/gym/routines", label: "Routines" },
      { to: "/health/gym/history", label: "Workout history" },
      { to: "/health/gym/library", label: "Exercise library" },
    );
    const root = { to: d.path, label: d.label, hint, icon };
    if (!searching) return [root];
    const results = pages.filter((p) => p.to !== d.path && matches(d.label + " " + p.label))
      .map((p) => ({ ...p, hint: d.label, icon }));
    if (matches([d.label, d.short, hint, keywords, d.tabs[0]?.label].join(" "))) results.push(root);
    return results;
  });
  return (
    <Sheet title="Library" initialFocus="dialog" onClose={close}>
      <div className="library">
        <input className="input" type="search" aria-label="Search Library" placeholder="Find a page or topic" value={query}
          onChange={(e) => setQuery(e.target.value)} />
        {!searching && pinned.length < DEPARTMENTS.length && (
          <div className="library-filter">
            <strong>{all ? "All areas" : "In your menu"}</strong>
            <Button variant="text" size="sm" onClick={() => setAll(!all)}>{all ? "Show my menu" : "Browse all"}</Button>
          </div>
        )}
        <nav aria-label="Library pages">
          {links.map(({ to, label, hint, icon }) => (
            <Link key={to} to={to} onClick={close} aria-current={!inSettings && (pathname === to || pathname.startsWith(`${to}/`)) ? "page" : undefined}>
              <Icon name={icon} size={22} />
              <span><strong>{label}</strong><small>{hint}</small></span>
              <Icon name="chevron" size={16} />
            </Link>
          ))}
          {!links.length && <p role="status">No pages found. Try “budget”, “trips” or “workout”.</p>}
        </nav>
        {spaces && (
          <Suspense fallback={null}>
            <YourSpaces words={words} close={close} />
          </Suspense>
        )}
        <Link className="library-settings" to="/settings" onClick={close} aria-current={inSettings ? "page" : undefined}>Settings and menu preferences</Link>
      </div>
    </Sheet>
  );
}
