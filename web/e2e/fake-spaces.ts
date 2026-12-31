import type {
  BlockName,
  FillData,
  FlagsData,
  LayersData,
  ListData,
  NotesData,
  PersonStatus,
  RaceData,
  RenderedBlock,
  TableData,
} from "../src/spaces/types";

/**
 * An in-memory stand-in for the spaces API (docs/plans/spaces.md step 3.3), so the page can be driven in a browser:
 * what the server answers for a list, a space, a change with its Undo, and an Undo. Its blocks are worked out here
 * from the items the way the server would send them (finished text beside the raw number), with invented data.
 * `fakeApi({ spaces: true })` mounts it; the `state` it returns is for a spec to look at.
 */

type Json = Record<string, unknown>;
type Item = { id: string; kind: string; data: Json };
type Layout = { block: BlockName; heading: string; items?: string[] }[];
type Space = {
  id: string;
  title: string;
  look: "track" | "party";
  goal_date: string | null;
  goal_text: string | null;
  status: "active" | "archived";
  updated_at: string;
  version: number;
  budget: { amount: string; currency: string } | null;
  tracks_body: boolean;
  layout: Layout;
  items: Item[];
  /** What the server would say about the goal date and how the space has ended; a spec sets them (the rules are
   * tested in the server's own tests). An archived space gets neither, as on the server. */
  pace?: string | null;
  finish?: { state: "reached" | "passed"; title: string; recap: string | null; ask: boolean; measure_id: string | null } | null;
};

export const SPACES_TODAY = "2026-12-29";

export type SpacesFake = {
  /** Every request to /spaces, as "METHOD path", so a spec can say none was made. */
  requests: string[];
  /** The spaces as the server holds them now. */
  spaces: Space[];
  /** The op_id of every change sent, in order, so a spec can see a retry reuse one. */
  opIds: string[];
  /** The next change is made but its answer is lost (the connection drops), once. */
  dropNextAnswer: boolean;
  /** The next change fails with 500 and is not made, once. */
  failNext: boolean;
  /** Asking for a space answers 403, as it does for a body-tracking space without Health consent. */
  needsHealth: boolean;
  /** Changes what GET /spaces/{id} answers, for a spec that needs an odd answer (a block this app does not know). */
  tweak: ((detail: Json) => Json) | null;
  /** How many changes were actually made (a repeated op_id makes none). */
  changes: number;
  /** The answer to a request the page made. `null` means it is not a spaces route. */
  handle: (method: string, path: string, body: Json | null, query: URLSearchParams) => { status: number; body: unknown } | "drop" | null;
};

const mmss = (s: number) => {
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = Math.round(s % 60);
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}` : `${m}:${String(sec).padStart(2, "0")}`;
};
const money = (n: number, currency: string) => ({ text: `${currency} ${n.toFixed(2)}`, value: n });
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const dateText = (iso: string) => {
  const [, m, d] = iso.split("-").map(Number);
  return `${d} ${MONTHS[m - 1]}`;
};
const dayNo = (iso: string) => {
  const [y, m, d] = iso.split("-").map(Number);
  return Math.round(Date.UTC(y, m - 1, d) / 86_400_000);
};
const when = (iso: string) => {
  const n = dayNo(iso) - dayNo(SPACES_TODAY);
  return n === 0 ? "Today" : n === 1 ? "tomorrow" : n > 1 ? `in ${n} days` : n === -1 ? "yesterday" : `${-n} days ago`;
};
const STATUS_TEXT: Record<PersonStatus, string> = { in: "Coming", maybe: "Maybe", waiting: "No reply yet", out: "Can't come" };
const TALLY_TEXT: Record<PersonStatus, (n: number) => string> = {
  in: (n) => `${n} in`,
  maybe: (n) => `${n} maybe`,
  waiting: (n) => `${n} still to reply`,
  out: (n) => `${n} can't come`,
};

const d = (item: Item) => item.data as Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any

