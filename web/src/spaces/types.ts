/**
 * The block contract for spaces (ADR 0009, plan step 1.1).
 *
 * The server's `src/nexus/domain/blocks.py` owns the catalogue. This file repeats what the page
 * needs of it (names, versions, the question each block answers, the item kinds it takes, its
 * limits, its fallback and status) and `types.test.ts` checks every one of them against
 * `tests/unit/fixtures/blocks_contract.json`, which the server's tests check too, so the two sides
 * cannot drift. The model-facing text (descriptions, "when not to use") stays on the server.
 *
 * Money is never worked out here. A block component receives finished data: every figure arrives
 * as text to show beside the raw number to draw with (see `Figure`), and shares and positions are
 * already ratios. A component never adds, converts or formats money, and never calls the API: a
 * change goes up through a named `BlockAction`.
 */

// --- names ---------------------------------------------------------------------------------

export const LOOKS = ["track", "party"] as const;
export type Look = (typeof LOOKS)[number];

export const ITEM_KINDS = ["measure", "result", "task", "person", "cost", "note"] as const;
export type ItemKind = (typeof ITEM_KINDS)[number];

export const BLOCK_NAMES = ["race", "trend", "fill", "table", "layers", "flags", "list", "notes"] as const;
export type BlockName = (typeof BLOCK_NAMES)[number];

export const BLOCK_STATUSES = ["trial", "live", "retired"] as const;
export type BlockStatus = (typeof BLOCK_STATUSES)[number];

/** A fact about the data a block cannot be drawn without; unmet, its fallback is used. */
export type Need = "timed_distance_target" | "counting_target" | "dated_task";

/** What happens past a limit: another block takes over, the block draws a reduced form itself, or
 * (list and notes) it shows the first few and a "See all" control. */
export type Beyond = "fall_back" | "reshape" | "see_all";

/** How a block's `items` are read. A collection block with no ids shows every item of its kinds,
 * now and later (the normal choice) and ids narrow it; a one-measure block (race, trend, fill)
 * names exactly one measure, and that measure's results come along on their own. */
export type Reference = "collection" | "one_measure";

export type Limits = {
  /** The most items of the kinds the block takes; null for no count limit. */
  maxItems: number | null;
  /** The largest count a measure may count up to; null for none. */
  maxUnits: number | null;
  beyond: Beyond;
  needs: readonly Need[];
};

export type BlockSpec = {
  name: BlockName;
  version: number;
  /** The question it answers, in the user's words. */
  question: string;
  kinds: readonly ItemKind[];
  reference: Reference;
  limits: Limits;
  /** The block that takes over when the data passes a limit; null for list and notes. */
  fallback: BlockName | null;
  status: BlockStatus;
};

export const LAYOUT_LIMITS = { maxBlocks: 8, maxHeading: 40, maxBlockItems: 200 } as const;

const NONE = { maxItems: null, maxUnits: null, needs: [] } as const;

