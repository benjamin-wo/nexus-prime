// The views the server shows beside a chat turn (SSE event `view.show`). The wire contract is fixed by
// docs/adr/0002-spoken-canvas.md (decision 9); this file reads it defensively: anything that is not
// exactly a known view at a known version is dropped, never half-shown.

export const VIEW_VERSION = 1;

/** The live views. The server's catalog has planned ones too, but never sends them. */
export const KNOWN_VIEWS = ["finance.month_outlook", "finance.budgets", "finance.transactions", "travel.trip_budget"] as const;

export type ViewKind = (typeof KNOWN_VIEWS)[number];

/** What each view's `params` hold. `month` is "YYYY-MM"; transactions is a filter of string values
 * (a flag the server sends as `true` reads here as "true", as it would in an address). */
export type ViewParams = {
  "finance.month_outlook": { month: string };
  "finance.budgets": { month: string };
  "finance.transactions": Record<string, string>;
  "travel.trip_budget": { trip_id: string | number };
};

/** Headline figures the server worked out in code (money as `{amount, currency}`), or null. */
export type ViewSummary = Record<string, unknown> | null;

type ViewEventBase = {
  /** Stable per slot: "finance.month_outlook", "finance.budgets", "finance.transactions" or "travel.trip_budget:<id>". */
  view_id: string;
  version: typeof VIEW_VERSION;
  /** Whether Prime meant this as the main thing on screen (always true for now). */
  focus: boolean;
  /** What the person asked about, in plain words ("Opened because you asked about ..."). */
  topic: string;
  /** ISO time the figures are as of. */
  as_of: string;
  summary: ViewSummary;
  /** The chat message that caused the view. */
  message_id: string;
};

export type ViewEvent = { [K in ViewKind]: ViewEventBase & { view: K; params: ViewParams[K] } }[ViewKind];

const isRecord = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);

const MONTH = /^\d{4}-(0[1-9]|1[0-2])$/;

function parseParams(view: ViewKind, params: Record<string, unknown>): ViewParams[ViewKind] | null {
  switch (view) {
    case "finance.month_outlook":
    case "finance.budgets":
      return typeof params.month === "string" && MONTH.test(params.month) ? { month: params.month } : null;
    case "finance.transactions": {
      const filter: Record<string, string> = {};
      for (const [key, value] of Object.entries(params)) {
        if (typeof value === "string") filter[key] = value;
        else if (typeof value === "boolean") filter[key] = String(value);
        else return null;
      }
      return filter;
    }
    case "travel.trip_budget": {
      const id = params.trip_id;
      return (typeof id === "string" && id !== "") || (typeof id === "number" && Number.isFinite(id)) ? { trip_id: id } : null;
    }
  }
}

/** The event if `raw` is a well-formed `view.show` payload of a known view and version; else null. */
export function parseViewEvent(raw: unknown): ViewEvent | null {
  if (!isRecord(raw)) return null;
  const { view_id, view, version, params, focus, topic, as_of, summary, message_id } = raw;
  if (version !== VIEW_VERSION) return null;
  if (typeof view !== "string" || !(KNOWN_VIEWS as readonly string[]).includes(view)) return null;
  if (typeof view_id !== "string" || view_id === "") return null;
  if (typeof topic !== "string" || typeof message_id !== "string") return null;
  if (typeof as_of !== "string" || Number.isNaN(Date.parse(as_of))) return null;
  if (!isRecord(params)) return null;
  // A view that can't say whether it is the focus is still worth showing; a summary that isn't an
  // object is dropped rather than trusted.
  const parsed = parseParams(view as ViewKind, params);
  if (!parsed) return null;
  return {
    view_id,
    view,
    version: VIEW_VERSION,
    params: parsed,
    focus: typeof focus === "boolean" ? focus : true,
    topic,
    as_of,
    summary: isRecord(summary) ? summary : null,
    message_id,
  } as ViewEvent;
}