function render(space: Space): RenderedBlock[] {
  const items = space.items;
  const ofKind = (kind: string) => items.filter((i) => i.kind === kind);
  return space.layout.map((entry) => {
    const base = { version: 1, heading: entry.heading, fellBackFrom: null };
    switch (entry.block) {
      case "race": {
        const m = items.find((i) => i.id === entry.items?.[0]) ?? ofKind("measure").find((i) => d(i).unit === "distance_time")!;
        const results = ofKind("result")
          .filter((r) => d(r).measure_id === m.id)
          .sort((a, b) => d(a).on.localeCompare(d(b).on));
        const target = Number(d(m).target);
        const times = results.map((r) => Number(d(r).value));
        const best = times.length ? Math.min(...times) : null;
        const first = times[0] ?? null;
        const metres = d(m).distance_m as number;
        const gapMetres = best === null ? null : Math.round(metres * (1 - target / best));
        const span = first !== null && first > target ? first - target : 1;
        const progressOf = (t: number) => Math.max(0, Math.min(1, (first! - t) / span));
        const data: RaceData = {
          itemId: m.id,
          measure: d(m).label,
          distance: `${metres / 1000} km`,
          distanceMetres: metres,
          target: { text: mmss(target), value: target },
          start: first === null ? null : { text: mmss(first), value: first },
          best: best === null ? null : { text: mmss(best), value: best },
          gap: best !== null && best > target ? `${mmss(best - target)} to go` : null,
          gapMetres,
          gapDistance: gapMetres && gapMetres > 0 ? `${gapMetres} m` : null,
          ahead: best !== null && best < target ? `${mmss(target - best)} ahead` : null,
          progress: best === null ? 0 : progressOf(best),
          marks: results.map((r) => ({ itemId: r.id, label: dateText(d(r).on), time: { text: mmss(Number(d(r).value)), value: Number(d(r).value) }, at: progressOf(Number(d(r).value)) })),
        };
        return { ...base, block: "race", itemIds: [m.id], data } as RenderedBlock;
      }
      case "fill": {
        const m = items.find((i) => i.id === entry.items?.[0]) ?? ofKind("measure").find((i) => d(i).unit === "count")!;
        const values = ofKind("result").filter((r) => d(r).measure_id === m.id).map((r) => Number(d(r).value));
        const done = d(m).adds_up ? values.reduce((a, b) => a + b, 0) : Math.max(0, ...values);
        const total = Number(d(m).target);
        const data: FillData = {
          itemId: m.id,
          measure: d(m).label,
          done: { text: String(done), value: done },
          total: { text: String(total), value: total },
          remaining: { text: String(Math.max(0, total - done)), value: Math.max(0, total - done) },
          shape: total <= 60 ? "marks" : "bar",
          fraction: Math.min(1, done / total),
          addsUp: Boolean(d(m).adds_up),
        };
        return { ...base, block: "fill", itemIds: [m.id], data } as RenderedBlock;
      }
      case "table": {
        const people = ofKind("person");
        const rows = people.map((p) => ({ itemId: p.id, name: d(p).name as string, status: d(p).status as PersonStatus, statusText: STATUS_TEXT[d(p).status as PersonStatus], note: (d(p).note as string | null) ?? null }));
        const tally = (["in", "maybe", "waiting", "out"] as const)
          .map((status) => ({ status, count: rows.filter((r) => r.status === status).length }))
          .filter((t) => t.count > 0)
          .map((t) => ({ ...t, text: TALLY_TEXT[t.status](t.count) }));
        const coming = rows.filter((r) => r.status === "in").length;
        const data: TableData = { rows, tally, headline: { text: `${coming} in`, value: coming } };
        return { ...base, block: "table", itemIds: people.map((p) => p.id), data } as RenderedBlock;
      }
      case "layers": {
        const costs = ofKind("cost");
        const currency = space.budget?.currency ?? (d(costs[0] ?? { data: {} } as Item).currency as string | undefined) ?? "SGD";
        const sums = costs.map((c) => Number(d(c).amount ?? 0));
        const total = sums.reduce((a, b) => a + b, 0);
        const budget = space.budget ? Number(space.budget.amount) : null;
        const layers = costs
          .map((c, i) => ({ itemIds: [c.id], label: d(c).label as string, amount: money(sums[i], currency), share: total ? sums[i] / total : 0, spent: Boolean(d(c).linked), paid: money(d(c).linked ? sums[i] : 0, currency), toPay: money(d(c).linked ? 0 : sums[i], currency), paidShare: d(c).linked ? 1 : 0, words: null }))
          .sort((a, b) => b.amount.value - a.amount.value);
        const data: LayersData = {
          layers,
          total: money(total, currency),
          paid: money(layers.reduce((n, l) => n + l.paid.value, 0), currency),
          toPay: money(layers.reduce((n, l) => n + l.toPay.value, 0), currency),
          budget: budget === null ? null : money(budget, currency),
          left: budget === null ? null : money(Math.abs(budget - total), currency),
          over: budget !== null && total > budget,
          unavailable: [],
        };
        return { ...base, block: "layers", itemIds: costs.map((c) => c.id), data } as RenderedBlock;
      }
      case "flags": {
        const tasks = ofKind("task");
        const dated = tasks.filter((t) => d(t).due).sort((a, b) => d(a).due.localeCompare(d(b).due));
        const first = dated.length ? dayNo(d(dated[0]).due) : 0;
        const last = dated.length ? dayNo(d(dated[dated.length - 1]).due) : 0;
        const at = (iso: string) => (last === first ? 0 : (dayNo(iso) - first) / (last - first));
        const state = (t: Item): FlagsData["flags"][number]["state"] =>
          d(t).done ? "done" : d(t).due < SPACES_TODAY ? "overdue" : d(t).due === SPACES_TODAY ? "today" : "ahead";
        const todayNo = dayNo(SPACES_TODAY);
        const data: FlagsData = {
          flags: dated.map((t) => ({ itemId: t.id, label: d(t).title, date: d(t).due, dateText: dateText(d(t).due), whenText: when(d(t).due), state: state(t), at: at(d(t).due) })),
          todayAt: dated.length && todayNo >= first && todayNo <= last ? at(SPACES_TODAY) : null,
          undated: tasks.filter((t) => !d(t).due).map((t) => ({ itemId: t.id, label: d(t).title, done: Boolean(d(t).done) })),
        };
        return { ...base, block: "flags", itemIds: tasks.map((t) => t.id), data } as RenderedBlock;
      }
      case "notes": {
        const notes = ofKind("note");
        const data: NotesData = { notes: notes.map((n) => ({ itemId: n.id, text: d(n).text, dateText: null })).reverse(), visible: 3 };
        return { ...base, block: "notes", itemIds: notes.map((n) => n.id), data } as RenderedBlock;
      }
      default: {
        const rows: ListData["rows"] = items.map((i) => ({
          itemId: i.id,
          kind: i.kind as ListData["rows"][number]["kind"],
          title: (d(i).label ?? d(i).title ?? d(i).name ?? d(i).text ?? "Result") as string,
          detail: null,
          figure: null,
          done: i.kind === "task" ? Boolean(d(i).done) : null,
        }));
        return { ...base, block: "list", itemIds: rows.map((r) => r.itemId), data: { rows, visible: 6 } } as RenderedBlock;
      }
    }
  });
}

