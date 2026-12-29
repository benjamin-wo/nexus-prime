import { examples as fill } from "../blocks/fill.examples";
import { examples as flags } from "../blocks/flags.examples";
import { examples as layers } from "../blocks/layers.examples";
import { examples as list } from "../blocks/list.examples";
import { examples as notes } from "../blocks/notes.examples";
import { examples as race } from "../blocks/race.examples";
import { examples as table } from "../blocks/table.examples";
import { examples as trend } from "../blocks/trend.examples";
import type { BlockName, FillData, FlagsData, LayersData, ListData, NotesData, PersonStatus, RaceData, TableData, TrendData } from "../types";

/**
 * Changes for the block lab to play (`?block=fill&step=reached`): each block drawn in a before state, then a button (or
 * `window.labStep()`) hands it the after state, as the page does when someone logs a result or ticks a task. The data is
 * invented, derived from the block's own examples, and shaped the way the server would send it: figures are text, shares
 * are ratios, and nothing here is a figure a block would have to work out.
 *
 * `reached` steps cross a target, so they are the ones that show the one burst of celebration.
 */
export type Step = { name: string; what: string; before: unknown; after: unknown };

const pick = <T extends { name: string }>(all: T[], name: string): T => {
  const found = all.find((e) => e.name === name);
  if (!found) throw new Error(`no example ${name}`);
  return found;
};

const mmss = (s: number) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;

// --- race: a better result moves the runner along the track ------------------------------------------------------
function raceAt(base: RaceData, best: number, label: string): RaceData {
  const metres = Math.round(base.distanceMetres * (1 - base.target.value / best));
  const reached = best <= base.target.value;
  return {
    ...base,
    best: { text: mmss(best), value: best },
    gap: reached ? null : `${mmss(best - base.target.value)} to go`,
    ahead: reached ? `${mmss(base.target.value - best)} ahead` : null,
    gapMetres: metres,
    gapDistance: metres === 0 ? null : `${Math.abs(metres)} m`,
    progress: reached ? 1 : Math.min(0.99, (base.start!.value - best) / (base.start!.value - base.target.value)),
    marks: [...base.marks, { itemId: `r-${best}`, label, time: { text: mmss(best), value: best }, at: reached ? 1 : 0.7 }],
  };
}
const raceTypical = pick(race, "typical").data;
const raceNearly: RaceData = raceAt(raceTypical, 1452, "10 Nov"); // 12 s off the target

// --- trend -----------------------------------------------------------------------------------------------------
const trendTypical = pick(trend, "typical").data;
const trendReached = pick(trend, "reached").data;

// --- fill ------------------------------------------------------------------------------------------------------
function fillAt(base: FillData, done: number): FillData {
  const total = base.total.value;
  return {
    ...base,
    done: { text: String(done), value: done },
    remaining: { text: String(Math.max(0, total - done)), value: Math.max(0, total - done) },
    fraction: Math.min(1, done / total),
  };
}
const fillTypical = pick(fill, "typical").data;

// --- layers ----------------------------------------------------------------------------------------------------
const dollars = (n: number) => `$${n.toLocaleString("en-US")}`;
function layersWith(base: LayersData, id: string, value: number): LayersData {
  const was = base.layers.reduce((n, l) => n + l.amount.value, 0);
  const total = was - (base.layers.find((l) => l.itemIds[0] === id)?.amount.value ?? 0) + value;
  const budget = base.budget?.value ?? 0;
  const left = budget - total;
  return {
    ...base,
    layers: base.layers.map((l) => {
      const v = l.itemIds[0] === id ? value : l.amount.value;
      return { ...l, amount: { text: dollars(v), value: v }, share: v / total };
    }),
    total: { text: dollars(total), value: total },
    left: base.budget ? { text: dollars(Math.abs(left)), value: Math.abs(left) } : null,
    over: base.budget ? left < 0 : false,
  };
}
const layersTypical = pick(layers, "typical").data;

// --- flags -----------------------------------------------------------------------------------------------------
const flagsTypical = pick(flags, "typical").data;
const withFlag = (d: FlagsData, id: string, patch: Partial<FlagsData["flags"][number]>): FlagsData => ({
  ...d,
  flags: d.flags.map((f) => (f.itemId === id ? { ...f, ...patch } : f)),
});
function flagsMoved(d: FlagsData): FlagsData {
  // "Make a playlist" is brought forward past "Buy balloons"
  const [a, b, c, e, f] = d.flags;
  return { ...d, flags: [a, b, c, { ...f, date: "2027-03-11", dateText: "11 Mar", whenText: "in 2 days", at: 0.5 }, { ...e, at: 0.75 }] };
}

// --- list ------------------------------------------------------------------------------------------------------
const listTypical = pick(list, "typical").data;
function listTicked(d: ListData): ListData {
  const rows = d.rows.map((r) => (r.itemId === "l2" ? { ...r, done: true, detail: "Done Mon 11 Jan" } : r));
  const ticked = rows.find((r) => r.itemId === "l2")!;
  return { ...d, rows: [ticked, ...rows.filter((r) => r !== ticked)] };
}

