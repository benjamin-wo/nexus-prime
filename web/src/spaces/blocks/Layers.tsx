import type { CSSProperties } from "react";

import { useFlip } from "../motion/flip";
import { useEnter } from "../motion/hooks";
import { RollingText } from "../motion/RollingText";
import type { BlockProps, LayersData } from "../types";
import "./layers.css";

/**
 * Layers (ADR 0009, plan step 1.6): where is the money going? Costs stacked by share, largest first.
 *
 * Each cost is a layer that is at least as tall as its words and grows with its share, so one huge cost
 * and nine tiny ones both stay readable and tappable. A cost already spent is a solid layer, a planned one
 * is outlined, and both say "Spent" or "Planned" in words. A plan that is part paid (a deposit on a quote) is
 * one layer in two parts sized by what is paid: the paid part solid, the part still to pay outlined, each with
 * its own figure; paid in full it is solid and says so in the server's words. Against a budget, what is left is a dashed layer
 * at the bottom, and what is over is a dark one. The summary above the stack says the same in words, and
 * the shapes are decoration: the list is the real content. Layers made of several costs ("Other") name
 * them in their label and open nothing; a single cost opens its item. Money is only ever shown as the
 * finished text in the data. Costs the server could not count (removed from the ledger, or in another
 * currency) are named in one plain line under the stack, with the reason as the server worded it. Without an `onAction`
 * (an archived space) a cost is a plain row, not a button.
 *
 * Motion (shows what changed): when a cost changes, every layer grows or shrinks and slides from the size and place it
 * had to the one it has (FLIP: transform only, with the words kept from stretching); the figures are RollingTexts;
 * the layers rise into place once, as the block first comes into view. Reduced motion: all of it at once.
 */

const MARKS = 3;
const OVER_MAX_GROW = 0.3;

type Layer = LayersData["layers"][number];

function grow(share: number): number {
  return Number.isFinite(share) && share > 0 ? Math.max(share, 0.001) : 0.001;
}

/** A layer's size next to the costs, from the figures' raw values; a ratio to size a shape, nothing more. */
function extra(part: number, total: number): number {
  if (!Number.isFinite(part) || part <= 0) return 0.001;
  if (!Number.isFinite(total) || total <= 0) return 1;
  return part / total;
}

function Icon({ kind }: { kind: "spent" | "planned" }) {
  return (
    <svg className="ly-icon" viewBox="0 0 20 20" aria-hidden="true" focusable="false">
      {kind === "spent" ? <path d="M4.5 10.5l4 4 7-8.5" /> : <circle cx="10" cy="10" r="5.5" />}
    </svg>
  );
}

/** Part paid: some of it is paid and some is not. A layer paid in full, or with nothing paid, is drawn whole. */
function isSplit(layer: Layer): boolean {
  return layer.paidShare > 0 && layer.paidShare < 1 && layer.toPay.value > 0 && layer.words !== null;
}

function stateOf(layer: Layer): string {
  if (layer.words !== null) return layer.words;
  if (layer.itemIds.length > 1) return layer.spent ? "Several costs, all spent" : "Several costs, not all spent";
  return layer.spent ? "Spent" : "Planned";
}

function LayerBody({ layer }: { layer: Layer }) {
  if (isSplit(layer)) {
    // Two parts, so the words on each sit on their own colour: solid is paid, outlined is still to pay.
    const paid = { flexGrow: Math.max(layer.paidShare, 0.001) } as CSSProperties;
    const open = { flexGrow: Math.max(1 - layer.paidShare, 0.001) } as CSSProperties;
    return (
      <>
        <span className="ly-part" data-part="paid" style={paid}>
          <span className="ly-label" dir="auto">
            {layer.label}
          </span>
          <span className="ly-state">
            <Icon kind="spent" />
            Paid
          </span>
          <span className="ly-amount">
            <RollingText text={layer.paid.text} />
          </span>
        </span>
        <span className="ly-part" data-part="open" style={open}>
          <span className="ly-label">To pay</span>
          <span className="ly-state">
            <Icon kind="planned" />
            of {layer.amount.text}
          </span>
          <span className="ly-amount">
            <RollingText text={layer.toPay.text} />
          </span>
        </span>
        <span className="sr-only">{layer.words}</span>
      </>
    );
  }
  return (
    <>
      <span className="ly-label" dir="auto">
        {layer.label}
      </span>
      <span className="ly-state">
        <Icon kind={layer.spent ? "spent" : "planned"} />
        {stateOf(layer)}
      </span>
      <span className="ly-amount">
        <RollingText text={layer.amount.text} />
      </span>
    </>
  );
}

