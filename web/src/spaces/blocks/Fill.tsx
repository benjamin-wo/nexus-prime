import { useLayoutEffect, useRef } from "react";
import type { CSSProperties } from "react";

import { Burst } from "../motion/Burst";
import { RollingText } from "../motion/RollingText";
import { useEnter, useNewlyReached } from "../motion/hooks";
import { canAnimate, ms, reduced, token } from "../motion/tokens";
import { BLOCKS, type BlockProps } from "../types";
import { repeatsHeading } from "./names";
import "./fill.css";

/**
 * Fill (ADR 0009, plan step 1.5): how many more to go? A whole number counting up to a target.
 *
 * Up to `BLOCKS.fill.limits.maxUnits` marks, one square for each: solid for what is done, dashed for
 * what is left, and round ones past the target. Beyond that, or when the server says `bar`, one bar.
 * Every fact is also written as text; the marks and the bar are decoration for the eye only.
 *
 * Motion (shows what changed): when the count goes up the new marks spring in one after another, quickly, and when the
 * block first comes into view all of them do; the bar slides to its new length; the figure is a RollingText; a target
 * newly reached, with the page open, bursts once from the figure. Nothing of it under reduced motion.
 *
 * With an `onAction`, a "Log" pill sits beside the figure and hands up `log_result` for the measure. When results
 * add up (`addsUp`, always a count: results that stand alone have no single unit to add) a "+1" pill sits beside
 * it too, for `quick_add`: one more today, no sheet. Without an `onAction` the block shows no control. When
 * results stand alone (`addsUp` false: push-ups in one go) the figure is the best one and says "Best", so it
 * never reads as a running total. A long name or a wide figure puts the words under the figure.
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

function FillFigures({ heading, data, onAction }: BlockProps<"fill">) {
  const { itemId, measure, done, total, remaining, shape, fraction, addsUp } = data;
  const doneCount = whole(done.value);
  const totalCount = whole(total.value);
  const reached = totalCount > 0 && doneCount >= totalCount;
  const count = Math.max(doneCount, totalCount);
  const drawMarks = shape === "marks" && count > 0 && count <= MAX_MARKS;
  const drawBar = !drawMarks && totalCount > 0;

  const [rootRef, enter] = useEnter<HTMLDivElement>();
  const marksRef = useRef<HTMLDivElement>(null);
  const burst = useNewlyReached(reached);

  // Marks that have just been filled, or have just come into view, spring in one after another.
  const shown = useRef<{ done: number; count: number } | null>(null);
  useLayoutEffect(() => {
    const box = marksRef.current;
    if (enter !== "in") return;
    const was = shown.current;
    shown.current = { done: doneCount, count };
    if (!box || reduced() || !canAnimate(box)) return;
    const all = Array.from(box.children) as HTMLElement[];
    const duration = ms(box, "--mo-dur-normal");
    const easing = token(box, "--mo-ease-spring");
    // First time: every mark, a little each. After: the ones that are filled now and were not, and any that are new.
    const from = was ? Math.min(was.done, doneCount) : 0;
    const fresh = all.flatMap((_, i) => {
      if (!was) return [i];
      if (i >= was.count) return [i]; // a mark that was not there
      return i >= from && i < doneCount ? [i] : [];
    });
    fresh.forEach((i, n) => {
      const gap = was ? 40 : Math.min(22, 640 / Math.max(1, fresh.length));
      all[i].animate([{ transform: "scale(0)" }, { transform: "scale(1)" }], { duration, easing, delay: Math.min(n, 30) * gap, fill: "backwards" });
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enter, doneCount, count]);

  const grid = {
    "--fill-cols-narrow": perRow(count, NARROW_ROW),
    "--fill-cols-wide": perRow(count, WIDE_ROW),
  } as CSSProperties;
  // A long measure name or a wide figure would be squeezed into a narrow column beside the figure, so
  // the words go under it instead. The "Log" pill takes room too, so the name may be shorter with it.
  const figure = reached ? done.text : remaining.text;
  const named = repeatsHeading(heading, measure); // the heading already says it, so the block does not
  const stacked = (!named && measure.length > (onAction ? 14 : 20)) || figure.length > 4 || (reached && Boolean(onAction));
  const barFraction = Math.round(Math.min(1, Math.max(0, fraction)) * 1000) / 1000;

  return (
    <div className="fill" ref={rootRef} data-enter={enter} data-celebrate={burst > 0 ? "" : undefined} data-state={reached ? "reached" : doneCount === 0 ? "empty" : "going"}>
      <div className="fill-head" data-stacked={stacked ? "" : undefined}>
        {totalCount === 0 ? (
          <p className="fill-none">No target set yet</p>
        ) : (
          <>
            <p className="fill-num">
              <RollingText text={figure} />
              <Burst fire={burst} />
            </p>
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
              {!named && <p className="fill-measure">{measure}</p>}
              <p className="fill-of">
                <RollingText text={`${addsUp ? "" : "Best "}${done.text} of ${total.text}`} />
              </p>
            </div>
          </>
        )}
        {onAction && (
          <div className="fill-actions">
            {addsUp && (
              <button
                type="button"
                className="fill-add"
                aria-label={`Add 1 to ${measure}`}
                onClick={() => onAction({ name: "quick_add", itemId })}
              >
                +1
              </button>
            )}
            <button
              type="button"
              className="fill-log"
              aria-label={`Log ${measure}`}
              onClick={() => onAction({ name: "log_result", itemId })}
            >
              Log
            </button>
          </div>
        )}
      </div>

      {drawMarks && (
        <div className="fill-marks" style={grid} aria-hidden="true" ref={marksRef}>
          {Array.from({ length: count }, (_, i) => {
            const state = i >= totalCount ? "over" : i < doneCount ? "on" : "off";
            return <i key={i} className="fill-mark" data-state={state} />;
          })}
        </div>
      )}

      {drawBar && (
        <div className="fill-bar" aria-hidden="true">
          <span className="fill-bar-track">
            <i className="fill-bar-on" data-reached={reached ? "" : undefined} style={{ "--fill-f": barFraction } as CSSProperties} />
          </span>
        </div>
      )}
    </div>
  );
}

/** How far along, in words, for a bar whose counts are hidden (numbers-free). */
function along(fraction: number): string {
  if (fraction >= 1) return "Target reached";
  if (fraction >= 0.75) return "Nearly there";
  if (fraction >= 0.5) return "More than halfway";
  if (fraction > 0) return "Under way";
  return "Just starting";
}

