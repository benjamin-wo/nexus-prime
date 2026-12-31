import { type FormEvent, useId, useMemo, useRef, useState } from "react";

import { type NewItem, type SpaceDetail, type SpaceItemJson, spacesApi, type UnitKind } from "../../api/spaces";
import { ConfirmBox } from "../../components/ConfirmBox";
import { Icon } from "../../components/Icon";
import { Sheet } from "../../components/Sheet";
import { Button } from "../../components/ui";
import { shiftDay } from "../../format";
import type { ItemKind, PersonStatus } from "../../spaces/types";
import { CostPayments } from "./CostPayments";
import { Choice, FormError, Hint, type Submit } from "./fields";
import {
  formatKm,
  formatTime,
  KIND_WORDS,
  kindsToOffer,
  labelOf,
  loggingSummary,
  type Measure,
  parseCount,
  parseKm,
  parseNumber,
  parseTime,
  plainNumber,
  isTime,
  readResult,
  resultField,
  STATUS_WORDS,
  targetText,
  UNIT_WORDS,
  valueText,
} from "./items";

/** What the item sheet opens as: the add menu (or one kind's form, when the page already knows the kind), a result
 * for one measure (from a block's Log), or an item to change. */
export type ItemTarget =
  | { mode: "add"; kind?: ItemKind }
  | { mode: "log"; measureId: string }
  | { mode: "edit"; itemId: string };

type Draft = {
  measureId: string;
  label: string;
  unit: UnitKind;
  target: string;
  km: string;
  addsUp: boolean;
  currency: string;
  unitLabel: string;
  better: "" | "lower" | "higher";
  value: string;
  on: string;
  title: string;
  due: string;
  done: boolean;
  name: string;
  status: PersonStatus;
  note: string;
  amount: string;
  settled: boolean;
  text: string;
};

const blank = (homeCurrency: string, today: string, measureId: string): Draft => ({
  measureId,
  label: "",
  unit: "distance_time",
  target: "",
  km: "",
  addsUp: false,
  currency: homeCurrency,
  unitLabel: "",
  better: "",
  value: "",
  on: today,
  title: "",
  due: "",
  done: false,
  name: "",
  status: "waiting",
  note: "",
  amount: "",
  settled: false,
  text: "",
});

/** The currency a new cost or budget starts in: the one the space already counts in, else the person's own. */
export function spaceCurrency(space: SpaceDetail, home: string): string {
  if (space.budget) return space.budget.currency;
  for (const item of space.items) if (item.data.kind === "cost" && item.data.currency) return item.data.currency;
  return home;
}

function draftOf(item: SpaceItemJson, base: Draft, items: SpaceItemJson[]): Draft {
  const d = item.data;
  switch (d.kind) {
    case "measure":
      return {
        ...base,
        label: d.label,
        unit: d.unit,
        target: targetText(d),
        km: d.distance_m ? String(d.distance_m / 1000) : "",
        addsUp: d.adds_up ?? false,
        currency: d.currency ?? base.currency,
        unitLabel: d.unit_label ?? "",
        better: d.unit === "number" ? (d.better ?? "") : "",
      };
    case "result": {
      const of = items.find((i) => i.id === d.measure_id);
      const time = of !== undefined && of.data.kind === "measure" && isTime(of.data);
      return { ...base, measureId: d.measure_id, value: d.value === null ? "" : time ? formatTime(d.value) : plainNumber(d.value), on: d.on };
    }
    case "task":
      return { ...base, title: d.title, due: d.due ?? "", done: d.done };
    case "person":
      return { ...base, name: d.name, status: d.status, note: d.note ?? "" };
    case "cost":
      return { ...base, label: d.label, amount: d.amount ? plainNumber(d.amount) : "", currency: d.currency ?? base.currency, settled: d.settled };
    case "note":
      return { ...base, text: d.text };
  }
}

type Built = { data: Record<string, unknown> } | { error: string };

/** The item as the server wants it, from what was typed; or the one sentence that says what to fix. `measure` is the
 * measure a result belongs to; `editing` the item being changed (its unit and course stay). */
