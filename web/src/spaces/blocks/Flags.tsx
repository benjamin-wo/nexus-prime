import { spring, useChanges } from "../motion/effects";
import { useFlip } from "../motion/flip";
import { useEnter } from "../motion/hooks";
import type { BlockProps, FlagsData } from "../types";
import "./flags.css";

/**
 * Flags (ADR 0009, plan step 1.7): what's next, and when? Dated tasks as bunting on a string, three to
 * a row, each flag carrying its day of the month. In date order, as the server sends them.
 *
 *   ahead    a solid flag in one of the band's marks
 *   today    the same inside a double ring, swaying, with a "Today" tag in words
 *   overdue  a hollow flag with a heavy outline hanging crooked, with an "Overdue" tag in words
 *
 * No state relies on colour alone: a mark can be dark in some bands, so overdue is hollow and today
 * is ringed rather than being told apart by a fill.
 *   done     an outline with a tick, and "Done"
 *
 * Tasks with no date sit in a small "No date" list under the string, in the order they were added, each
 * opening its item, so an undated task never disappears from the block.
 *
 * The shapes are decoration; the state, the date and the label are all text. A flag is a button that
 * opens the item when the page gave the block an `onAction`, and plain text when it did not.
 *
 * Motion (shows what changed): a flag that becomes done springs its tick in; a flag that changes place slides there,
 * and one that is new drops in with a spring (FLIP, transform only); the flag for today swings once as the block first
 * comes into view. Nothing of it under reduced motion, and nothing loops.
 */

type Flag = FlagsData["flags"][number];

const STATE_WORD: Record<Flag["state"], string | null> = {
  done: "Done",
  overdue: "Overdue",
  today: "Today",
  ahead: null,
};

/** The day of the month, read off the ISO date's own digits; no date is worked out here. */
function dayOf(iso: string): string {
  const m = /^\d{4}-\d{2}-(\d{2})/.exec(iso);
  return m ? String(Number(m[1])) : "";
}

/** One flag's share of the string. Cells meet edge to edge, so the string runs on across the row. */
function Pennant({ state, day, slot, first, last }: { state: Flag["state"] | "ghost"; day: string; slot: 1 | 2 | 3; first: boolean; last: boolean }) {
  const startX = first ? 6 : 0;
  const startY = first ? 8 : 12;
  const endX = last ? 114 : 120;
  const endY = last ? 8 : 12;
  return (
    <svg className="flags-svg" viewBox="0 0 120 92" aria-hidden="true" focusable="false" data-slot={slot} data-state={state}>
      <path className="flags-string" d={`M${startX} ${startY}Q60 22 ${endX} ${endY}`} />
      <g className="flags-hang">
        {state === "today" && (
          <>
            <path className="flags-halo" d="M26 17H94L60 88Z" />
            <path className="flags-gap" d="M26 17H94L60 88Z" />
          </>
        )}
        <path className="flags-cloth" d="M26 17H94L60 88Z" />
        {state === "done" && <path className="flags-tick" d="M49 38l8 8 15-17" />}
        {(state === "ahead" || state === "today" || state === "overdue") && (
          <text className="flags-day" x="60" y="48" textAnchor="middle">
            {day}
          </text>
        )}
      </g>
    </svg>
  );
}

/** Tasks with no date: a small list under the string so they never vanish, each opening its item. */
function Undated({ tasks, onAction }: { tasks: FlagsData["undated"]; onAction: BlockProps<"flags">["onAction"] }) {
  if (tasks.length === 0) return null;
  return (
    <div className="flags-undated">
      <p className="flags-undated-title">No date</p>
      <ul className="flags-undated-list">
        {tasks.map((t) => {
          const body = (
            <>
              {t.done && (
                <svg viewBox="0 0 16 16" aria-hidden="true" focusable="false" className="flags-tag-icon">
                  <path d="M3 8.5l3.2 3.2L13 4.5" />
                </svg>
              )}
              <span className="flags-undated-label">{t.label}</span>
              {t.done && <span className="flags-undated-done">Done</span>}
            </>
          );
          return (
            <li key={t.itemId} data-undated={t.itemId} data-done={t.done ? "" : undefined}>
              {onAction ? (
                <button type="button" className="flags-undated-hit" onClick={() => onAction({ name: "open_item", itemId: t.itemId })}>
                  {body}
                </button>
              ) : (
                <div className="flags-undated-hit">{body}</div>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

export function Flags({ data, onAction }: BlockProps<"flags">) {
  const { flags, undated } = data;

  const [rootRef, enter] = useEnter<HTMLDivElement>();
  useFlip(rootRef, { arrive: true, easing: "out" });
  // A task that is newly done springs its tick in, whether it has a date or not.
  const states = new Map<string, string>([
    ...flags.map((f) => [f.itemId, f.state === "done" ? "done" : "open"] as [string, string]),
    ...undated.map((t) => [t.itemId, t.done ? "done" : "open"] as [string, string]),
  ]);
  useChanges(states, (key, _was, now) => {
    if (now !== "done") return;
    const cell = Array.from(rootRef.current?.querySelectorAll<HTMLElement>("[data-flip], [data-undated]") ?? []).find(
      (el) => el.dataset.flip === key || el.dataset.undated === key,
    );
    spring(cell?.querySelector(".flags-tick, .flags-tag-icon") ?? null);
  });

  if (flags.length === 0) {
    return (
      <div className="flags flags-empty" ref={rootRef} data-enter={enter}>
        <ul className="flags-grid" aria-hidden="true">
          {[1, 2, 3].map((slot) => (
            <li className="flags-cell" key={slot}>
              <div className="flags-pic">
                <Pennant state="ghost" day="" slot={slot as 1 | 2 | 3} first={slot === 1} last={slot === 3} />
              </div>
            </li>
          ))}
        </ul>
        <p className="flags-none">No dated jobs yet</p>
        <Undated tasks={undated} onAction={onAction} />
      </div>
    );
  }

  return (
    <div className="flags" ref={rootRef} data-enter={enter}>
      <ul className="flags-grid">
        {flags.map((flag, i) => {
          const slot = ((i % 3) + 1) as 1 | 2 | 3;
          const first = i % 3 === 0;
          const last = i % 3 === 2 || i === flags.length - 1;
          const word = STATE_WORD[flag.state];
          const body = (
            <>
              <span className="flags-pic">
                <Pennant state={flag.state} day={dayOf(flag.date)} slot={slot} first={first} last={last} />
              </span>
              <span className="flags-label">{flag.label}</span>
              {word && (
                <span className="flags-tag" data-state={flag.state}>
                  {flag.state === "done" && (
                    <svg viewBox="0 0 16 16" aria-hidden="true" focusable="false" className="flags-tag-icon">
                      <path d="M3 8.5l3.2 3.2L13 4.5" />
                    </svg>
                  )}
                  {word}
                </span>
              )}
              <span className="flags-when">{flag.dateText}</span>
              {flag.state !== "today" && flag.state !== "done" && <span className="flags-when">{flag.whenText}</span>}
            </>
          );
          return (
            <li
              className="flags-cell"
              key={flag.itemId}
              data-flip={flag.itemId}
              data-state={flag.state}
            >
              {onAction ? (
                <button type="button" className="flags-hit" onClick={() => onAction({ name: "open_item", itemId: flag.itemId })}>
                  {body}
                </button>
              ) : (
                <div className="flags-hit">{body}</div>
              )}
            </li>
          );
        })}
      </ul>
      <Undated tasks={undated} onAction={onAction} />
    </div>
  );
}