const detail = (space: Space) => ({
  id: space.id,
  title: space.title,
  look: space.look,
  goal_date: space.goal_date,
  goal_text: space.goal_text,
  status: space.status,
  updated_at: space.updated_at,
  version: space.version,
  today: SPACES_TODAY,
  budget: space.budget,
  tracks_body: space.tracks_body,
  blocks: render(space),
  plans: {},
  pace: space.status === "active" ? (space.pace ?? null) : null,
  finish: space.status === "active" ? (space.finish ?? null) : null,
  items: space.items.map((i) => ({ id: i.id, kind: i.kind, data: i.data })),
});
const summary = (space: Space) => ({
  id: space.id,
  title: space.title,
  look: space.look,
  goal_date: space.goal_date,
  goal_text: space.goal_text,
  status: space.status,
  updated_at: space.updated_at,
});

/** Invented spaces for the specs: a training space (a 10 km time, push-ups, sessions) and a dinner (people, costs,
 * jobs, a note). */
export function seedSpaces(): Space[] {
  const item = (id: string, kind: string, data: Json): Item => ({ id, kind, data: { kind, ...data } });
  const training: Space = {
    id: "sp-train",
    title: "Spring 10K",
    look: "track",
    goal_date: "2027-03-14",
    goal_text: "in 75 days",
    status: "active",
    updated_at: "2026-12-28T09:00:00Z",
    version: 1,
    budget: null,
    tracks_body: false,
    layout: [
      { block: "race", heading: "10 km", items: ["m-run"] },
      { block: "fill", heading: "Push-ups", items: ["m-push"] },
      { block: "flags", heading: "Sessions" },
      { block: "list", heading: "Everything" },
    ],
    items: [
      item("m-run", "measure", { label: "10 km time", unit: "distance_time", better: "lower", target: "3300.0000", distance_m: 10000, currency: null, adds_up: null, unit_label: null }),
      item("r-1", "result", { measure_id: "m-run", value: "3750.0000", on: "2026-12-01" }),
      item("r-2", "result", { measure_id: "m-run", value: "3580.0000", on: "2026-12-15" }),
      item("m-push", "measure", { label: "Push-ups", unit: "count", better: "higher", target: "30.0000", distance_m: null, currency: null, adds_up: false, unit_label: null }),
      item("r-3", "result", { measure_id: "m-push", value: "22.0000", on: "2026-12-20" }),
      item("t-1", "task", { title: "Long run", due: "2026-12-30", done: false }),
      item("t-2", "task", { title: "Tempo run", due: "2027-01-02", done: false }),
      item("t-3", "task", { title: "Rest day", due: "2026-12-29", done: true }),
    ],
  };
  const dinner: Space = {
    id: "sp-dinner",
    title: "Dinner for eight",
    look: "party",
    goal_date: "2027-01-16",
    goal_text: "in 18 days",
    status: "active",
    updated_at: "2026-12-27T09:00:00Z",
    version: 1,
    budget: { amount: "400.0000", currency: "SGD" },
    tracks_body: false,
    layout: [
      { block: "table", heading: "Who's coming?" },
      { block: "layers", heading: "Where the money goes" },
      { block: "flags", heading: "Jobs to do" },
      { block: "fill", heading: "Chairs set up", items: ["m-chairs"] },
      { block: "notes", heading: "Notes" },
    ],
    items: [
      item("p-1", "person", { name: "Maya", status: "in", note: null }),
      item("p-2", "person", { name: "Leo", status: "maybe", note: "Asks if it can start later" }),
      item("p-3", "person", { name: "Priya", status: "waiting", note: null }),
      item("c-1", "cost", { label: "Groceries", amount: "150.0000", currency: "SGD", linked: false, transaction_id: null }),
      item("c-2", "cost", { label: "Wine", amount: "90.0000", currency: "SGD", linked: false, transaction_id: null }),
      item("t-d1", "task", { title: "Send invitations", due: "2027-01-05", done: false }),
      item("t-d2", "task", { title: "Buy flowers", due: "2027-01-15", done: false }),
      item("n-1", "note", { text: "Nobody eats shellfish. Priya prefers no spice." }),
      // A count that adds up (ADR 0009 plan step "+1"): each result adds to the total, so one tap on the
      // block beside Log adds another today, with no sheet.
      item("m-chairs", "measure", { label: "Chairs set up", unit: "count", better: "higher", target: "8.0000", distance_m: null, currency: null, adds_up: true, unit_label: null }),
      item("r-chairs-1", "result", { measure_id: "m-chairs", value: "3.0000", on: "2026-12-28" }),
    ],
  };
  return [training, dinner];
}

