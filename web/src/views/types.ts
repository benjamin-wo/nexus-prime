import type { Money } from "../api";

/** A view Prime shows as a card: what the stream frame or a stored reply line carries. The caption and the
 * summary are only on a live frame; a stored ref has just the kind, the params and the focus. */
export type CardView = {
  kind: string;
  params: Record<string, unknown>;
  focus: boolean;
  caption?: string;
  summary?: Record<string, unknown> | null;
  view_id?: string;
};

// The figures `GET /api/views/{kind}` sends for each kind (views_api.py); money is as the web API sends it.
export type OutlookFigures = {
  status: string;
  received: Money | null;
  spent: Money | null;
  overall: Money | null;
  headroom: Money | null;
  shortfall: Money | null;
};
/** One entry Prime logged. `days_ago` is 0 for today; `undone` once it has been removed. */
export type EntryFigures = {
  id: string;
  merchant: string | null;
  note: string | null;
  category: string | null;
  amount: Money | null;
  direction: "in" | "out" | "move";
  date: string;
  days_ago: number;
  split?: { people: string[]; owed: { name: string; share: Money | null }[] } | null;
  undone: boolean;
  undoable: boolean;
};
export type BudgetsFigures = {
  count: number;
  over: number;
  // `left` is negative when the budget is over; an older server sends none.
  budgets: { name: string; spent: Money | null; limit: Money | null; left?: Money | null; percent: number }[];
};
export type SpendingFigures = { spent: Money | null; count: number; categories: { name: string; total: Money | null }[] };
export type TripFigures = {
  budget: Money | null;
  spent: Money | null;
  left: Money | null;
  percent: number | null;
  to_spend: Money | null;
};
export type TripPlanFigures = {
  destination: string;
  start: string | null;
  end: string | null;
  days: number;
  planned: number;
  todos_open: number;
  /** Up to 3 days, each with up to 4 items the server has already formatted ("10:00 teamLab"). */
  next: { day: string; items: string[] }[];
  /** The sharer's display name when someone else shared the trip. */
  shared_by: string | null;
};
export type PortfolioFigures = {
  holdings: number;
  value: Money | null;
  cost: Money | null;
  gain: Money | null;
  day_change: Money | null;
  as_of: string | null;
  /** The holdings that moved most in the last session, biggest first; `change_pct` is signed ("-8.23"). An older server sends none. */
  movers?: { symbol: string; change_pct: string; price: Money | null }[];
};
export type WorkoutFigures = {
  state: "suggested" | "open" | "planned" | "rest";
  focus?: string | null;
  routine?: string | null;
  exercises?: number | null;
  minutes?: number | null;
  started_at?: string | null;
};
export type TodayFigures = {
  day: string;
  meals: number;
  kcal?: string | null;
  protein_g?: string | null;
  kcal_target?: string | null;
  /** Some of it is the AI's estimate. */
  estimated?: boolean;
  workout?: WorkoutFigures | null;
};
export type WeightFigures = {
  hidden: boolean;
  trend_words: string;
  trend_kg?: string | null;
  kg_a_week?: string | null;
  weigh_ins?: number | null;
};
export type RecordsFigures = {
  records: { exercise: string; heaviest_kg: string | null; e1rm_kg: string | null; sessions: number }[];
};

export type ViewAnswer = { view_id: string; kind: string; params: Record<string, unknown>; caption: string; summary: unknown };
