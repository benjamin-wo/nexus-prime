// The page the person has open, as the chat tells the server: a kind (the pages the server knows by name),
// and for a trip, a stock or a space, which one; for a trip its open tab and day, for the gym its tab.
// Never a title or a label: the server builds those itself, from the person's own data.
//
// The server (`application/page_context.py`) parses exactly these kinds. An older server refuses a field it
// doesn't know, so the context goes only when `GET /api/config` says `page_context: true`: `sharedPage` answers
// None for an older server, a failed config read, or a page without a kind.

import { type QueryClient, useQuery } from "@tanstack/react-query";

import { api } from "./api";

export type PageKind =
  | "today"
  | "trip"
  | "budget"
  | "ledger"
  | "cash_flow"
  | "investments"
  | "stock"
  | "health"
  | "gym"
  | "space";

export type PageContext = { kind: PageKind; id?: string; tab?: string; day?: string };

const TRIP_TABS = new Set(["plan", "ideas", "money", "prep"]);
const GYM_TABS = new Set(["routines", "library", "history"]);
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
// The server's ticker shape, with room for what it trims (a leading $).
const SYMBOL = /^\$?[A-Za-z][A-Za-z0-9]{0,5}(?:[.-][A-Za-z0-9]{1,2})?$/;
const SPACE_ID = /^[A-Za-z0-9_-]{1,64}$/;

/** The pages with no id or tab, by their path. */
const PLAIN: Record<string, PageKind> = {
  "/app": "today",
  "/accounting/budgets": "budget",
  "/accounting/ledger": "ledger",
  "/accounting/cashflow": "cash_flow",
  "/investment": "investments",
  "/health": "health",
};

/** What the chip says: the app's own words for the page, never the person's. */
const LABELS: Record<PageKind, string> = {
  today: "Today",
  trip: "This trip",
  budget: "Budget",
  ledger: "Ledger",
  cash_flow: "Cash flow",
  investments: "Investments",
  stock: "This stock",
  health: "Health",
  gym: "Gym",
  space: "This space",
};

export const pageLabel = (context: PageContext): string => LABELS[context.kind];

function isDay(value: string | null): value is string {
  if (!value || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const at = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(at.getTime()) && at.toISOString().startsWith(value);
}

function segment(raw: string): string | null {
  try {
    return decodeURIComponent(raw);
  } catch {
    return null;
  }
}

/** The page at this address as the server reads it, or null for a page it has no kind for. A tab or day it would
 * refuse is left out, since the server drops the whole context for one. */
export function pageContextOf(pathname: string, search = ""): PageContext | null {
  const path = pathname.length > 1 ? pathname.replace(/\/+$/, "") : pathname;
  const plain = PLAIN[path];
  if (plain) return { kind: plain };

  const parts = path.split("/").slice(1);
  const query = new URLSearchParams(search);
  const [a, b, c] = parts;

  if (a === "travel" && b === "trips" && c && parts.length === 3) {
    const id = segment(c);
    if (!id || !UUID.test(id)) return null;
    const tab = query.get("tab");
    const day = query.get("day");
    return { kind: "trip", id, ...(tab && TRIP_TABS.has(tab) ? { tab } : {}), ...(isDay(day) ? { day } : {}) };
  }
  if (a === "investment" && b === "stocks" && c && parts.length === 3) {
    const id = segment(c);
    return id && SYMBOL.test(id) ? { kind: "stock", id } : null;
  }
  if (a === "health" && b === "gym" && parts.length <= 3) {
    if (!c) return { kind: "gym", tab: "today" };
    return GYM_TABS.has(c) ? { kind: "gym", tab: c } : null;
  }
  if (a === "spaces" && b && parts.length === 2) {
    const id = segment(b);
    return id && SPACE_ID.test(id) ? { kind: "space", id } : null;
  }
  return null;
}

/** The id of the space open at this address, else null. */
export function spaceIdOf(pathname: string, search = ""): string | null {
  const page = pageContextOf(pathname, search);
  return page?.kind === "space" ? (page.id ?? null) : null;
}

type Config = { page_context?: boolean };
const CONFIG_KEY = ["config"] as const;
const CONFIG_STALE_MS = 5 * 60_000;
const readConfig = () => api<Config>("/config");

/** Whether this server takes the open page. A missing answer, a failed read or an older server is no. Shares the
 * `["config"]` query with the views switch, so it is one request. */
export function usePageContextEnabled(): boolean {
  const config = useQuery({ queryKey: CONFIG_KEY, queryFn: readConfig, staleTime: CONFIG_STALE_MS });
  return config.data?.page_context === true;
}

/** What to send with a message: the page at this address, only if the server takes it. The address is read by the
 * caller when the message is sent; this waits for the config only if it isn't known yet (a first message right as
 * the chat opens). Never throws. */
export async function sharedPage(client: QueryClient, pathname: string, search = ""): Promise<PageContext | null> {
  const page = pageContextOf(pathname, search);
  if (!page) return null;
  try {
    const config = await client.fetchQuery({ queryKey: CONFIG_KEY, queryFn: readConfig, staleTime: CONFIG_STALE_MS });
    return config?.page_context === true ? page : null;
  } catch {
    return null;
  }
}
