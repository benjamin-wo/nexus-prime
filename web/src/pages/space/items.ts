import type { SpaceItemJson, UnitKind } from "../../api/spaces";
import type { ItemKind, ListData, PersonStatus, RenderedBlock } from "../../spaces/types";

/**
 * What the space page needs to know about items, as plain functions: how a time, count or amount is typed and
 * shown, which kinds a space uses, and the plain list a block is swapped for when it will not fit. Nothing here
 * works out money: figures arrive from the server as text, and a typed amount is only checked and passed on.
 */

export type Measure = Extract<SpaceItemJson["data"], { kind: "measure" }>;

export const KIND_WORDS: Record<ItemKind, { title: string; caption: string }> = {
  measure: { title: "A measure", caption: "A number to track, with a target if you have one." },
  result: { title: "A result", caption: "A time, count or amount for one of your measures." },
  task: { title: "A task", caption: "Something to do, with a date if it has one." },
  person: { title: "A person", caption: "Who is coming, their reply and a note." },
  cost: { title: "A cost", caption: "An amount you plan to spend." },
  note: { title: "A note", caption: "Anything you want to remember." },
};

export const UNIT_WORDS: Record<UnitKind, string> = {
  distance_time: "A time over a distance",
  count: "A count",
  amount: "An amount of money",
  number: "A number",
};

export const STATUS_WORDS: Record<PersonStatus, string> = { in: "In", maybe: "Maybe", out: "Out", waiting: "Waiting" };

/** The kinds this space already has items of, in the order the add menu offers them, then the rest. A result
 * needs a measure to belong to, so it is offered only when the space has one. */
export function kindsToOffer(items: SpaceItemJson[]): { used: ItemKind[]; rest: ItemKind[] } {
  const order: ItemKind[] = ["result", "task", "person", "cost", "note", "measure"];
  const has = new Set(items.map((i) => i.kind));
  // A measure is something to log results against, so a space with one is a space that takes results.
  if (has.has("measure")) has.add("result");
  const offered = order.filter((k) => k !== "result" || has.has("measure"));
  return { used: offered.filter((k) => has.has(k)), rest: offered.filter((k) => !has.has(k)) };
}

// --- times, counts and amounts -----------------------------------------------------------------

/** "24:10" or "1:02:03" as seconds; null when it is not a time. Seconds are 00 to 59 and the time is above zero. */
export function parseTime(text: string): number | null {
  const parts = text.trim().split(":");
  if (parts.length < 2 || parts.length > 3 || !parts.every((p) => /^\d{1,3}$/.test(p))) return null;
  const nums = parts.map(Number);
  const secs = nums[nums.length - 1];
  const mins = nums[nums.length - 2];
  const hours = nums.length === 3 ? nums[0] : 0;
  if (secs > 59 || (nums.length === 3 && mins > 59)) return null;
  const total = hours * 3600 + mins * 60 + secs;
  return total > 0 && total <= 360_000 ? total : null;
}

/** Seconds as "24:10", or "1:02:03" from an hour up. The server sends them as text ("1450.0000"). */
export function formatTime(seconds: number | string): string {
  const total = Math.round(Number(seconds));
  if (!Number.isFinite(total) || total < 0) return String(seconds);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const two = (n: number) => String(n).padStart(2, "0");
  return h > 0 ? `${h}:${two(m)}:${two(s)}` : `${m}:${two(s)}`;
}

/** A whole number, 0 or more, as text; null when it is not one. */
export function parseCount(text: string): string | null {
  const t = text.trim();
  return /^\d{1,9}$/.test(t) ? String(Number(t)) : null;
}

/** A number or an amount typed with a point (a comma for thousands is allowed), up to four decimals. Returned as text
 * the server reads exactly; null when it is not one. */
export function parseNumber(text: string, { negative = false }: { negative?: boolean } = {}): string | null {
  const t = text.trim().replace(/,/g, "");
  const pattern = negative ? /^-?\d{1,11}(\.\d{1,4})?$/ : /^\d{1,11}(\.\d{1,4})?$/;
  return pattern.test(t) ? t : null;
}

/** Kilometres typed as "2.4" as whole metres (2400); null when it is not a distance. */
export function parseKm(text: string): number | null {
  const t = text.trim().replace(/,/g, "");
  if (!/^\d{1,4}(\.\d{1,3})?$/.test(t)) return null;
  const metres = Math.round(Number(t) * 1000);
  return metres > 0 && metres <= 1_000_000 ? metres : null;
}

/** "2.4 km" from 2400. */
export function formatKm(metres: number): string {
  const km = metres / 1000;
  return `${Number.isInteger(km) ? km : Number(km.toFixed(3))} km`;
}