export function createSpacesFake({ on, needsHealth = false }: { on: boolean; needsHealth?: boolean }): SpacesFake {
  const spaces = seedSpaces();
  let counter = 0;
  const done = new Map<string, unknown>();
  const undos = new Map<string, { space: Space; used: boolean }>();
  const fake: SpacesFake = {
    requests: [],
    spaces,
    opIds: [],
    dropNextAnswer: false,
    failNext: false,
    needsHealth,
    tweak: null,
    changes: 0,
    handle(method, path, body, query) {
      if (path !== "/spaces" && !path.startsWith("/spaces/")) return null;
      fake.requests.push(`${method} ${path}`);
      if (!on) return { status: 404, body: { detail: "Not Found" } };
      const parts = path.split("/").filter(Boolean); // ["spaces", id?, "items"?, item?]
      if (path === "/spaces" && method === "GET") {
        const rank = (s: Space) => (s.status === "active" ? 0 : 1);
        return { status: 200, body: { spaces: [...spaces].sort((a, b) => rank(a) - rank(b)).map(summary) } };
      }
      const snapshot = (s: Space): Space => JSON.parse(JSON.stringify(s));
      const find = (id: string) => spaces.find((s) => s.id === id);
      /** Makes a change once per op_id; the same op_id again gets the same answer and changes nothing. */
      const change = (space: Space, opId: string, label: string, edit: () => string[] | { status: number; body: unknown }) => {
        fake.opIds.push(opId);
        if (done.has(opId)) return { status: 200, body: done.get(opId) };
        if (fake.failNext) {
          fake.failNext = false;
          return { status: 500, body: { detail: "Something went wrong on our side." } };
        }
        const before = snapshot(space);
        const changed = edit();
        if (!Array.isArray(changed)) return changed;
        space.version += 1;
        space.updated_at = `${SPACES_TODAY}T10:00:00Z`;
        fake.changes += 1;
        counter += 1;
        const token = `undo-${counter}`;
        undos.set(token, { space: before, used: false });
        const answer = { space: detail(space), undo: { token, label }, changed };
        done.set(opId, answer);
        if (fake.dropNextAnswer) {
          fake.dropNextAnswer = false;
          return "drop" as const;
        }
        return { status: 200, body: answer };
      };

      if (path === "/spaces/undo" && method === "POST") {
        const entry = undos.get(String(body?.token));
        if (!entry || entry.used) return { status: 409, body: { detail: "That change was already undone, or is too old to undo." } };
        entry.used = true;
        const at = spaces.findIndex((s) => s.id === entry.space.id);
        const restored = { ...entry.space, version: spaces[at].version + 1 };
        spaces[at] = restored;
        return { status: 200, body: { space: detail(restored) } };
      }

      const space = find(parts[1]);
      if (!space) return { status: 404, body: { detail: "Not Found" } };
      if (fake.needsHealth) return { status: 403, body: { detail: "Health needs your agreement first." } };
      if (parts.length === 2 && method === "GET") return { status: 200, body: fake.tweak ? fake.tweak(detail(space)) : detail(space) };
      if (parts.length === 2 && method === "DELETE") {
        const kept = space.items.filter((i) => i.kind === "cost" && d(i).linked).length;
        spaces.splice(spaces.indexOf(space), 1);
        return { status: 200, body: { linked_kept: kept } };
      }
      const opId = String(body?.op_id ?? query.get("op_id") ?? "");
      if (parts.length === 2 && method === "PATCH") {
        if (body?.version !== space.version) return { status: 409, body: { detail: "This space changed since you opened it." } };
        return change(space, opId, "Undo", () => {
          for (const key of ["title", "look", "goal_date", "budget"] as const) if (key in (body ?? {})) (space as unknown as Json)[key] = body![key];
          return [];
        });
      }
      if (parts[2] === "archive" && method === "POST") return change(space, opId, "Undo", () => ((space.status = "archived"), []));
      if (parts[2] === "restore" && method === "POST") return change(space, opId, "Undo", () => ((space.status = "active"), []));
      if (parts[2] === "items" && parts.length === 3 && method === "POST") {
        return change(space, opId, "Undo", () => {
          const raw = body?.item as Json;
          if (!raw || typeof raw.kind !== "string") return { status: 422, body: { detail: "That item was refused." } };
          counter += 1;
          const id = `new-${counter}`;
          space.items.push({ id, kind: raw.kind, data: raw });
          return [id];
        });
      }
      if (parts[2] === "items" && parts.length === 4) {
        const item = space.items.find((i) => i.id === parts[3]);
        if (!item) return { status: 404, body: { detail: "That item is not in this space." } };
        if (method === "PATCH") {
          return change(space, opId, "Undo", () => {
            item.data = { ...item.data, ...(body?.changes as Json) };
            return [item.id];
          });
        }
        if (method === "DELETE") {
          return change(space, opId, "Undo", () => {
            const gone = new Set([item.id, ...space.items.filter((i) => i.kind === "result" && d(i).measure_id === item.id).map((i) => i.id)]);
            space.items = space.items.filter((i) => !gone.has(i.id));
            return [...gone];
          });
        }
      }
      return { status: 404, body: { detail: `not faked: ${method} ${path}` } };
    },
  };
  return fake;
}