export const BLOCKS = {
  race: {
    name: "race",
    version: 1,
    question: "How far am I from my target?",
    kinds: ["measure", "result"],
    reference: "one_measure",
    limits: { ...NONE, beyond: "fall_back", needs: ["timed_distance_target"] },
    fallback: "trend",
    status: "trial",
  },
  trend: {
    name: "trend",
    version: 1,
    question: "Am I improving?",
    kinds: ["measure", "result"],
    reference: "one_measure",
    limits: { ...NONE, beyond: "fall_back" },
    fallback: "list",
    status: "trial",
  },
  fill: {
    name: "fill",
    version: 1,
    question: "How many more to go?",
    kinds: ["measure", "result"],
    reference: "one_measure",
    limits: { ...NONE, maxUnits: 60, beyond: "reshape", needs: ["counting_target"] },
    fallback: "list",
    status: "trial",
  },
  table: {
    name: "table",
    version: 1,
    question: "Who's in?",
    kinds: ["person"],
    reference: "collection",
    limits: { ...NONE, maxItems: 24, beyond: "fall_back" },
    fallback: "list",
    status: "trial",
  },
  layers: {
    name: "layers",
    version: 1,
    question: "Where is the money going?",
    kinds: ["cost"],
    reference: "collection",
    limits: { ...NONE, maxItems: 10, beyond: "reshape" },
    fallback: "list",
    status: "trial",
  },
  flags: {
    name: "flags",
    version: 1,
    question: "What's next, and when?",
    kinds: ["task"],
    reference: "collection",
    limits: { ...NONE, maxItems: 12, beyond: "fall_back", needs: ["dated_task"] },
    fallback: "list",
    status: "trial",
  },
  list: {
    name: "list",
    version: 1,
    question: "What is there, in full?",
    kinds: ["measure", "result", "task", "person", "cost", "note"],
    reference: "collection",
    limits: { ...NONE, beyond: "see_all" },
    fallback: null,
    status: "trial",
  },
  notes: {
    name: "notes",
    version: 1,
    question: "What did I write down?",
    kinds: ["note"],
    reference: "collection",
    limits: { ...NONE, beyond: "see_all" },
    fallback: null,
    status: "trial",
  },
} as const satisfies Record<BlockName, BlockSpec>;

/** The block, then each fallback in turn; every chain ends at list or notes. */
export function fallbackChain(name: BlockName): BlockName[] {
  const chain: BlockName[] = [name];
  for (let next = BLOCKS[name].fallback; next !== null; next = BLOCKS[next].fallback) {
    if (chain.includes(next)) throw new Error(`fallback loop at ${next}`);
    chain.push(next);
  }
  return chain;
}

// --- the layout ----------------------------------------------------------------------------

/** One block in a space's layout as the server stores and sends it: which block, which version,
 * which of the space's items it shows and a short heading. Nothing else.
 *
 * `items` are ids of the space's own items. For race, trend and fill it is exactly one measure id
 * (its results come along on their own; never list them). For every other block, empty means every
 * item of the kinds the block takes, now and later, and ids narrow it. `kinds` is for list only: with
 * `items` empty, it narrows "everything" to those kinds. */
export type LayoutBlock = {
  block: BlockName;
  version: number;
  items: string[];
  kinds?: ItemKind[];
  heading: string;
};

export type Layout = { blocks: LayoutBlock[] };

// --- finished data, one shape per block ----------------------------------------------------

/** A number as the page shows it and as a shape needs it. `text` is formatted by the server (a
 * money amount with its currency, a time "24:10", "12 of 20") and is what is read out and written
 * on the page; `value` is the raw number (money in whole currency units, a time in seconds) used
 * only to place a mark or size a shape. A component never formats or derives either. */
export type Figure = { text: string; value: number };

/** Something the user can do to a block. A block hands one up and never calls the API itself. */
export type BlockAction =
  | { name: "open_item"; itemId: string }
  | { name: "toggle_task"; itemId: string; done: boolean }
  /** Opens the page's form for a new result of this measure. */
  | { name: "log_result"; itemId: string }
  /** Adds a result of 1 for this measure, today, with no sheet (Fill's "+1"; a count that adds up only). */
  | { name: "quick_add"; itemId: string };