/** "42.5" from "42.5000", "12" from "12.0000": the digits a person typed, without the padding the server keeps. */
export function plainNumber(value: string): string {
  if (/e/i.test(value) && Number.isFinite(Number(value))) return String(Number(value)); // "5E+1"
  return /\./.test(value) ? value.replace(/0+$/, "").replace(/\.$/, "") : value;
}

/** Whether a measure's figures are seconds, read and typed as a clock: a time over a distance, or a number counted in
 * seconds (a run whose distance nobody gave, a plank). The server's rule is `MeasureData.is_time`. */
export function isTime(measure: Pick<Measure, "unit" | "unit_label">): boolean {
  if (measure.unit === "distance_time") return true;
  return measure.unit === "number" && /^(s|secs?|seconds?)$/i.test(measure.unit_label ?? "");
}

/** A result's value as the person reads it, by the unit of its measure. */
export function valueText(measure: Measure, value: string): string {
  if (isTime(measure)) return formatTime(value);
  const plain = plainNumber(value);
  if (measure.unit === "amount") return `${measure.currency ?? ""} ${plain}`.trim();
  if (measure.unit === "number" && measure.unit_label) return `${plain} ${measure.unit_label}`;
  return plain;
}

/** What the one field of a result form is called, and a hint for it, by the unit of its measure. */
export function resultField(measure: Measure): { label: string; hint: string; inputMode: "numeric" | "decimal" | "text" } {
  if (isTime(measure)) return { label: "Time", hint: "Minutes and seconds, like 24:10", inputMode: "text" };
  switch (measure.unit) {
    case "count":
      return { label: "How many", hint: "A whole number", inputMode: "numeric" };
    case "amount":
      return { label: `Amount${measure.currency ? ` (${measure.currency})` : ""}`, hint: "A number, like 12.50", inputMode: "decimal" };
    default:
      return { label: measure.unit_label ? `Value (${measure.unit_label})` : "Value", hint: "A number, like 72.4", inputMode: "decimal" };
  }
}

/** A typed result for a measure as the server wants it (seconds as text, a whole count, an amount), or the sentence
 * that says what to fix. */
export function readResult(measure: Measure, text: string): { value: string } | { error: string } {
  if (isTime(measure)) {
    const seconds = parseTime(text);
    return seconds === null ? { error: "Type a time like 24:10, minutes then seconds." } : { value: String(seconds) };
  }
  if (measure.unit === "count") {
    const n = parseCount(text);
    return n === null ? { error: "Type a whole number, like 36." } : { value: n };
  }
  const n = parseNumber(text, { negative: measure.unit === "number" });
  return n === null ? { error: "Type a number, like 12.5." } : { value: n };
}

/** The target of a measure as it is typed, to start an edit form from. */
export function targetText(measure: Measure): string {
  if (measure.target === null) return "";
  return isTime(measure) ? formatTime(measure.target) : plainNumber(measure.target);
}

/** Adds decimal-text amounts (up to four places, as the server sends them) without float error: a whole count
 * or a sum of money, each kept as a fixed-point integer until the end. */
function sumDecimal(values: string[]): string {
  let total = 0n;
  for (const raw of values) {
    const t = raw.trim();
    const negative = t.startsWith("-");
    const [whole, frac = ""] = (negative ? t.slice(1) : t).split(".");
    const scaled = BigInt(whole || "0") * 10000n + BigInt((frac + "0000").slice(0, 4));
    total += negative ? -scaled : scaled;
  }
  const negative = total < 0n;
  const abs = negative ? -total : total;
  return `${negative ? "-" : ""}${abs / 10000n}.${String(abs % 10000n).padStart(4, "0")}`;
}

/** What to show while logging a new result for a measure: the one just before it and, by the measure's own rule,
 * either the best so far (by its direction) or the running total (results that add up); for a number with no set
 * direction, only the last; nothing at all with no results yet. */
export function loggingSummary(measure: Measure, results: { value: string; on: string }[]): string | null {
  if (results.length === 0) return null;
  const sorted = [...results].sort((a, b) => b.on.localeCompare(a.on));
  const last = `Last ${valueText(measure, sorted[0].value)}, ${weekdayDate(sorted[0].on)}`;
  if (measure.adds_up) return `${last} · Total ${valueText(measure, plainNumber(sumDecimal(sorted.map((r) => r.value))))}`;
  if (measure.better) {
    const nums = sorted.map((r) => Number(r.value));
    const best = measure.better === "lower" ? Math.min(...nums) : Math.max(...nums);
    return `${last} · Best ${valueText(measure, String(best))}`;
  }
  return last;
}

