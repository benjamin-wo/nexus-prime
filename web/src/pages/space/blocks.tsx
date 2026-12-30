import { type ComponentType, type ReactNode, useEffect, useRef } from "react";

import { Fill } from "../../spaces/blocks/Fill";
import { Flags } from "../../spaces/blocks/Flags";
import { Layers } from "../../spaces/blocks/Layers";
import { List } from "../../spaces/blocks/List";
import { Notes } from "../../spaces/blocks/Notes";
import { Race } from "../../spaces/blocks/Race";
import { Table } from "../../spaces/blocks/Table";
import { Trend } from "../../spaces/blocks/Trend";
import { BLOCKS, type BlockAction, type BlockName, type BlockProps, type Look, type RenderedBlock } from "../../spaces/types";

/**
 * The page's own copy of "which component draws which block", keyed by the block's name (the server's names, as in
 * `BLOCKS`). A block this build does not know, or one of a newer version than this build draws, is shown as a plain
 * row that says so, never as a crash: the server may know blocks an older app does not.
 */

// A component takes the data of its own block; the registry hands it whatever the server sent under that name.
type Drawn = ComponentType<BlockProps<any>>; // eslint-disable-line @typescript-eslint/no-explicit-any
const COMPONENTS: Record<BlockName, Drawn> = { race: Race, trend: Trend, fill: Fill, table: Table, layers: Layers, flags: Flags, list: List, notes: Notes };

/** Whether this build can draw the block as the server sent it. */
export function canDraw(block: { block: string; version: number }): boolean {
  const known = (BLOCKS as Record<string, { version: number } | undefined>)[block.block];
  return Boolean(known) && Number.isInteger(block.version) && block.version >= 1 && block.version <= known!.version;
}

export function DrawBlock({
  block,
  look,
  onAction,
}: {
  block: RenderedBlock;
  look: Look;
  onAction?: (action: BlockAction) => void;
}) {
  if (!canDraw(block)) {
    return (
      <p className="space-update" role="status">
        Update the app to see this
      </p>
    );
  }
  const Component = COMPONENTS[block.block];
  return <Component look={look} heading={block.heading} data={block.data} onAction={onAction} />;
}

// --- measuring --------------------------------------------------------------------------------

/** Whether `el` is cut off sideways by a box around it inside `box`: what sticks out of such a box is never seen (the
 * part of a progress bar still to come waits to the left of its track). The box itself is measured as usual. */
function clipped(el: Element, box: HTMLElement): boolean {
  for (let up = el.parentElement; up && up !== box; up = up.parentElement) {
    if (/hidden|clip/.test(getComputedStyle(up).overflowX)) return true;
  }
  return false;
}

/** The width of the block's container when something drawn in it reaches past its sides, else null. A block that is
 * not wider than its container has no sideways scroll of its own (its `scrollWidth` is its width) and no part of it,
 * a word, a box or a drawing, lies past either side. One pixel is allowed for rounding. */
export function overflowWidth(box: HTMLElement): number | null {
  const edge = box.getBoundingClientRect();
  if (edge.width === 0) return null;
  if (box.scrollWidth > Math.ceil(edge.width) + 1) return Math.round(edge.width);
  for (const el of box.querySelectorAll<Element>("*")) {
    // An outline or a focus ring is not part of the layout; a hidden thing draws nothing.
    const r = el.getBoundingClientRect();
    if (r.width === 0 && r.height === 0) continue;
    if ((r.right > edge.right + 1 || r.left < edge.left - 1) && !clipped(el, box)) return Math.round(edge.width);
  }
  return null;
}

/** Waits for anything still moving inside the box (a block rising into place) before a measurement, so a part that
 * is mid-flight is not mistaken for a part that does not fit. */
async function settled(box: HTMLElement): Promise<void> {
  const moving = typeof box.getAnimations === "function" ? box.getAnimations({ subtree: true }) : [];
  if (moving.length === 0) return;
  await Promise.race([
    Promise.allSettled(moving.map((a) => a.finished)),
    new Promise((resolve) => window.setTimeout(resolve, 1500)),
  ]);
}

/**
 * Draws a block and, once it is on the screen, measures it. If it reaches past its container, `onOverflow` is
 * called once with the container's width, and the page swaps the block for its list. It measures again whenever the
 * container changes width and when the fonts arrive, because both move text.
 *
 * Nothing but the block's name and width leaves here; what the block shows is never read.
 */
export function Measured({
  children,
  blockKey,
  watch,
  onOverflow,
}: {
  children: ReactNode;
  /** A key for this block that stays the same across refreshes, for the chat's scroll to the block that changed. */
  blockKey: string;
  /** Off for a block already swapped, so a list that cannot fit either is left alone and nothing loops. */
  watch: boolean;
  onOverflow: (width: number) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const report = useRef(onOverflow);
  report.current = onOverflow;

  useEffect(() => {
    const el = box.current;
    if (!watch || !el) return;
    let timer = 0;
    let gone = false;
    const check = () => {
      void settled(el).then(() => {
        if (gone) return;
        const width = overflowWidth(el);
        if (width === null) return;
        gone = true; // once: another check may be waiting on the same animations
        report.current(width);
      });
    };
    const later = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(check, 120);
    };
    later();
    const observer = typeof ResizeObserver === "function" ? new ResizeObserver(later) : null;
    observer?.observe(el);
    void document.fonts?.ready.then(later);
    return () => {
      gone = true;
      window.clearTimeout(timer);
      observer?.disconnect();
    };
  }, [watch]);

  return (
    <div ref={box} className="space-measured" data-space-block={blockKey}>
      {children}
    </div>
  );
}