function build(kind: ItemKind, d: Draft, measure: Measure | null, editing: SpaceItemJson | null): Built {
  switch (kind) {
    case "measure": {
      const label = d.label.trim();
      if (!label) return { error: "Give the measure a name." };
      const unit = editing && editing.data.kind === "measure" ? editing.data.unit : d.unit;
      const data: Record<string, unknown> = { kind, label, unit };
      let target: string | null = null;
      if (unit === "distance_time") {
        if (!editing) {
          const metres = parseKm(d.km);
          if (metres === null) return { error: "Type the distance in kilometres, like 2.4." };
          data.distance_m = metres;
        }
        if (d.target.trim()) {
          const seconds = parseTime(d.target);
          if (seconds === null) return { error: "Type the target time like 14:50, minutes then seconds." };
          target = String(seconds);
        }
      } else if (unit === "count") {
        if (d.target.trim()) {
          target = parseCount(d.target);
          if (target === null || Number(target) < 1) return { error: "The target is a whole number above 0." };
        }
        if (!editing) data.adds_up = d.addsUp;
      } else if (unit === "amount") {
        if (!editing) {
          const currency = d.currency.trim().toUpperCase();
          if (!/^[A-Z]{3}$/.test(currency)) return { error: "Type the currency as three letters, like SGD." };
          data.currency = currency;
          data.adds_up = d.addsUp;
        }
        if (d.target.trim()) {
          target = parseNumber(d.target);
          if (target === null || Number(target) <= 0) return { error: "The target is an amount above 0." };
        }
      } else {
        data.unit_label = d.unitLabel.trim() || null;
        data.better = d.better || null;
        if (d.target.trim()) {
          if (isTime({ unit: "number", unit_label: d.unitLabel.trim() })) {
            const seconds = parseTime(d.target);
            if (seconds === null) return { error: "Type the target time like 14:50, minutes then seconds." };
            target = String(seconds);
          } else target = parseNumber(d.target, { negative: true });
          if (target === null) return { error: "The target is a number, like 70." };
        }
      }
      if (target !== null || editing) data.target = target;
      return { data };
    }
    case "result": {
      if (!measure) return { error: "Pick the measure this result is for." };
      const read = readResult(measure, d.value);
      if ("error" in read) return read;
      return { data: { kind, measure_id: d.measureId, value: read.value, on: d.on } };
    }
    case "task": {
      const title = d.title.trim();
      if (!title) return { error: "Say what the task is." };
      return { data: { kind, title, due: d.due || null, done: d.done } };
    }
    case "person": {
      const name = d.name.trim();
      if (!name) return { error: "Type the person's name." };
      return { data: { kind, name, status: d.status, note: d.note.trim() || null } };
    }
    case "cost": {
      const label = d.label.trim();
      if (!label) return { error: "Say what the cost is for." };
      if (editing && editing.data.kind === "cost" && editing.data.linked) return { data: { kind, label } };
      const amount = parseNumber(d.amount);
      if (amount === null || Number(amount) <= 0) return { error: "Type the amount, like 120 or 12.50." };
      const currency = d.currency.trim().toUpperCase();
      if (!/^[A-Z]{3}$/.test(currency)) return { error: "Type the currency as three letters, like SGD." };
      return { data: editing ? { kind, label, amount, currency, settled: d.settled } : { kind, label, amount, currency } };
    }
    case "note": {
      const text = d.text.trim();
      return text ? { data: { kind, text } } : { error: "Write the note." };
    }
  }
}

/** Only what differs from the item as it was saved: what a change sends. */
function differences(data: Record<string, unknown>, old: SpaceItemJson["data"]): Record<string, unknown> {
  const before = old as unknown as Record<string, unknown>;
  const changes: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(data)) {
    if (key === "kind") continue;
    const was = before[key];
    const same = key === "target" || key === "amount" || key === "value" ? (was === null || was === undefined ? value === null : value !== null && Number(was) === Number(value)) : (was ?? null) === (value ?? null);
    if (!same) changes[key] = value;
  }
  return changes;
}

const ADD_TITLE: Record<ItemKind, string> = {
  measure: "Add a measure",
  result: "Log a result",
  task: "Add a task",
  person: "Add a person",
  cost: "Add a cost",
  note: "Add a note",
};

/** Kinds that offer "Save and add another" while adding: every kind but the measure's own form, which sets up
 * how a measure counts rather than something logged one at a time. */
const CAN_ADD_ANOTHER = new Set<ItemKind>(["task", "person", "cost", "note", "result"]);

type View = { name: "choose" } | { name: "form"; kind: ItemKind; fromChoice: boolean } | { name: "delete" };