// --- labels --------------------------------------------------------------------------------------

/** The name a person knows an item by, for the toast and the list. */
export function labelOf(item: SpaceItemJson, items: SpaceItemJson[]): string {
  const d = item.data;
  switch (d.kind) {
    case "measure":
    case "cost":
      return d.label;
    case "task":
      return d.title;
    case "person":
      return d.name;
    case "note":
      return d.text.length > 60 ? `${d.text.slice(0, 57)}…` : d.text;
    case "result": {
      const measure = items.find((i) => i.id === d.measure_id);
      return measure && measure.data.kind === "measure" ? measure.data.label : "Result";
    }
  }
}

/** What to add to "Added Tom." when none of the page's blocks shows what was just added (the server puts the block
 * for it on the page, but a page already holds as many blocks as it can): saved, and said plainly not to be seen. */
export function unseenNote(changed: string[], blocks: RenderedBlock[]): string {
  const seen = new Set(blocks.flatMap((b) => b.itemIds));
  return changed.length > 0 && changed.every((id) => !seen.has(id))
    ? " It is saved, but nothing on this page shows it: the page has no room for another block."
    : "";
}

const SHORT_DATE = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
/** "29 Dec" from "2026-12-29". */
export function shortDate(iso: string): string {
  const [y, m, d] = iso.split("-").map(Number);
  return Number.isFinite(y) ? SHORT_DATE.format(new Date(Date.UTC(y, m - 1, d))) : iso;
}

const WEEKDAY_DATE = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });
/** "Tue 5 Jan" from "2027-01-05": with the weekday, for a result just logged. */
export function weekdayDate(iso: string): string {
  const [y, m, d] = iso.split("-").map(Number);
  return Number.isFinite(y) ? WEEKDAY_DATE.format(new Date(Date.UTC(y, m - 1, d))) : iso;
}

/** The goal date as the line under a space's title: "2 February", with the year when it is not this one. How far off
 * it is stands beside it as the countdown, so it is not said twice. */
export function goalLine(goal: string | null, today: string): string | null {
  if (!goal) return null;
  const year = goal.slice(0, 4) === today.slice(0, 4) ? undefined : "numeric";
  const text = new Date(`${goal}T00:00:00Z`);
  return Number.isNaN(text.getTime()) ? null : text.toLocaleDateString("en-GB", { day: "numeric", month: "long", year, timeZone: "UTC" });
}

/** The plain list a block is swapped for when it will not fit its container: the items it shows, by their labels
 * (a measure also brings its results along, newest first, since those are what its picture drew). Built here from the
 * space's own items, so it needs no new request. */
export function fallbackBlock(block: RenderedBlock, items: SpaceItemJson[]): RenderedBlock<"list"> {
  const wanted = new Set(block.itemIds);
  const chosen = items.filter((i) => wanted.has(i.id));
  const measures = new Set(chosen.filter((i) => i.kind === "measure").map((i) => i.id));
  const results = items
    .filter((i) => i.data.kind === "result" && measures.has(i.data.measure_id) && !wanted.has(i.id))
    .sort((a, b) => (a.data.kind === "result" && b.data.kind === "result" ? b.data.on.localeCompare(a.data.on) : 0));
  const rows: ListData["rows"] = [...chosen, ...results].map((item) => {
    const d = item.data;
    const measure = d.kind === "result" ? items.find((i) => i.id === d.measure_id) : undefined;
    const unit = measure && measure.data.kind === "measure" ? measure.data : null;
    const text = d.kind === "result" && unit ? (d.value === null ? "Check-in" : valueText(unit, d.value)) : null;
    const target = d.kind === "measure" && d.target !== null ? `Target ${valueText(d, d.target)}` : d.kind === "measure" && d.hidden ? "Target hidden" : null;
    return {
      itemId: item.id,
      kind: item.kind,
      title: labelOf(item, items),
      detail: target ?? (d.kind === "result" ? shortDate(d.on) : d.kind === "task" && d.due ? shortDate(d.due) : d.kind === "person" ? STATUS_WORDS[d.status] : null),
      figure: text === null || (d.kind === "result" && d.value === null) ? null : { text, value: Number(d.kind === "result" ? d.value : 0) },
      done: d.kind === "task" ? d.done : null,
    };
  });
  return {
    block: "list",
    version: 1,
    heading: block.heading,
    itemIds: rows.map((r) => r.itemId),
    fellBackFrom: block.block,
    data: { rows, visible: 8 },
  };
}
