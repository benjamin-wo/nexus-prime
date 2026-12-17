import { useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";

import { api, type Money } from "../api";
import { Button, Figure, Row, RowList } from "../components/ui";
import { coverDates, formatChange, formatMoney, formatPercent, formatShortDate } from "../format";
import { healthApi, healthKey } from "../health/api";
import { inUnit } from "../health/bodyFormat";
import { useWeight, useWeightUnit } from "../health/bodyHooks";
import { ESTIMATE_DISCLAIMER } from "../health/estimateNote";
import { useCategorySwatch } from "../useCategorySwatch";
import type {
  BudgetsFigures,
  EntryFigures,
  OutlookFigures,
  PortfolioFigures,
  RecordsFigures,
  SpendingFigures,
  TodayFigures,
  TripFigures,
  TripPlanFigures,
  WeightFigures,
  WorkoutFigures,
} from "./types";

// One small component per kind of view, from Paper's blocks only: Figure, Row and Button, with a tiny chart
// where it adds something. The focus view is a little larger (a big figure, more rows); the others are compact.
// Figures are never worked out here: they are what the server sent.

export type KindProps<T> = { figures: T; focus: boolean; open: () => void };

const money = (value: Money | null | undefined) => (value ? formatMoney(value) : "—");
const upper = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
const group = (v: string) => Math.round(Number(v)).toLocaleString("en-US");
const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** The headline figure: a full one for the focus view, a small one for the rest. */
function Headline({ focus, label, value, extra }: { focus: boolean; label: string; value: string; extra?: ReactNode }) {
  return <Figure size={focus ? "lg" : "sm"} label={label} value={value} extra={extra} />;
}

/** A line of values as a sparkline: marks only, the words next to it say what it shows. */
function Spark({ values, label }: { values: number[]; label: string }) {
  if (values.length < 2) return null;
  const lo = Math.min(...values);
  const span = Math.max(...values) - lo || 1;
  const points = values.map((v, i) => `${((i / (values.length - 1)) * 100).toFixed(1)},${(22 - ((v - lo) / span) * 20).toFixed(1)}`).join(" ");
  return (
    <svg className="vc-spark" viewBox="0 0 100 24" preserveAspectRatio="none" role="img" aria-label={label}>
      <polyline points={points} fill="none" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

/** Money in against money out, as two bars to one scale. */
function InOut({ received, spent }: { received: Money | null; spent: Money | null }) {
  const a = Number(received?.amount ?? 0);
  const b = Number(spent?.amount ?? 0);
  const top = Math.max(a, b);
  if (top <= 0) return null;
  return (
    <div className="vc-inout" role="img" aria-label={`Received ${money(received)}, spent ${money(spent)}`}>
      <span className="vc-bar-line">
        <span className="vc-bar-label">In · {money(received)}</span>
        <span className="vc-in" style={{ width: `${(a / top) * 100}%` }} />
      </span>
      <span className="vc-bar-line">
        <span className="vc-bar-label">Out · {money(spent)}</span>
        <span className="vc-out" style={{ width: `${(b / top) * 100}%` }} />
      </span>
    </div>
  );
}

export function OutlookCard({ figures: f, focus }: KindProps<OutlookFigures>) {
  return (
    <>
      <Headline focus={focus} label={f.shortfall ? "Short at month end" : "Left at month end"} value={money(f.shortfall ?? f.overall)} />
      <InOut received={f.received} spent={f.spent} />
      <RowList aria-label="This month">
        <Row title="Received" trailing={money(f.received)} />
        <Row title="Spent" trailing={money(f.spent)} />
        {focus && f.headroom && <Row title="Room to spare" trailing={money(f.headroom)} />}
        {focus && f.shortfall && <Row title="Short by" trailing={<span className="error-text">{money(f.shortfall)}</span>} />}
      </RowList>
    </>
  );
}

/** A budget's state from the share used: close (80% and over) is rust text, over is red text. */
const budgetState = (percent: number) => (percent >= 100 ? "over" : percent >= 80 ? "warn" : "ok");

/** "Left to spend": a line per budget (name, what is left, a thin track filled in the budget's own earth
 * colour, and what was spent of the limit). Left and over are said in words; the colour is a second cue. */
export function BudgetsCard({ figures: f, focus }: KindProps<BudgetsFigures>) {
  const swatch = useCategorySwatch();
  const rows = f.budgets.slice(0, focus ? 6 : 4);
  if (f.count === 0) return <p className="muted">No budgets set for this month.</p>;
  return (
    <>
      <p className="vc-label">Left to spend</p>
      <ul className="vc-bud" aria-label="Budgets">
        {rows.map((b) => {
          const state = budgetState(b.percent);
          const left = b.left;
          const over = left ? Number(left.amount) < 0 : b.percent >= 100;
          const text = left
            ? over
              ? `${formatMoney({ ...left, amount: String(Math.abs(Number(left.amount))) })} over`
              : `${formatMoney(left)} left`
            : `${b.percent}% used`;
          return (
            <li key={b.name} className="vc-bud-row">
              <span className="vc-bud-name">{b.name}</span>
              <b className={`vc-bud-left vc-${state}`}>{text}</b>
              <span
                className="vc-track"
                role="meter"
                aria-label={`${b.name} budget used`}
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={Math.min(b.percent, 100)}
                aria-valuetext={`${b.percent}% used`}
              >
                <i className={swatch(b.name)} style={{ width: `${Math.min(b.percent, 100)}%` }} />
              </span>
              <span className="vc-bud-of">
                {money(b.spent)} of {money(b.limit)}
              </span>
            </li>
          );
        })}
      </ul>
      {f.count > rows.length && <p className="vc-more">{f.count - rows.length} more{f.over > 0 ? ` · ${plural(f.over, "budget")} over in all` : ""}</p>}
    </>
  );
}

/** Where it went: the month's total, one stacked bar in the earth colours and its legend. */
export function SpendingCard({ figures: f, focus }: KindProps<SpendingFigures>) {
  const swatch = useCategorySwatch();
  const total = f.categories.reduce((sum, c) => sum + Number(c.total?.amount ?? 0), 0);
  return (
    <>
      <Headline focus={focus} label="Spent" value={money(f.spent)} extra={plural(f.count, "entry", "entries")} />
      {total > 0 && (
        <div className="split-bar vc-split" aria-hidden="true">
          {f.categories.map((c) => (
            <span key={c.name} className={swatch(c.name)} style={{ flexGrow: (Number(c.total?.amount ?? 0) / total) * 100 }} />
          ))}
        </div>
      )}
      <ul className="vc-legend" aria-label="Spending by category">
        {f.categories.map((c) => (
          <li key={c.name}>
            <span className={`swatch ${swatch(c.name)}`} aria-hidden="true" />
            <span className="vc-legend-name">{c.name}</span>
            <span className="vc-legend-amount">{money(c.total)}</span>
          </li>
        ))}
      </ul>
    </>
  );
}

export function TripBudgetCard({ figures: f, focus }: KindProps<TripFigures>) {
  if (!f.budget) return <Row title="No budget set" sub={`Spent ${money(f.spent)}`} />;
  return (
    <>
      <Headline focus={focus} label="Left in the budget" value={money(f.left)} extra={f.percent !== null ? `${f.percent}% spent` : undefined} />
      <RowList aria-label="Trip money">
        <Row title="Budget" trailing={money(f.budget)} />
        <Row title="Spent" trailing={money(f.spent)} />
        {focus && f.to_spend && <Row title="Still to spend after bookings" trailing={money(f.to_spend)} />}
      </RowList>
    </>
  );
}

/** "Thu 21 Jan" for a YYYY-MM-DD, by the calendar (no timezone slip). */
const dayLabel = (iso: string) => {
  const p = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" }).formatToParts(new Date(`${iso}T00:00:00Z`));
  const get = (type: string) => p.find((x) => x.type === type)?.value ?? "";
  return `${get("weekday")} ${get("day")} ${get("month")}`;
};

/** A trip's plan: where and when, how much is planned, then the next days with their items. */
export function TripPlanCard({ figures: f, focus }: KindProps<TripPlanFigures>) {
  const counts = [`${plural(f.planned, "plan")} over ${plural(f.days, "day")}`, f.todos_open > 0 ? plural(f.todos_open, "to-do") : ""].filter(Boolean).join(" · ");
  const dates = coverDates(f.start, f.end);
  const next = f.next.slice(0, focus ? 3 : 2);
  return (
    <>
      <Row title={f.destination} sub={dates || undefined} />
      {f.planned === 0 ? <p className="muted">Nothing planned yet</p> : <p className="vc-label">{counts}</p>}
      {f.planned > 0 && next.length > 0 && (
        <RowList aria-label="Coming up">
          {next.map((d) => (
            <Row key={d.day} title={dayLabel(d.day)} sub={d.items.join(" · ")} />
          ))}
        </RowList>
      )}
      {f.shared_by && <p className="vc-label">Shared by {f.shared_by}</p>}
    </>
  );
}

/** The portfolio: with moves in the last session, the day's change big and a bar for each mover (red down, green
 * up, to one scale), then the totals; with none, the value and its rows. */
export function PortfolioCard({ figures: f, focus }: KindProps<PortfolioFigures>) {
  if (f.holdings === 0) return <p className="muted">No holdings yet.</p>;
  const movers = f.movers ?? [];
  if (f.day_change && movers.length > 0) {
    const biggest = Math.max(...movers.map((m) => Math.abs(Number(m.change_pct))));
    const way = Number(f.day_change.amount) < 0 ? "down" : "up";
    return (
      <>
        <Figure
          className={`vc-day vc-${way}`}
          label="Last session"
          value={formatChange(f.day_change)}
          extra={plural(f.holdings, "holding")}
        />
        <ul className="vc-mv" aria-label="Biggest moves">
          {movers.slice(0, focus ? 5 : 3).map((m) => {
            const pct = Number(m.change_pct);
            return (
              <li key={m.symbol} className="vc-mv-row">
                <span className="vc-mv-sym">{m.symbol}</span>
                <span className="vc-mv-track" aria-hidden="true">
                  <i className={pct < 0 ? "vc-down-bar" : "vc-up-bar"} style={{ width: `${biggest > 0 ? (Math.abs(pct) / biggest) * 100 : 0}%` }} />
                </span>
                <span className={`vc-mv-pct ${pct < 0 ? "vc-down" : "vc-up"}`}>{formatPercent(m.change_pct)}</span>
              </li>
            );
          })}
        </ul>
        <RowList aria-label="Portfolio">
          <Row title="Value" trailing={money(f.value)} />
          {f.gain && <Row title="Gain or loss" trailing={formatChange(f.gain)} />}
          {focus && f.cost && <Row title="Cost" trailing={money(f.cost)} />}
        </RowList>
      </>
    );
  }
  return (
    <>
      <Headline focus={focus} label="Value" value={money(f.value)} extra={plural(f.holdings, "holding")} />
      <RowList aria-label="Portfolio">
        {f.day_change && <Row title="Today" trailing={formatChange(f.day_change)} />}
        {f.gain && <Row title="Gain or loss" trailing={formatChange(f.gain)} />}
        {focus && f.cost && <Row title="Cost" trailing={money(f.cost)} />}
      </RowList>
    </>
  );
}

function workoutLine(w: WorkoutFigures): { title: string; sub?: string } {
  switch (w.state) {
    case "open":
      return { title: "Workout in progress", sub: "Pick up where you left off" };
    case "planned":
      return { title: w.routine ?? "Workout planned", sub: w.exercises ? plural(w.exercises, "exercise") : undefined };
    case "suggested":
      return {
        title: w.focus ? `Suggested: ${w.focus}` : "Suggested workout",
        sub: [w.exercises ? plural(w.exercises, "exercise") : null, w.minutes ? `about ${w.minutes} min` : null].filter(Boolean).join(" · ") || undefined,
      };
    default:
      return { title: "Rest day" };
  }
}

export function TodayCard({ figures: f, focus }: KindProps<TodayFigures>) {
  // Numbers-free mode: the server leaves the energy and protein out, and the card says so in words.
  const numbers = f.kcal != null;
  return (
    <>
      <RowList aria-label="Your day">
        <Row title="Meals" trailing={f.meals === 0 ? "None yet" : `${f.meals} logged`} />
        {numbers && (
          <Row
            title="Energy so far"
            sub={f.kcal_target ? `of about ${group(f.kcal_target)} kcal` : "A rough guide"}
            trailing={<span className="health-fig">about {group(f.kcal as string)} kcal</span>}
          />
        )}
        {numbers && focus && f.protein_g != null && <Row title="Protein so far" trailing={<span className="health-fig">about {group(f.protein_g)} g</span>} />}
        {f.workout && <Row title={workoutLine(f.workout).title} sub={workoutLine(f.workout).sub} />}
      </RowList>
      {numbers && f.estimated && <p className="caption">{ESTIMATE_DISCLAIMER}</p>}
    </>
  );
}

export function WeightCard({ figures: f, focus }: KindProps<WeightFigures>) {
  const unit = useWeightUnit();
  // The trend's points are the page's own read, shared through the cache; none in numbers-free mode.
  const weight = useWeight();
  const points = f.hidden ? [] : (weight.data?.points ?? []).map((p) => Number(p.trend_kg));
  if (f.hidden || !f.trend_kg) {
    return (
      <RowList aria-label="Weight trend">
        <Row title="Trend" trailing={upper(f.trend_words)} />
      </RowList>
    );
  }
  return (
    <>
      <Headline
        focus={focus}
        label="Trend weight"
        value={`${inUnit(f.trend_kg, unit)} ${unit}`}
        extra={[f.trend_words, f.kg_a_week ? `${inUnit(f.kg_a_week, unit)} ${unit} a week` : null].filter(Boolean).join(" · ")}
      />
      <Spark values={points} label={`Weight trend, ${f.trend_words}`} />
    </>
  );
}

export function WorkoutCard({ figures: f, open }: KindProps<WorkoutFigures>) {
  const client = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const line = workoutLine(f);
  const resume = f.state === "open";
  // Start is the page's own: today's routine (or none) through the same call, then the Gym page shows it.
  async function start() {
    setBusy(true);
    setError(null);
    try {
      if (f.state === "planned") {
        const today = await client.fetchQuery({ queryKey: [...healthKey.all, "today"], queryFn: healthApi.today, staleTime: 0 });
        if (!today.in_progress) await healthApi.startWorkout(today.routine?.id ?? null);
        await client.invalidateQueries({ queryKey: healthKey.all });
      }
      open();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't start the workout");
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <RowList aria-label="Workout">
        <Row title={line.title} sub={line.sub} />
      </RowList>
      {f.state !== "rest" && (
        <Button size="sm" variant="primary" disabled={busy} onClick={() => void start()}>
          {resume ? "Resume" : "Start"}
        </Button>
      )}
      {error && (
        <p className="error-text" role="alert">
          {error}
        </p>
      )}
    </>
  );
}

export function RecordsCard({ figures: f, focus }: KindProps<RecordsFigures>) {
  const unit = useWeightUnit();
  if (f.records.length === 0) return <p className="muted">No records yet. Finish a workout with weights to see them.</p>;
  return (
    <RowList aria-label="Records">
      {f.records.slice(0, focus ? 5 : 3).map((r) => (
        <Row
          key={r.exercise}
          title={r.exercise}
          sub={plural(r.sessions, "session")}
          trailing={r.heaviest_kg ? <span className="health-fig">{`${inUnit(r.heaviest_kg, unit)} ${unit}`}</span> : undefined}
        />
      ))}
    </RowList>
  );
}

export function TripsCard({ open }: { open: () => void }) {
  return (
    <RowList aria-label="Trips">
      <Row title="All your trips" onClick={open} />
    </RowList>
  );
}

const entryTitle = (f: EntryFigures) => f.merchant || f.note || (f.direction === "in" ? "Income" : f.category) || "Entry";

/** When an entry is for, as the server counted it in the user's own day: "today", "yesterday", else "5 Sep". */
const entryDay = (f: EntryFigures) => (f.days_ago === 0 ? "today" : f.days_ago === 1 ? "yesterday" : formatShortDate(f.date, "UTC"));

/** An entry Prime just logged: one row, as a confirmation and not a page (no heading, no Open). The merchant and
 * "Category · today" on the left, the amount and a small Undo on the right. Undo removes this entry (the same call
 * as the ledger's delete, which the server can restore) and the card then shows it struck through as undone. */
export function LoggedCard({ figures: f, onChanged }: { figures: EntryFigures; onChanged?: () => void }) {
  const client = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const title = entryTitle(f);
  const sub = [
    f.category ?? (f.direction === "in" ? "Money in" : null),
    entryDay(f),
    f.split && f.split.people.length > 0 ? `split with ${f.split.people.join(", ")}` : null,
  ]
    .filter(Boolean)
    .join(" · ");
  async function undo() {
    setBusy(true);
    setError(null);
    try {
      await api(`/transactions/${f.id}`, { method: "DELETE" });
      await client.invalidateQueries({ queryKey: ["view"] });
      onChanged?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't undo that");
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="vc-logged" aria-label={`Logged: ${title}`} data-undone={f.undone ? "true" : "false"}>
      <div className="vc-logged-what">
        <span className="vc-logged-title">{title}</span>
        <span className="vc-logged-sub">{sub}</span>
      </div>
      <div className="vc-logged-end" aria-live="polite">
        <span className="vc-logged-amt">
          {f.direction === "in" ? "+" : ""}
          {money(f.amount)}
        </span>
        {f.undone ? (
          <span className="vc-logged-undone">Undone</span>
        ) : (
          f.undoable && (
            <Button variant="text" size="xs" aria-label={`Undo ${title}`} disabled={busy} onClick={() => void undo()}>
              Undo
            </Button>
          )
        )}
      </div>
      {error && (
        <p className="error-text vc-logged-error" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}
