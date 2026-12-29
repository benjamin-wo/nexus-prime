import { useId, useState } from "react";
import type { CSSProperties, ReactNode } from "react";

import { lift, spring, useChanges } from "../motion/effects";
import { useFlip } from "../motion/flip";
import { useEnter } from "../motion/hooks";
import { RollingText } from "../motion/RollingText";
import type { BlockProps, ItemKind, ListData } from "../types";
import "./list.css";

/**
 * List (ADR 0009, plan step 1.7): plain rows for any kind of item, and the block every other block falls back to.
 *
 * It has to look chosen, not like an error, so each row is a small ticket: a round badge for its kind (a shape
 * of its own, so colour is never the only clue), a thick edge in the badge's colour, the title and a second line,
 * and the figure in a pill. A task's badge is its tick box. Past `visible` rows a "See all" button opens the rest
 * in place; it hands nothing up, because showing more is not a change to the space.
 *
 * Changes go up through `onAction` only: a tick is `toggle_task`, a tap on the row is `open_item`. Without
 * `onAction` the rows are plain text and there is nothing to tap.
 *
 * Motion (shows what changed): a task that is ticked springs its tick and its row lifts and settles; a row that
 * changes place slides there with a spring, and a new row drops in (FLIP, transform only); a row's figure is a
 * RollingText; the rows rise into place once as the block first comes into view. Nothing of it under reduced motion.
 */

type Row = ListData["rows"][number];
type Mark = 1 | 2 | 3;

/** Which of the look's three marks each kind takes, so a mixed list reads as three colours, not one. */
const MARK: Record<ItemKind, Mark> = { task: 1, result: 1, person: 2, measure: 2, cost: 3, note: 3 };
const KIND_WORD: Record<ItemKind, string> = {
  task: "Task",
  result: "Result",
  person: "Person",
  measure: "Measure",
  cost: "Cost",
  note: "Note",
};

/** One path per kind, drawn in a 24 by 24 box, stroked in the badge's own text colour. */
const GLYPH: Record<ItemKind, ReactNode> = {
  task: <path d="M5 12.5l4.5 4.5L19 7.5" />,
  result: (
    <>
      <circle cx="12" cy="13.5" r="6.5" />
      <path d="M12 13.5V9.5M9.5 3.5h5" />
    </>
  ),
  person: (
    <>
      <circle cx="12" cy="8" r="3.6" />
      <path d="M4.5 20.5c0-4 3.3-6.5 7.5-6.5s7.5 2.5 7.5 6.5" />
    </>
  ),
  measure: <path d="M3 8.5h18v7H3zM7 8.5v3.5M11 8.5v2.5M15 8.5v3.5M19 8.5v2.5" />,
  cost: (
    <>
      <path d="M3.5 12V4.5H11l9.5 9.5-6.5 6.5z" />
      <circle cx="8" cy="9" r="1.2" />
    </>
  ),
  note: <path d="M6 3.5h8.5L19 8v12.5H6zM9 12.5h7M9 16.5h7" />,
};

function Glyph({ kind }: { kind: ItemKind }) {
  return (
    <svg viewBox="0 0 24 24" width="24" height="24" aria-hidden="true" focusable="false" className="blk-list-glyph">
      {GLYPH[kind]}
    </svg>
  );
}

function Tick({ done }: { done: boolean }) {
  return (
    <span className="blk-list-tick" data-done={done}>
      {done && (
        <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" focusable="false" className="blk-list-glyph">
          {GLYPH.task}
        </svg>
      )}
    </span>
  );
}

function ListRow({ row, index, onAction }: { row: Row; index: number; onAction: BlockProps<"list">["onAction"] }) {
  const isTask = row.kind === "task";
  const done = isTask && row.done === true;
  const text = (
    <>
      <span className="blk-list-sr">
        {KIND_WORD[row.kind]}
        {done ? ", done" : ""}:{" "}
      </span>
      <span className="blk-list-text">
        <span className="blk-list-title">{row.title}</span>
        {row.detail && <span className="blk-list-detail">{row.detail}</span>}
      </span>
      {row.figure && (
        <span className="blk-list-figure">
          <RollingText text={row.figure.text} />
        </span>
      )}
    </>
  );
  return (
    <li
      className="blk-list-row"
      data-flip={row.itemId}
      data-kind={row.kind}
      data-mark={MARK[row.kind]}
      data-done={done}
      style={{ "--i": Math.min(index, 8) } as CSSProperties}
    >
      {isTask && onAction ? (
        <button
          type="button"
          role="checkbox"
          aria-checked={done}
          aria-label={row.title}
          className="blk-list-lead blk-list-check"
          onClick={() => onAction({ name: "toggle_task", itemId: row.itemId, done: !done })}
        >
          <Tick done={done} />
        </button>
      ) : isTask ? (
        <span className="blk-list-lead" aria-hidden="true">
          <Tick done={done} />
        </span>
      ) : (
        <span className="blk-list-lead blk-list-badge" aria-hidden="true">
          <Glyph kind={row.kind} />
        </span>
      )}
      {onAction ? (
        <button type="button" className="blk-list-body blk-list-open" onClick={() => onAction({ name: "open_item", itemId: row.itemId })}>
          {text}
        </button>
      ) : (
        <div className="blk-list-body">{text}</div>
      )}
    </li>
  );
}

export function List({ heading, data, onAction }: BlockProps<"list">) {
  const [open, setOpen] = useState(false);
  const moreId = useId();
  const rows = data.rows;
  const [rootRef, enter] = useEnter<HTMLDivElement>();
  useFlip(rootRef, { arrive: true, easing: "spring" });
  // A task that has just been ticked (or unticked) springs its tick, and its row lifts and settles.
  const ticks = new Map(rows.filter((r) => r.kind === "task").map((r) => [r.itemId, r.done === true]));
  useChanges(ticks, (key, _was, now) => {
    const row = Array.from(rootRef.current?.querySelectorAll<HTMLElement>("[data-flip]") ?? []).find((el) => el.dataset.flip === key);
    if (!row) return;
    if (now) spring(row.querySelector(".blk-list-tick"));
    lift(row);
  });
  const visible = Math.max(1, Math.floor(Number.isFinite(data.visible) ? data.visible : rows.length));
  const extra = rows.length - visible;

  if (rows.length === 0) {
    return (
      <div className="blk-list blk-list-empty" ref={rootRef} data-enter={enter}>
        <svg viewBox="0 0 24 24" width="28" height="28" aria-hidden="true" focusable="false" className="blk-list-glyph">
          <path d="M5 8h14M5 12h14M5 16h8" />
        </svg>
        <p>Nothing here yet.</p>
      </div>
    );
  }

  const shown = open || extra <= 0 ? rows : rows.slice(0, visible);
  return (
    <div className="blk-list" ref={rootRef} data-enter={enter}>
      <ul className="blk-list-rows" id={moreId} aria-label={heading || undefined}>
        {shown.map((row, i) => (
          <ListRow key={row.itemId} row={row} index={i} onAction={onAction} />
        ))}
      </ul>
      {extra > 0 && (
        <button type="button" className="blk-list-more" aria-expanded={open} aria-controls={moreId} onClick={() => setOpen((v) => !v)}>
          {open ? "Show fewer" : `See all ${rows.length}`}
        </button>
      )}
    </div>
  );
}