/** Numbers-free: only the bar and a few words, the counts are not sent (see `TrendWords`). */
function FillWords({ heading, data, onAction }: BlockProps<"fill">) {
  const { itemId, measure, fraction, addsUp } = data;
  const f = Math.round(Math.min(1, Math.max(0, fraction)) * 1000) / 1000;
  const reached = f >= 1;
  const named = repeatsHeading(heading, measure);
  const [rootRef, enter] = useEnter<HTMLDivElement>();
  return (
    <div className="fill" ref={rootRef} data-enter={enter} data-hidden="" data-state={reached ? "reached" : f === 0 ? "empty" : "going"}>
      <div className="fill-head">
        <div className="fill-words">
          <p className="fill-togo">{along(f)}</p>
          {!named && <p className="fill-measure">{measure}</p>}
        </div>
        {onAction && (
          <div className="fill-actions">
            {addsUp && (
              <button type="button" className="fill-add" aria-label={`Add 1 to ${measure}`} onClick={() => onAction({ name: "quick_add", itemId })}>
                +1
              </button>
            )}
            <button type="button" className="fill-log" aria-label={`Log ${measure}`} onClick={() => onAction({ name: "log_result", itemId })}>
              Log
            </button>
          </div>
        )}
      </div>
      <div className="fill-bar" aria-hidden="true">
        <span className="fill-bar-track">
          <i className="fill-bar-on" data-reached={reached ? "" : undefined} style={{ "--fill-f": f } as CSSProperties} />
        </span>
      </div>
    </div>
  );
}

export function Fill(props: BlockProps<"fill">) {
  return props.data.hidden ? <FillWords {...props} /> : <FillFigures {...props} />;
}