// --- table -----------------------------------------------------------------------------------------------------
const STATUS_TEXT: Record<PersonStatus, string> = { in: "Coming", maybe: "Maybe", waiting: "No reply yet", out: "Can't come" };
const TALLY_TEXT: Record<PersonStatus, (n: number) => string> = {
  in: (n) => `${n} in`,
  maybe: (n) => `${n} maybe`,
  waiting: (n) => `${n} still to reply`,
  out: (n) => `${n} can't come`,
};
function answered(d: TableData, answers: Record<string, PersonStatus>): TableData {
  const rows = d.rows.map((r) => (answers[r.name] ? { ...r, status: answers[r.name], statusText: STATUS_TEXT[answers[r.name]] } : r));
  const tally = (["in", "maybe", "waiting", "out"] as const)
    .map((status) => ({ status, count: rows.filter((r) => r.status === status).length }))
    .filter((t) => t.count > 0)
    .map((t) => ({ ...t, text: TALLY_TEXT[t.status](t.count) }));
  const coming = rows.filter((r) => r.status === "in").length;
  return { rows, tally, headline: { text: `${coming} in`, value: coming } };
}
const tableTypical = pick(table, "typical").data;

// --- notes -----------------------------------------------------------------------------------------------------
const notesTypical = pick(notes, "typical").data;

export const STEPS: Record<BlockName, Step[]> = {
  race: [
    { name: "closer", what: "a faster 5 km: the runner and the trail move along the track, the gap rolls down", before: raceTypical, after: raceAt(raceTypical, 1500, "10 Nov") },
    { name: "reached", what: "a result past the target: the runner crosses the line and the figure bursts, once", before: raceNearly, after: raceAt(raceTypical, 1425, "17 Nov") },
  ],
  trend: [
    {
      name: "extends",
      what: "a new result: the line extends to the new point, the scale settles, the latest figure rolls",
      before: trendTypical,
      after: { ...trendTypical, points: [...trendTypical.points, { itemId: "g", date: "2026-10-13", dateText: "13 Oct", value: { text: "26:38", value: 1598 } }], change: "down 4:27" } satisfies TrendData,
    },
    {
      name: "reached",
      what: "a result past the target: the line reaches it and the latest figure bursts, once",
      before: { ...trendReached, points: trendReached.points.slice(0, 2), change: "down 1:35" },
      after: trendReached,
    },
  ],
  fill: [
    { name: "more", what: "three more done: three marks spring in one after another, the figure rolls down", before: fillTypical, after: fillAt(fillTypical, 17) },
    { name: "reached", what: "the last two: the marks fill, the figure rolls and the target bursts, once", before: fillAt(fillTypical, 28), after: fillAt(fillTypical, 30) },
    { name: "bar", what: "the bar sliding to a new length", before: pick(fill, "longest").data, after: fillAt(pick(fill, "longest").data, 2600) },
  ],
  table: [
    {
      name: "answers",
      what: "two people answer: their chips wash, lift and slide to their group, their seats spring, the headline rolls",
      before: tableTypical,
      after: answered(tableTypical, { Femi: "in", Hana: "out" }),
    },
  ],
  layers: [
    { name: "grows", what: "a cost goes up: every layer grows or shrinks to its new share, the figures roll", before: layersTypical, after: layersWith(layersTypical, "c1", 6200) },
    { name: "over", what: "a cost takes the total past the budget", before: layersTypical, after: layersWith(layersTypical, "c1", 8400) },
  ],
  flags: [
    { name: "ticks", what: "a job is done: its flag becomes a tick that springs", before: flagsTypical, after: withFlag(flagsTypical, "flag-2", { state: "done", whenText: "1 day ago" }) },
    { name: "moves", what: "a date is brought forward: two flags change place and slide there", before: flagsTypical, after: flagsMoved(flagsTypical) },
  ],
  list: [
    { name: "ticks", what: "a task is ticked: the tick springs, the row lifts and settles, and moves to the top with a spring", before: listTypical, after: listTicked(listTypical) },
  ],
  notes: [
    {
      name: "new note",
      what: "a note is added: it drops in at the top and the others slide down",
      before: notesTypical,
      after: { ...notesTypical, notes: [{ itemId: "n0", text: "Moved the cake to 8:45. Tell the hall.", dateText: "Wed 6 Jan" }, ...notesTypical.notes] } satisfies NotesData,
    },
  ],
};

/** The step for a block by name; the first one when no name is given or it is not found. */
export function stepFor(block: string, name: string | null): Step | null {
  const steps = (STEPS as Record<string, Step[] | undefined>)[block];
  if (!steps || steps.length === 0) return null;
  return steps.find((s) => s.name === name) ?? steps[0];
}