/** Race: how far from my target? One timed measure along a course to a finish line. */
export type RaceData = {
  /** The measure's item id, for logging a result. */
  itemId: string;
  /** The measure's name, e.g. "5 km time". */
  measure: string;
  /** The course: its length as text ("5 km"). */
  distance: string;
  /** The course in metres (5000 for "5 km"), to scale the track and count its laps. */
  distanceMetres: number;
  /** The target time, at the finish line. */
  target: Figure;
  /** The start of the course: the first result recorded, or null when there is none yet. */
  start: Figure | null;
  /** The best result so far, or null when there is none yet. */
  best: Figure | null;
  /** How far the best result is from the target, in words ("1:12 to go"); null when none or met. */
  gap: string | null;
  /** How many metres the best result is short of the line when the target runner crosses it: positive when
   * behind, negative when ahead, 0 when level; null with no result. Worked out on the server from the two times. */
  gapMetres: number | null;
  /** The same as finished text, without a sign ("588 m", "3.8 km"); null with no result or when level. */
  gapDistance: string | null;
  /** How far ahead of the target the best result is, in words ("0:29 ahead"); null unless ahead. */
  ahead: string | null;
  /** How far along the course the marker is, 0 to 1 (0 with no result, 1 at or past the target). */
  progress: number;
  /** Every result along the course, oldest first. */
  marks: { itemId: string; label: string; time: Figure; at: number }[];
};

/** Trend: am I improving? A measure's results over time. */
export type TrendData = {
  /** The measure's item id, for logging a result. */
  itemId: string;
  measure: string;
  /** The unit as text ("kg", "min"), for the axis. */
  unit: string;
  /** Results oldest first, each with the date it was recorded as text and as an ISO date. */
  points: { itemId: string; date: string; dateText: string; value: Figure }[];
  /** The target, drawn as a reference line, or null when there is none. */
  target: Figure | null;
  /** How the line moved from the first result to the latest. It says nothing of better or worse. */
  direction: "up" | "down" | "flat" | null;
  /** The change from the first result to the latest, in words ("down 2.4 kg"); null for one result. */
  change: string | null;
  /** True where a smaller number is better (a time, a weight to lose), false where a larger one is, null when
   * the measure does not say. Comes from the user's measure, never guessed. */
  lowerIsBetter: boolean | null;
  /** Numbers-free: the body's figures are left out. `points` is empty, `target` null, `change` only a direction in
   * words, and the block says how many check-ins there are (`checkIns`) and whether a target is set. */
  hidden?: boolean;
  checkIns?: number;
  targetSet?: boolean;
};

/** Fill: how many more to go? A whole number counting up to a target. */
export type FillData = {
  /** The measure's item id, for logging a result. */
  itemId: string;
  measure: string;
  done: Figure;
  total: Figure;
  remaining: Figure;
  /** Marks up to `BLOCKS.fill.limits.maxUnits` (60), a bar beyond it. */
  shape: "marks" | "bar";
  /** done / total, 0 to 1, capped at 1. */
  fraction: number;
  /** True when results add to a running total (books read, money put aside); false when each result
   * stands alone and `done` is the best one (push-ups in one go). The words must not suggest a sum
   * when it is false. */
  addsUp: boolean;
  /** Numbers-free: only the bar (`fraction`) is real; the three figures are empty text. */
  hidden?: boolean;
};

export type PersonStatus = "in" | "maybe" | "out" | "waiting";

/** Table: who's in? */
export type TableData = {
  rows: { itemId: string; name: string; status: PersonStatus; statusText: string; note: string | null }[];
  /** How many people have each status, in the order to show them. */
  tally: { status: PersonStatus; text: string; count: number }[];
  /** The headline, e.g. "9 in". */
  headline: Figure;
};

/** Layers: where is the money going? Costs stacked by share, largest first. A planned cost and the payments made
 * towards it are one layer, sized by what it counts for: the plan until more is paid, then what was paid. */
