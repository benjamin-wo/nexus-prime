import { type FormEvent, useId, useState } from "react";

import { type SpaceDetail, spacesApi } from "../../api/spaces";
import { ConfirmBox } from "../../components/ConfirmBox";
import { Icon } from "../../components/Icon";
import { Sheet } from "../../components/Sheet";
import { Button } from "../../components/ui";
import { LookDot } from "../../spaces/LookDot";
import { LOOKS, type Look } from "../../spaces/types";
import { FormError, Hint, type Submit } from "./fields";
import { parseNumber, plainNumber, shortDate } from "./items";

/** What the page menu is showing: the list of changes, or the one being made. */
export type PageView = "menu" | "title" | "goal" | "budget" | "look" | "delete";

export const LOOK_WORDS: Record<Look, { name: string; colours: string }> = {
  track: { name: "Track", colours: "Red, gold and cream" },
  party: { name: "Party", colours: "Plum, orange and mint" },
};

/**
 * The page menu of a space: rename it, set its goal date or budget, change its look, archive it or delete it. It is
 * one sheet with a view for each, never a sheet over a sheet. An archived space is read-only, so its menu has only the
 * way to delete it (Restore is on the page).
 */
export function PageSheet({
  space,
  currency,
  start = "menu",
  onClose,
  submit,
  onDelete,
}: {
  space: SpaceDetail;
  /** The currency a budget starts in. */
  currency: string;
  start?: PageView;
  onClose: () => void;
  submit: Submit;
  /** Deletes the space; resolves to the sentence to show when it could not be done. */
  onDelete: () => Promise<string | null>;
}) {
  const [view, setView] = useState<PageView>(start);
  const [title, setTitle] = useState(space.title);
  const [goal, setGoal] = useState(space.goal_date ?? "");
  const [amount, setAmount] = useState(space.budget ? plainNumber(space.budget.amount) : "");
  const [money, setMoney] = useState(space.budget?.currency ?? currency);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const errorId = useId();
  const archived = space.status === "archived";

  const go = (next: PageView) => {
    setError(null);
    setView(next);
  };

  async function send(request: Parameters<Submit>[0]) {
    setBusy(true);
    setError(null);
    const problem = await submit(request);
    if (problem) {
      setError(problem);
      setBusy(false);
    }
  }

  const patch = (changes: Parameters<typeof spacesApi.patch>[3], message: string) =>
    send({ key: `patch:${JSON.stringify(changes)}`, message, send: (opId) => spacesApi.patch(space.id, opId, space.version, changes) });

  async function remove() {
    setBusy(true);
    setError(null);
    const problem = await onDelete();
    if (problem) {
      setError(problem);
      setBusy(false);
    }
  }

  function save(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    if (view === "title") {
      const next = title.trim().replace(/\s+/g, " ");
      if (!next || next.length > 60) return setError("A title is 1 to 60 characters.");
      if (next === space.title) return onClose();
      void patch({ title: next }, `Renamed to ${next}.`);
    } else if (view === "goal") {
      if ((goal || null) === space.goal_date) return onClose();
      void patch({ goal_date: goal || null }, goal ? `Goal date set to ${shortDate(goal)}.` : "Goal date removed.");
    } else if (view === "budget") {
      const parsed = parseNumber(amount);
      if (parsed === null || Number(parsed) <= 0) return setError("Type the budget as an amount above 0, like 1500.");
      const code = money.trim().toUpperCase();
      if (!/^[A-Z]{3}$/.test(code)) return setError("Type the currency as three letters, like SGD.");
      void patch({ budget: { amount: parsed, currency: code } }, `Budget set to ${code} ${parsed}.`);
    }
  }

  const heading: Record<PageView, string> = {
    menu: "This space",
    title: "Rename",
    goal: "Goal date",
    budget: "Budget",
    look: "Change look",
    delete: "Delete this space",
  };

  const row = (label: string, value: string, to: PageView) => (
    <li>
      <button type="button" className="space-way" onClick={() => go(to)}>
        <span className="space-way-text">
          <strong>{label}</strong>
          <span>{value}</span>
        </span>
        <Icon name="chevron" size={16} />
      </button>
    </li>
  );

  const body = () => {
    switch (view) {
      case "menu":
        return (
          <ul className="space-ways">
            {!archived && row("Rename", space.title, "title")}
            {!archived && row("Goal date", space.goal_date ? shortDate(space.goal_date) : "None", "goal")}
            {!archived && row("Budget", space.budget ? `${space.budget.currency} ${plainNumber(space.budget.amount)}` : "None", "budget")}
            {!archived && row("Change look", LOOK_WORDS[space.look].name, "look")}
            {!archived && (
              <li>
                <button
                  type="button"
                  className="space-way"
                  disabled={busy}
                  onClick={() => void send({ key: "archive", message: `Archived ${space.title}.`, send: (opId) => spacesApi.archive(space.id, opId) })}
                >
                  <span className="space-way-text">
                    <strong>Archive</strong>
                    <span>Keep it, read-only, and bring it back any time.</span>
                  </span>
                </button>
              </li>
            )}
            <li>
              <button type="button" className="space-way space-way-danger" onClick={() => go("delete")}>
                <span className="space-way-text">
                  <strong>Delete</strong>
                  <span>Remove it for good.</span>
                </span>
              </button>
            </li>
          </ul>
        );
      case "title":
        return (
          <label className="field">
            Title
            <input className="input" value={title} maxLength={60} autoComplete="off" onChange={(e) => setTitle(e.target.value)} />
          </label>
        );
      case "goal":
        return (
          <>
            <label className="field">
              Date
              <input className="input" type="date" value={goal} onChange={(e) => setGoal(e.target.value)} />
            </label>
            <Hint>The page counts down to it.</Hint>
          </>
        );
      case "budget":
        return (
          <>
            <div className="space-form-row">
              <label className="field">
                Amount
                <input className="input" inputMode="decimal" value={amount} placeholder="1500" autoComplete="off" onChange={(e) => setAmount(e.target.value)} />
              </label>
              <label className="field">
                Currency
                <input className="input" value={money} maxLength={3} autoComplete="off" onChange={(e) => setMoney(e.target.value)} />
              </label>
            </div>
            <Hint>Costs here are counted against it. It must be in the currency of the costs.</Hint>
          </>
        );
      case "look":
        return (
          <div className="space-looks" role="radiogroup" aria-label="Look">
            {LOOKS.map((l) => (
              <button
                key={l}
                type="button"
                role="radio"
                aria-checked={space.look === l}
                className="space-way"
                disabled={busy}
                onClick={() => (l === space.look ? onClose() : void patch({ look: l }, `Look changed to ${LOOK_WORDS[l].name}.`))}
              >
                <LookDot look={l} />
                <span className="space-way-text">
                  <strong>{LOOK_WORDS[l].name}</strong>
                  <span>{LOOK_WORDS[l].colours}</span>
                </span>
                {space.look === l && <Icon name="check" size={18} />}
              </button>
            ))}
          </div>
        );
      case "delete":
        return (
          <ConfirmBox
            label={`Delete ${space.title}`}
            question={`Delete ${space.title}? Its tasks, people, notes and results go with it and can't be brought back. Spending linked from your ledger stays in the ledger.`}
            confirm="Delete space"
            busy={busy}
            onConfirm={() => void remove()}
            onKeep={() => go("menu")}
          />
        );
    }
  };

  const form = view === "title" || view === "goal" || view === "budget";
  return (
    <Sheet
      title={heading[view]}
      as="form"
      onSubmit={save}
      onClose={onClose}
      onBack={view === "menu" ? undefined : () => go("menu")}
      initialFocus={view === "menu" ? "dialog" : undefined}
      describedBy={error ? errorId : undefined}
      footer={
        form ? (
          <div className="space-sheet-foot">
            {view === "goal" && space.goal_date && (
              <Button variant="text" disabled={busy} onClick={() => void patch({ goal_date: null }, "Goal date removed.")}>
                Remove the date
              </Button>
            )}
            {view === "budget" && space.budget && (
              <Button variant="text" disabled={busy} onClick={() => void patch({ budget: null }, "Budget removed.")}>
                Remove the budget
              </Button>
            )}
            <Button type="submit" variant="primary" disabled={busy}>
              {busy ? "Saving…" : "Save"}
            </Button>
          </div>
        ) : undefined
      }
    >
      <div className="space-form">
        {body()}
        {error && <FormError id={errorId}>{error}</FormError>}
      </div>
    </Sheet>
  );
}
