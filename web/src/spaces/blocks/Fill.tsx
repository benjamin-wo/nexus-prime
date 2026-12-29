import { useEffect, useRef } from "react";
import type { CSSProperties } from "react";

import { BLOCKS, type BlockProps } from "../types";
import "./fill.css";

/**
 * Fill (ADR 0009, plan step 1.5): how many more to go? A whole number counting up to a target.
 *
 * Up to `BLOCKS.fill.limits.maxUnits` marks, one square for each: solid for what is done, dashed for
 * what is left, and round ones past the target. Beyond that, or when the server says `bar`, one bar.
 * Every fact is also written as text; the marks and the bar are decoration for the eye only.
 * Marks added since the last draw pop in (not under reduced motion).
 *
 * With an `onAction`, a "Log" pill sits beside the figure and hands up `log_result` for the measure.
 * Without one the block shows no control. When results stand alone (`addsUp` false: push-ups in one go)
 * the figure is the best one and says "Best", so it never reads as a running total. A long name or a wide figure puts the words under the figure.
 */

const MAX_MARKS = BLOCKS.fill.limits.maxUnits;
/** Marks to a row, by container width: ten across fits a 320px phone, twelve a wider one. */
const NARROW_ROW = 10;
const WIDE_ROW = 12;

/** The marks to a row that fills the rows evenly: 12 marks are two rows of 6, not 10 and 2. */
function perRow(count: number, most: number): number {
  return Math.ceil(count / Math.ceil(count / most));
}

function whole(value: number): number {
  return Number.isFinite(value) && value > 0 ? Math.round(value) : 0;
}

export function Fill({ data, onAction }: BlockProps<"fill">) {
  const { itemId, measure, done, total, remaining, shape, fraction, addsUp } = data;
  const doneCount = whole(done.value);
  const totalCount = whole(total.value);
  const reached = totalCount > 0 && doneCount >= totalCount;
  const count = Math.max(doneCount, totalCount);
  const drawMarks = shape === "marks" && count > 0 && count <= MAX_MARKS;
  const drawBar = !drawMarks && totalCount > 0;

  // The marks added since the last draw, so they can pop in. The first draw pops nothing.
  const lastDone = useRef(doneCount);
  const from = Math.min(lastDone.current, doneCount);
  useEffect(() => {
    lastDone.current = doneCount;
  }, [doneCount]);

  const grid = {
    "--fill-cols-narrow": perRow(count, NARROW_ROW),
    "--fill-cols-wide": perRow(count, WIDE_ROW),
  } as CSSProperties;
  // A long measure name or a wide figure would be squeezed into a narrow column beside the figure, so
  // the words go under it instead. The "Log" pill takes room too, so the name may be shorter with it.
  const figure = reached ? done.text : remaining.text;
  const stacked = measure.length > (onAction ? 14 : 20) || figure.length > 4 || (reached && Boolean(onAction));
  const barWidth = `${Math.round(Math.min(1, Math.max(0, fraction)) * 100)}%`;

  return (
    <div className="fill" data-state={reached ? "reached" : doneCount === 0 ? "empty" : "going"}>
      <div className="fill-head" data-stacked={stacked ? "" : undefined}>
        {totalCount === 0 ? (
          <p className="fill-none">No target set yet</p>
        ) : (
          <>
            <p className="fill-num">{figure}</p>
            <div className="fill-words">
              {reached ? (
                <p className="fill-reached">
                  <svg className="fill-tick" viewBox="0 0 20 20" aria-hidden="true" focusable="false">
                    <path d="M4.5 10.5l4 4 7-8.5" />
                  </svg>
                  Target reached
                </p>
              ) : (
                <p className="fill-togo">to go</p>
              )}
              <p className="fill-measure">{measure}</p>
              <p className="fill-of">
                {addsUp ? "" : "Best "}
                {done.text} of {total.text}
              </p>
            </div>
          </>
        )}
        {onAction && (
          <button
            type="button"
            className="fill-log"
            aria-label={`Log ${measure}`}
            onClick={() => onAction({ name: "log_result", itemId })}
          >
            Log
          </button>
        )}
      </div>

      {drawMarks && (
        <div className="fill-marks" style={grid} aria-hidden="true">
          {Array.from({ length: count }, (_, i) => {
            const state = i >= totalCount ? "over" : i < doneCount ? "on" : "off";
            const isNew = i >= from && i < doneCount;
            return (
              <i
                key={i}
                className="fill-mark"
                data-state={state}
                data-new={isNew ? "" : undefined}
                style={isNew ? ({ "--fill-delay": `${(i - from) * 70}ms` } as CSSProperties) : undefined}
              />
            );
          })}
        </div>
      )}

      {drawBar && (
        <div className="fill-bar" aria-hidden="true">
          <i className="fill-bar-on" data-reached={reached ? "" : undefined} style={{ width: barWidth }} />
        </div>
      )}
    </div>
  );
}