/**
 * The one sheet for an item: the kinds to add, the small form for one kind, and a change or removal of an item that is
 * there. A choice that needs a second step happens inside the sheet, as a view (DESIGN.md Sheet), never as another
 * sheet. Its one field when it logs a result is the value: a time as mm:ss, a count or an amount as a number.
 */
export function ItemSheet({
  space,
  target,
  home,
  onClose,
  submit,
}: {
  space: SpaceDetail;
  target: ItemTarget;
  /** The person's own currency, for a new cost when the space has none yet. */
  home: string;
  onClose: () => void;
  submit: Submit;
}) {
  const editing = target.mode === "edit" ? (space.items.find((i) => i.id === target.itemId) ?? null) : null;
  const firstMeasure = space.items.find((i) => i.data.kind === "measure");
  const startMeasure = target.mode === "log" ? target.measureId : (firstMeasure?.id ?? "");
  const start = useMemo<{ view: View; draft: Draft }>(() => {
    const base = blank(spaceCurrency(space, home), space.today, startMeasure);
    if (target.mode === "edit" && editing) return { view: { name: "form", kind: editing.kind, fromChoice: false }, draft: draftOf(editing, base, space.items) };
    if (target.mode === "log") return { view: { name: "form", kind: "result", fromChoice: false }, draft: base };
    if (target.mode === "add" && target.kind) return { view: { name: "form", kind: target.kind, fromChoice: false }, draft: base };
    return { view: { name: "choose" }, draft: base };
    // The sheet is opened for one target; later changes to the space do not reset what is being typed.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const [view, setView] = useState<View>(start.view);
  const [draft, setDraft] = useState<Draft>(start.draft);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const errorId = useId();
  const set = <K extends keyof Draft>(key: K, value: Draft[K]) => setDraft((d) => ({ ...d, [key]: value }));
  const text = (key: keyof Draft) => ({
    value: String(draft[key]),
    onChange: (e: { target: { value: string } }) => set(key, e.target.value as never),
  });

  const measures = space.items.filter((i): i is SpaceItemJson & { data: Measure } => i.data.kind === "measure");
  const measure = (measures.find((m) => m.id === draft.measureId)?.data ?? null) as Measure | null;
  const kind = view.name === "form" ? view.kind : editing?.kind ?? "note";
  const label = editing ? labelOf(editing, space.items) : "";

  // The last result logged for this measure, and its best or running total, shown while logging a new one.
  const measureResults = measure
    ? space.items
        .filter((i): i is SpaceItemJson & { data: Extract<SpaceItemJson["data"], { kind: "result" }> } => i.data.kind === "result" && i.data.measure_id === draft.measureId && i.data.value !== null)
        .map((i) => i.data as { value: string; on: string })
    : [];
  const summary = !editing && measure ? loggingSummary(measure, measureResults) : null;

  // The date, as a one-tap choice (Today, Yesterday, or a date typed in). "Today" happens to be the same value a
  // custom date could take, so picking "A date" is its own flag: without it, that tap would show as "Today" again.
  const yesterday = shiftDay(space.today, -1);
  const [customDate, setCustomDate] = useState(false);
  const dateChoice: "today" | "yesterday" | "custom" = customDate ? "custom" : draft.on === space.today ? "today" : draft.on === yesterday ? "yesterday" : "custom";

  // The first field to put the cursor back in after "Save and add another"; whichever one a person would type
  // into next (the value for a result, since its measure and date carry over).
  const firstField = useRef<HTMLInputElement | HTMLTextAreaElement | null>(null);
  const setFirstField = (el: HTMLInputElement | HTMLTextAreaElement | null) => {
    firstField.current = el;
  };
  const [announce, setAnnounce] = useState<{ id: number; text: string } | null>(null);
  const announced = useRef(0);

  async function send(request: Parameters<Submit>[0], opts?: { keepOpen?: boolean }): Promise<string | null> {
    setBusy(true);
    setError(null);
    const problem = await submit(request, opts);
    // Saved: the page closes the sheet, unless it is asked to stay open. A problem stays here, with what was typed.
    if (problem) setError(problem);
    setBusy(false);
    return problem;
  }

  /** The item as typed, ready to add: the request to send and a short name for it, or the sentence to fix. Only
   * for adding (never editing), which is all "Save and add another" ever does. */
  function addRequest(): { request: Parameters<Submit>[0]; name: string } | { error: string } {
    const built = build(kind, draft, measure, null);
    if ("error" in built) return built;
    const data = built.data;
    const name = kind === "result" && measure ? valueText(measure, String(data.value)) : labelOf({ id: "", kind, data: data as unknown as SpaceItemJson["data"] }, space.items);
    const message = kind === "result" ? `Logged ${name}.` : `Added ${name}.`;
    return { request: { key: `add:${JSON.stringify(data)}`, message, send: (opId) => spacesApi.addItem(space.id, opId, data as NewItem) }, name };
  }

  function save(event: FormEvent) {
    event.preventDefault();
    if (busy || view.name !== "form") return;
    if (editing) {
      const built = build(view.kind, draft, measure, editing);
      if ("error" in built) return setError(built.error);
      const changes = differences(built.data, editing.data);
      if (Object.keys(changes).length === 0) return onClose();
      const done = view.kind === "task" && "done" in changes && Object.keys(changes).length === 1;
      void send({
        key: `change:${editing.id}:${JSON.stringify(changes)}`,
        message: done ? `${label} ${changes.done ? "done" : "not done"}.` : `Saved ${label}.`,
        send: (opId) => spacesApi.changeItem(space.id, opId, editing.id, changes),
      });
      return;
    }
    const built = addRequest();
    if ("error" in built) return setError(built.error);
    void send(built.request);
  }

  /** Save, keep the sheet open with a cleared form (the measure, its date and a cost's currency carried over),
   * and put the cursor back where typing continues, for adding several in a row without reopening the sheet. */
  async function saveAndAddAnother() {
    if (busy || view.name !== "form" || editing) return;
    const built = addRequest();
    if ("error" in built) return setError(built.error);
    const problem = await send(built.request, { keepOpen: true });
    if (problem) return;
    setDraft((d) => {
      const base = blank(spaceCurrency(space, home), space.today, d.measureId);
      if (view.kind === "result") return { ...base, measureId: d.measureId, on: d.on };
      if (view.kind === "cost") return { ...base, currency: d.currency };
      if (view.kind === "task") return { ...base, due: d.due };
      return base;
    });
    announced.current += 1;
    setAnnounce({ id: announced.current, text: `Saved ${built.name}.` });
    requestAnimationFrame(() => firstField.current?.focus());
  }

  function remove() {
    if (!editing || busy) return;
    void send({
      key: `remove:${editing.id}`,
      message: `Deleted ${label}.`,
      send: (opId) => spacesApi.removeItem(space.id, opId, editing.id),
    });
  }

  if (target.mode === "edit" && !editing) return null;

  // --- the add menu ---
  if (view.name === "choose") {
    const { used, rest } = kindsToOffer(space.items);
    const row = (k: ItemKind) => (
      <li key={k}>
        <button type="button" className="space-way" onClick={() => setView({ name: "form", kind: k, fromChoice: true })}>
          <span className="space-way-text">
            <strong>{KIND_WORDS[k].title}</strong>
            <span>{KIND_WORDS[k].caption}</span>
          </span>
          <Icon name="chevron" size={16} />
        </button>
      </li>
    );
    return (
      <Sheet title="Add to this space" as="form" onSubmit={save} onClose={onClose} initialFocus="dialog">
        {used.length > 0 && <ul className="space-ways">{used.map(row)}</ul>}
        {rest.length > 0 && (
          <>
            {used.length > 0 && <h3 className="space-ways-more">Other things to add</h3>}
            <ul className="space-ways">{rest.map(row)}</ul>
          </>
        )}
      </Sheet>
    );
  }

  // --- removing ---
  if (view.name === "delete" && editing) {
    const d = editing.data;
    const results = d.kind === "measure" ? space.items.filter((i) => i.data.kind === "result" && i.data.measure_id === editing.id).length : 0;
    const payments = d.kind === "cost" ? space.items.filter((i) => i.data.kind === "cost" && i.data.pays === editing.id).length : 0;
    const question =
      d.kind === "measure"
        ? `Delete ${label}${results ? ` and its ${results} ${results === 1 ? "result" : "results"}` : ""}? Undo brings them back.`
        : d.kind === "cost" && d.linked
          ? `Remove ${label} from this space? The spending it is linked to stays in your ledger.`
          : payments > 0
            ? `Delete ${label}? Its ${payments === 1 ? "payment stays" : `${payments} payments stay`} as spent ${payments === 1 ? "cost" : "costs"}. Undo brings it back.`
            : `Delete ${label}? Undo brings it back.`;
    return (
      <Sheet title="Delete" as="form" onSubmit={save} onClose={onClose} onBack={() => setView({ name: "form", kind: editing.kind, fromChoice: false })} backLabel="Back to the form">
        <ConfirmBox
          label={`Delete ${label}`}
          question={question}
          confirm="Delete"
          busy={busy}
          onConfirm={remove}
          onKeep={() => setView({ name: "form", kind: editing.kind, fromChoice: false })}
        />
        {error && <FormError>{error}</FormError>}
      </Sheet>
    );
  }

  // --- a form ---
  const k = view.name === "form" ? view.kind : kind;
  const back = view.name === "form" && view.fromChoice ? () => { setView({ name: "choose" }); setError(null); } : undefined;
  const logging = target.mode === "log";
  const title = editing ? `Change ${KIND_WORDS[k].title.replace(/^An? /, "").toLowerCase()}` : ADD_TITLE[k];
  const verb = editing ? "Save" : logging || k === "result" ? "Log result" : "Add";
  const noResultsYet = k === "result" && measures.length === 0;
  const result = k === "result" && measure ? resultField(measure) : null;
  const linked = editing?.data.kind === "cost" && editing.data.linked;
  const pays = editing?.data.kind === "cost" ? editing.data.pays : null;
  const plan = pays ? space.items.find((i) => i.id === pays) : undefined;
  const unit = editing && editing.data.kind === "measure" ? editing.data.unit : draft.unit;
  const canAddAnother = !editing && CAN_ADD_ANOTHER.has(k);

  return (
    <Sheet
      title={title}
      as="form"
      onSubmit={save}
      onClose={onClose}
      onBack={back}
      describedBy={error ? errorId : undefined}
      footer={
        <div className="space-sheet-foot">
          {editing && (
            <Button variant="danger" disabled={busy} onClick={() => { setError(null); setView({ name: "delete" }); }}>
              <Icon name="trash" size={16} />
              Delete
            </Button>
          )}
          {canAddAnother && (
            <Button variant="secondary" type="button" disabled={busy || noResultsYet} onClick={() => void saveAndAddAnother()}>
              Save and add another
            </Button>
          )}
          <Button type="submit" variant="primary" disabled={busy || noResultsYet}>
            {busy ? "Saving…" : verb}
          </Button>
        </div>
      }
    >
      <p className={announce ? "caption space-saved" : "sr-only"} role="status" aria-live="polite">
        {announce && <span key={announce.id}>{announce.text}</span>}
      </p>
      <div className="space-form">
        {k === "measure" && (
          <>
            <label className="field">
              Name
              <input className="input" maxLength={80} placeholder="5 km time" autoComplete="off" {...text("label")} />
            </label>
            {!editing ? (
              <Choice
                label="Counted as"
                value={draft.unit}
                options={(Object.keys(UNIT_WORDS) as UnitKind[]).map((u) => ({ value: u, label: { distance_time: "Time", count: "Count", amount: "Amount", number: "Number" }[u] }))}
                onChange={(u) => setDraft((d) => ({ ...d, unit: u, addsUp: u === "amount" }))}
              />
            ) : (
              <p className="caption space-hint">
                {UNIT_WORDS[unit]}
                {editing.data.kind === "measure" && editing.data.distance_m ? ` over ${formatKm(editing.data.distance_m)}` : ""}. The way it is counted stays once it has results.
              </p>
            )}
            {unit === "distance_time" && !editing && (
              <label className="field">
                Distance (km)
                <input className="input" inputMode="decimal" placeholder="2.4" autoComplete="off" {...text("km")} />
              </label>
            )}
            <label className="field">
              {unit === "distance_time" ? "Target time (optional)" : "Target (optional)"}
              <input
                className="input"
                inputMode={unit === "distance_time" ? "text" : unit === "count" ? "numeric" : "decimal"}
                placeholder={unit === "distance_time" ? "14:50" : unit === "count" ? "36" : "70"}
                autoComplete="off"
                {...text("target")}
              />
            </label>
            {unit === "amount" && !editing && (
              <label className="field">
                Currency
                <input className="input" maxLength={3} autoComplete="off" {...text("currency")} />
              </label>
            )}
            {unit === "number" && (
              <>
                <label className="field">
                  Unit (optional)
                  <input className="input" maxLength={12} placeholder="kg" autoComplete="off" {...text("unitLabel")} />
                </label>
                <Choice
                  label="Better when it is"
                  value={draft.better}
                  options={[{ value: "", label: "Not set" }, { value: "lower", label: "Lower" }, { value: "higher", label: "Higher" }]}
                  onChange={(b) => set("better", b)}
                />
              </>
            )}
            {(unit === "count" || unit === "amount") && !editing && (
              <Choice
                label="When you log more than one"
                value={draft.addsUp ? "adds" : "best"}
                options={[
                  { value: "adds", label: "Adds up" },
                  { value: "best", label: "Best one counts" },
                ]}
                onChange={(v) => set("addsUp", v === "adds")}
              />
            )}
          </>
        )}

        {k === "result" && (
          <>
            {measures.length > 1 && !logging && !editing && (
              <label className="field">
                Measure
                <select className="input" value={draft.measureId} onChange={(e) => set("measureId", e.target.value)}>
                  {measures.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.data.label}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {noResultsYet && <p className="state">Add a measure first, then log results against it.</p>}
            {summary && <Hint>{summary}</Hint>}
            {result && (
              <label className="field">
                {measure ? `${measure.label}: ${result.label.toLowerCase()}` : result.label}
                <input className="input" inputMode={result.inputMode} autoComplete="off" ref={setFirstField} {...text("value")} />
              </label>
            )}
            {result && <Hint>{result.hint}</Hint>}
            {result && (
              <>
                <Choice
                  label="Date"
                  value={dateChoice}
                  options={[
                    { value: "today", label: "Today" },
                    { value: "yesterday", label: "Yesterday" },
                    { value: "custom", label: "A date" },
                  ]}
                  onChange={(v) => {
                    setCustomDate(v === "custom");
                    if (v === "today") set("on", space.today);
                    else if (v === "yesterday") set("on", yesterday);
                  }}
                />
                {dateChoice === "custom" && <input className="input" type="date" aria-label="Date" max={space.today} {...text("on")} />}
              </>
            )}
          </>
        )}

        {k === "task" && (
          <>
            <label className="field">
              Task
              <input className="input" maxLength={80} autoComplete="off" ref={setFirstField} {...text("title")} />
            </label>
            <label className="field">
              Date (optional)
              <input className="input" type="date" {...text("due")} />
            </label>
            {editing && (
              <label className="check">
                <input type="checkbox" checked={draft.done} onChange={(e) => set("done", e.target.checked)} />
                Done
              </label>
            )}
          </>
        )}

        {k === "person" && (
          <>
            <label className="field">
              Name
              <input className="input" maxLength={60} autoComplete="off" ref={setFirstField} {...text("name")} />
            </label>
            <Choice
              label="Reply"
              value={draft.status}
              options={(Object.keys(STATUS_WORDS) as PersonStatus[]).map((s) => ({ value: s, label: STATUS_WORDS[s] }))}
              onChange={(s) => set("status", s)}
            />
            <label className="field">
              Note (optional)
              <textarea className="input" rows={2} maxLength={200} {...text("note")} />
            </label>
          </>
        )}

        {k === "cost" && (
          <>
            <label className="field">
              What it is for
              <input className="input" maxLength={80} autoComplete="off" ref={setFirstField} {...text("label")} />
            </label>
            {linked ? (
              <Hint>
                This cost is linked to your ledger, so its amount comes from there. Change the amount in the ledger.
                {plan ? ` It is a payment towards ${labelOf(plan, space.items)}.` : ""}
              </Hint>
            ) : (
              <div className="space-form-row">
                <label className="field">
                  Amount
                  <input className="input" inputMode="decimal" placeholder="120" autoComplete="off" {...text("amount")} />
                </label>
                <label className="field">
                  Currency
                  <input className="input" maxLength={3} autoComplete="off" {...text("currency")} />
                </label>
              </div>
            )}
            {editing && !linked && <CostPayments pay={space.plans?.[editing.id]} settled={draft.settled} onSettled={(v) => set("settled", v)} />}
          </>
        )}

        {k === "note" && (
          <label className="field">
            Note
            <textarea className="input" rows={4} maxLength={2000} ref={setFirstField} {...text("text")} />
          </label>
        )}

        {error && <FormError id={errorId}>{error}</FormError>}
      </div>
    </Sheet>
  );
}
