import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Fragment, type FormEvent, useState } from "react";

import { api, type Budget, type BudgetMonth, type Category, type Me } from "../api";
import { CategoryTransactions } from "../components/CategoryTransactions";
import { LoadError } from "../components/LoadError";
import { level } from "../components/PastBudgets";
import { Button, Figure, Section } from "../components/ui";
import { formatMoney, isoDay } from "../format";
import { currentMonth, type MonthKey, monthLabel } from "../months";
import { useCategorySwatch } from "../useCategorySwatch";

import "./money.css";

/** This month so far, as budgets count it, in the user's timezone. */
function thisMonth(timezone: string): { start: string; end: string } {
  const end = isoDay(new Date().toISOString(), timezone);
  return { start: `${end.slice(0, 8)}01`, end };
}

/** One month's own limit for a budget, instead of the usual one: "Usual SGD 600 · December 2026
 * SGD 900", with Set for / Change for and Use usual, and the other months that have their own. */
export function MonthLimit({ budget, month, onChanged }: { budget: Budget; month: MonthKey; onChanged: () => void }) {
  const [editing, setEditing] = useState(false);
  const [amount, setAmount] = useState("");
  const [error, setError] = useState<string | null>(null);
  const label = monthLabel(month);
  const others = (budget.override_months ?? []).map((d) => d.slice(0, 7)).filter((m) => m !== month);

  async function save(event: FormEvent) {
    event.preventDefault();
    setError(null);
    try {
      await api(`/budgets/${budget.id}/months/${month}`, { method: "PUT", body: { amount: amount.trim() } });
      setEditing(false);
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't save");
    }
  }

  async function clear() {
    setError(null);
    try {
      await api(`/budgets/${budget.id}/months/${month}`, { method: "DELETE" });
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't save");
    }
  }

  return (
    <div className="budget-month-limit">
      {budget.overridden && (
        <p className="caption">
          Usual {formatMoney(budget.usual_limit)} · {label} {formatMoney(budget.limit)}
        </p>
      )}
      {!editing && (
        <span className="quick">
          <Button
            variant="text"
            onClick={() => {
              setAmount(String(Number(budget.limit.amount)));
              setEditing(true);
            }}
          >
            {budget.overridden ? `Change for ${label}` : `Set for ${label}`}
          </Button>
          {budget.overridden && (
            <Button variant="text" onClick={clear}>
              Use usual
            </Button>
          )}
        </span>
      )}
      {editing && (
        <form className="budget-edit" onSubmit={save} aria-label={`Limit for ${label}`}>
          <label className="field">
            Limit for {label} ({budget.limit.currency})
            <input
              className="input"
              inputMode="decimal"
              value={amount}
              onChange={(e) => setAmount(e.target.value)}
              autoFocus
            />
          </label>
          <span className="quick">
            <Button type="submit" variant="primary">
              Save
            </Button>
            <Button onClick={() => setEditing(false)}>Cancel</Button>
          </span>
        </form>
      )}
      {others.length > 0 && <p className="caption">Own limit also for {others.map(monthLabel).join(", ")}</p>}
      {error && (
        <p className="error-text" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

/** The budgets of a month still ahead, for setting its limits: nothing is spent yet. */
export function NextMonthBudgets({ budgets, month, onChanged }: { budgets: Budget[]; month: MonthKey; onChanged: () => void }) {
  if (budgets.length === 0) return <p className="state">No budgets set.</p>;
  return (
    <ul className="budgets" aria-label={`Budgets for ${monthLabel(month)}`}>
      {budgets.map((b) => (
        <li className="budget" key={b.id}>
          <div className="budget-head">
            <h3 className="wrap">{b.name}</h3>
            <span className="num">{formatMoney(b.limit)}</span>
          </div>
          {!b.overridden && <p className="caption">The usual limit</p>}
          <MonthLimit budget={b} month={month} onChanged={onChanged} />
        </li>
      ))}
    </ul>
  );
}

function BudgetRow({
  budget,
  timezone,
  month,
  onChanged,
}: {
  budget: Budget;
  timezone: string;
  month: MonthKey;
  onChanged: () => void;
}) {
  // The category's own colour, the same as everywhere else; a budget that is close or over keeps its status colour.
  const swatch = useCategorySwatch()(budget.name);
  const [editing, setEditing] = useState(false);
  const [showing, setShowing] = useState(false);
  const [amount, setAmount] = useState(String(Number((budget.usual_limit ?? budget.limit).amount)));
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const state = level(budget.percent);
  const over = Number(budget.remaining.amount) < 0;

  async function save(event: FormEvent) {
    event.preventDefault();
    setError(null);
    try {
      await api("/budgets", { method: "PUT", body: { category_id: budget.category_id, amount: amount.trim() } });
      setEditing(false);
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't save");
    }
  }

  async function remove() {
    await api(`/budgets/${budget.id}`, { method: "DELETE" });
    onChanged();
  }

  const remainingText = over
    ? `Over by ${formatMoney({ ...budget.remaining, amount: String(-Number(budget.remaining.amount)) })}`
    : `${formatMoney(budget.remaining)} left`;

  return (
    <li className="budget">
      <div className="budget-head">
        <h3 className="wrap">{budget.name}</h3>
        <span className="num">
          {formatMoney(budget.spent)} <span className="muted">of {formatMoney(budget.limit)}</span>
        </span>
      </div>
      <div
        className={`meter meter-${state}${state === "ok" ? ` meter-${swatch}` : ""}`}
        role="meter"
        aria-label={`${budget.name} budget used`}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.min(budget.percent, 100)}
        aria-valuetext={`${budget.percent}% used`}
      >
        <span style={{ width: `${Math.min(budget.percent, 100)}%` }} />
      </div>
      <div className="budget-foot">
        <span className={`caption budget-state-${state}`}>
          {budget.percent}% used · {remainingText}
        </span>
        {!editing && !confirming && (
          <span className="quick">
            <Button
              variant="text"
              aria-expanded={showing}
              aria-controls={`budget-tx-${budget.id}`}
              onClick={() => setShowing(!showing)}
            >
              {showing ? "Hide transactions" : "Transactions"}
            </Button>
            <Button variant="text" onClick={() => setEditing(true)}>
              Change
            </Button>
            <Button variant="text" onClick={() => setConfirming(true)}>
              Remove
            </Button>
          </span>
        )}
        {confirming && (
          <span className="quick">
            <span>Remove this budget?</span>
            <Button variant="danger" onClick={remove}>
              Remove
            </Button>
            <Button onClick={() => setConfirming(false)}>Keep</Button>
          </span>
        )}
      </div>
      <MonthLimit budget={budget} month={month} onChanged={onChanged} />
      {showing && (
        <CategoryTransactions
          id={`budget-tx-${budget.id}`}
          name={budget.name}
          timezone={timezone}
          pick={{ category: budget.category_id ?? undefined, ...thisMonth(timezone) }}
        />
      )}
      {budget.unconverted.length > 0 && (
        <p className="caption">Not counted, no exchange rate yet: {budget.unconverted.map(formatMoney).join(", ")}</p>
      )}
      {editing && (
        <form className="budget-edit" onSubmit={save}>
          <label className="field">
            Usual monthly limit ({budget.limit.currency})
            <input
              className="input"
              inputMode="decimal"
              value={amount}
              onChange={(e) => setAmount(e.target.value)}
              autoFocus
            />
          </label>
          <span className="quick">
            <Button type="submit" variant="primary">
              Save
            </Button>
            <Button onClick={() => setEditing(false)}>Cancel</Button>
          </span>
          {error && (
            <p className="error-text" role="alert">
              {error}
            </p>
          )}
        </form>
      )}
    </li>
  );
}

/** This month so far, and what's still to come: spending plus transfers to your wallets,
 * then what's left to spend after the month's bills, next to what's left of the overall
 * budget (the lower of the two is marked). */
function MonthPlan({ plan }: { plan: BudgetMonth }) {
  const tighter = plan.budget_left ? plan.tighter : null;
  const watch = (which: "budget" | "left_to_spend") =>
    tighter === which ? <span className="badge badge-watch">Watch this</span> : null;
  return (
    <div className="month-plan">
      <div className="month-figures" role="group" aria-label="This month">
        <Figure
          size="sm"
          role="group"
          aria-label="Total spent"
          className="month-figure"
          label="Total spent"
          value={formatMoney(plan.total_out)}
          extra="spending plus transfers to your wallets"
        />
        <Figure
          size="sm"
          role="group"
          aria-label="Left to spend"
          className={`month-figure${tighter === "left_to_spend" ? " month-watch" : ""}`}
          label={<>Left to spend {watch("left_to_spend")}</>}
          value={formatMoney(plan.left_to_spend)}
          extra={`after what's still due this month (${formatMoney(plan.still_due_out)})`}
        />
        {plan.budget_left && (
          <Figure
            size="sm"
            role="group"
            aria-label="Budget left"
            className={`month-figure${tighter === "budget" ? " month-watch" : ""}`}
            label={<>Budget left {watch("budget")}</>}
            value={formatMoney(plan.budget_left)}
            extra={
              plan.budget_left_after_due && Number(plan.spending_due.amount) > 0
                ? `of your overall budget · ${formatMoney(plan.budget_left_after_due)} after bills due`
                : "of your overall budget"
            }
          />
        )}
      </div>
      {plan.plan_warning && (
        <p className="callout" role="note">
          {plan.plan_warning}
        </p>
      )}
      {plan.skipped.length > 0 && (
        <p className="caption">Left out, no amount or rate yet: {plan.skipped.join(", ")}</p>
      )}
    </div>
  );
}

export function BudgetsSection({ me }: { me: Me }) {
  const client = useQueryClient();
  const budgets = useQuery({ queryKey: ["budgets"], queryFn: () => api<Budget[]>("/budgets") });
  // Under "budgets" so every change to a budget refreshes it too. It never holds the list back.
  const month = useQuery({ queryKey: ["budgets", "month"], queryFn: () => api<BudgetMonth>("/budgets/month") });
  const categories = useQuery({ queryKey: ["categories"], queryFn: () => api<Category[]>("/categories") });
  const [target, setTarget] = useState("");
  const [amount, setAmount] = useState("");
  const [error, setError] = useState<string | null>(null);
  const home = me.user.home_currency;
  const thisMonthKey = currentMonth(me.user.timezone);
  // With none yet, the page is just a short invitation to set one.
  const none = budgets.data?.length === 0;

  const hasOverall = Boolean(budgets.data?.some((b) => b.category_id === null));
  const taken = new Set(budgets.data?.map((b) => b.category_id ?? "overall"));
  const options = [
    ...(taken.has("overall") ? [] : [{ value: "overall", label: "All spending" }]),
    ...(categories.data ?? []).filter((c) => !taken.has(c.id)).map((c) => ({ value: c.id, label: c.name })),
  ];
  const chosen = target && options.some((o) => o.value === target) ? target : (options[0]?.value ?? "");

  function refresh() {
    void client.invalidateQueries({ queryKey: ["budgets"] });
  }

  async function add(event: FormEvent) {
    event.preventDefault();
    setError(null);
    try {
      await api("/budgets", {
        method: "PUT",
        body: { category_id: chosen === "overall" ? null : chosen, amount: amount.trim() },
      });
      setAmount("");
      setTarget("");
      refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't save");
    }
  }

  return (
    <Section
      id="budgets"
      title="Budgets"
      action={!none ? <span className="caption">Monthly in {home} · alerts at 50/80/100%</span> : undefined}
    >
      {budgets.isLoading && <p className="state">Loading…</p>}
      {budgets.isError && <LoadError message="Couldn't load budgets." query={budgets} />}
      {none && (
        <div className="empty-state">
          <h3>Set a monthly limit</h3>
          <p className="empty-line">Nexus will tell you when you are getting close.</p>
        </div>
      )}
      {!none && !hasOverall && month.data && budgets.data && <MonthPlan plan={month.data} />}
      {budgets.data && budgets.data.length > 0 && (
        <ul className="budgets">
          {budgets.data.map((b) => (
            <Fragment key={b.id}>
              <BudgetRow budget={b} timezone={me.user.timezone} month={thisMonthKey} onChanged={refresh} />
              {b.category_id === null && month.data && (
                <li className="budget-month">
                  <MonthPlan plan={month.data} />
                </li>
              )}
            </Fragment>
          ))}
        </ul>
      )}
      {/* With the list failed, "taken" is unknown: offering to add one could replace a budget that is there. */}
      {!budgets.isError && options.length > 0 && (
        <form className="budget-add plan-add" onSubmit={add} aria-label="Add a budget">
          <label className="field">
            {none ? "Category" : "Budget for"}
            <select className="input" value={chosen} onChange={(e) => setTarget(e.target.value)}>
              {options.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            Monthly limit ({home})
            <input
              className="input"
              inputMode="decimal"
              placeholder="400"
              value={amount}
              onChange={(e) => setAmount(e.target.value)}
              required
            />
          </label>
          <Button type="submit" variant="primary" disabled={!amount.trim()}>
            {none ? "Set limit" : "Add budget"}
          </Button>
        </form>
      )}
      {error && (
        <p className="error-text" role="alert">
          {error}
        </p>
      )}
    </Section>
  );
}