export function Layers({ data, onAction }: BlockProps<"layers">) {
  const { layers, total, paid, toPay, budget, left, over, unavailable } = data;
  const payments = layers.some((l) => l.words !== null);
  const hasBudget = budget !== null && left !== null;
  const empty = layers.length === 0;
  const rest = hasBudget && !over && left.value > 0;
  const rows = layers.length + (hasBudget && (over || rest) ? 1 : 0) + (empty && !hasBudget ? 1 : 0);
  const [rootRef, enter] = useEnter<HTMLDivElement>();
  useFlip(rootRef, { scale: true, counter: ".ly-label, .ly-state, .ly-amount" });

  return (
    <div className="ly" ref={rootRef} data-enter={enter} data-state={empty ? "empty" : layers.length === 1 ? "one" : "some"} data-over={over ? "" : undefined}>
      <div className="ly-sum">
        {hasBudget ? (
          <>
            <p className="ly-big">
              <RollingText className="ly-fig" text={left.text} />
              <span className="ly-words">{over ? "over budget" : "left to spend"}</span>
            </p>
            <p className="ly-sub">
              {empty ? "Nothing counted yet" : `${total.text} in costs`} · {budget.text} budget
            </p>
            {payments && <p className="ly-sub ly-paid">{`${paid.text} paid · ${toPay.text} to pay`}</p>}
          </>
        ) : (
          <>
            <p className="ly-big">
              <RollingText className="ly-fig" text={total.text} />
              <span className="ly-words">in costs</span>
            </p>
            <p className="ly-sub">No budget set</p>
            {payments && <p className="ly-sub ly-paid">{`${paid.text} paid · ${toPay.text} to pay`}</p>}
          </>
        )}
      </div>

      <ul className="ly-stack" aria-label="Costs" style={{ "--ly-n": rows } as CSSProperties}>
        {layers.map((layer, i) => {
          const single = layer.itemIds.length === 1;
          const kind = isSplit(layer) ? "split" : layer.spent ? "spent" : "planned";
          const style = { flexGrow: grow(layer.share), "--ly-i": i } as CSSProperties;
          return (
            <li key={layer.itemIds.join(",") || i} className="ly-layer" data-flip={layer.itemIds.join(",") || i} data-kind={kind} data-c={(i % MARKS) + 1} style={style}>
              {single && onAction ? (
                <button
                  type="button"
                  className="ly-fill"
                  onClick={() => onAction?.({ name: "open_item", itemId: layer.itemIds[0] })}
                >
                  <LayerBody layer={layer} />
                </button>
              ) : (
                <div className="ly-fill">
                  <LayerBody layer={layer} />
                </div>
              )}
            </li>
          );
        })}

        {hasBudget && (over || rest) && (
          <li
            className="ly-layer"
            data-flip="budget"
            data-kind={over ? "over" : "left"}
            style={{ flexGrow: over ? Math.min(OVER_MAX_GROW, extra(left.value, total.value)) : extra(left.value, total.value), "--ly-i": layers.length } as CSSProperties}
            aria-hidden="true"
          >
            <div className="ly-fill">
              <span className="ly-label">{over ? "Over budget" : "Left"}</span>
              <span className="ly-amount">{left.text}</span>
            </div>
          </li>
        )}

        {empty && !hasBudget && (
          <li className="ly-layer" data-flip="none" data-kind="left" style={{ flexGrow: 1 }}>
            <div className="ly-fill">
              <span className="ly-label">{unavailable.length > 0 ? "No costs counted yet" : "No costs yet"}</span>
            </div>
          </li>
        )}
      </ul>

      {unavailable.length > 0 && (
        <p className="ly-skipped" dir="auto">
          Not counted:{" "}
          {unavailable.map((u, i) => (
            <span key={u.itemId}>
              {i > 0 && "; "}
              {u.label}, {u.reason}
            </span>
          ))}
        </p>
      )}
    </div>
  );
}