export type LayersData = {
  /** At most ten: past ten costs, the largest nine and one "Other" that names all the rest. */
  layers: {
    /** The cost's item ids; one for a single cost (a plan's payments are not listed), several for "Other". */
    itemIds: string[];
    label: string;
    /** What it counts for. */
    amount: Figure;
    /** Its share of the total, 0 to 1, already worked out. */
    share: number;
    /** True when nothing is left to pay of it: a cost linked to the ledger, or a plan paid in full. */
    spent: boolean;
    /** What of it is paid and what is still to pay. */
    paid: Figure;
    toPay: Figure;
    /** paid / amount, 0 to 1: how much of the layer is drawn filled. 0 for a cost only planned. */
    paidShare: number;
    /** Finished words for a plan that has payments ("100.00 SGD paid, 200.00 SGD to pay", "paid in full"); null
     * for any other cost, which the page words as Spent or Planned. */
    words: string | null;
  }[];
  /** What the layers count for together: the committed total. */
  total: Figure;
  /** Of the total, what is paid and what is still to pay. */
  paid: Figure;
  toPay: Figure;
  /** The space's budget (a field of the space, not an item), or null when it has none. */
  budget: Figure | null;
  /** What is left of the budget, or null with no budget. */
  left: Figure | null;
  /** True when the total is past the budget; `left` then reads as the amount over. */
  over: boolean;
  /** Costs left out of the figures: their transaction was removed, or they are in another currency.
   * `reason` is finished words ("removed from your ledger", "in EUR, not SGD"). */
  unavailable: { itemId: string; label: string; reason: string }[];
};

/** One planned cost and what was paid towards it, for its sheet. Only a plan that has payments has one. */
export type PlanPay = {
  /** What was planned, and what it counts for now (more when more was paid, what was paid when settled). */
  planned: Figure;
  counts: Figure;
  paid: Figure;
  toPay: Figure;
  /** "100.00 SGD paid, 200.00 SGD to pay" or "paid in full". */
  words: string | null;
  /** The payments that count, oldest first. `dateText` is when the money went out. */
  payments: { itemId: string; label: string; dateText: string | null; amount: Figure }[];
  /** Payments left out of the figures: their transaction was removed, or they are in another currency. */
  unavailable: { itemId: string; label: string; reason: string }[];
};

/** Flags: what's next, and when? Dated tasks along a line in date order. */
export type FlagsData = {
  flags: {
    itemId: string;
    label: string;
    /** ISO date. */
    date: string;
    dateText: string;
    /** "Today", "in 3 days", "2 days ago" as the server worked it out. */
    whenText: string;
    state: "done" | "overdue" | "today" | "ahead";
    /** Where on the line, 0 to 1, already placed by date. */
    at: number;
  }[];
  /** Where today sits on the line, 0 to 1, or null when today is off either end. */
  todayAt: number | null;
  /** Tasks with no date, in the order they were added, so they never vanish from the block. */
  undated: { itemId: string; label: string; done: boolean }[];
};

/** List: plain rows for any kind of item, and where blocks fall back to. */
export type ListData = {
  rows: {
    itemId: string;
    kind: ItemKind;
    title: string;
    /** A second line (a date, a person's status, a result's measure), or null. */
    detail: string | null;
    /** The row's figure, or null. */
    figure: Figure | null;
    /** A done mark for tasks; null for items that are not tasks. */
    done: boolean | null;
  }[];
  /** How many rows show before "See all". */
  visible: number;
};

/** Notes: free text, newest first. */
export type NotesData = {
  notes: { itemId: string; text: string; dateText: string | null }[];
  /** How many notes show before "See all". */
  visible: number;
};

export type BlockDataByName = {
  race: RaceData;
  trend: TrendData;
  fill: FillData;
  table: TableData;
  layers: LayersData;
  flags: FlagsData;
  list: ListData;
  notes: NotesData;
};

/** What the page hands one block component: the block as the server finished it. */
export type RenderedBlock<N extends BlockName = BlockName> = {
  [K in N]: {
    block: K;
    version: number;
    heading: string;
    /** The ids of the space's items it shows. */
    itemIds: string[];
    /** The block the layout asked for, when the server drew this one in its place because the data
     * passed the requested block's limit; null when it is the block that was asked for. */
    fellBackFrom: BlockName | null;
    data: BlockDataByName[K];
  };
}[N];

/** The props of a block component. It draws `data` and hands changes up with `onAction`. */
export type BlockProps<N extends BlockName> = {
  look: Look;
  heading: string;
  data: BlockDataByName[N];
  onAction?: (action: BlockAction) => void;
};
