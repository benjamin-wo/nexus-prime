import { type CSSProperties, type ReactNode, useId } from "react";

import { ErrorBoundary } from "../components/ErrorBoundary";
import { Button } from "../components/ui";
import type { Look } from "./types";

import "./finish.css";
import "./looks.css";
import "./motion/motion.css";
import "./spaces.css";

/**
 * The page every space is drawn on (ADR 0009, plan step 1.2): a title, an optional goal line and countdown, then
 * one full-width colour band per block. The first block sits in the hero band under the title; the rest cycle
 * through bands 2, 3 and 4 of the look.
 *
 * The frame alone sets gaps. A block draws only its own content: it uses the `--look-*` role tokens that
 * `looks.css` sets on each band (so it is right in any band of any look), measures its own width with
 * `@container space-block (...)`, and has no fixed height, no `position: fixed` or `sticky`, no scrolling of its
 * own and no margin outside itself. See DESIGN.md "Spaces".
 */

/** The bands a look has. Band 1 is the hero; blocks after the first cycle through the others. */
export const BAND_COUNT = 4;

/** The band a block sits in: the first block (index 0) in band 1, then 2, 3, 4, 2, 3, 4... */
export function bandFor(index: number): number {
  return index === 0 ? 1 : 2 + ((index - 1) % (BAND_COUNT - 1));
}

export type Countdown = {
  kind: "days" | "today" | "passed";
  /** The big figure: "31", "Today" or "Passed". */
  figure: string;
  /** The words beside it: "days left", "" or "3 days ago". Read as one sentence with the figure. */
  label: string;
};

/** Whole calendar days from one ISO date ("2027-01-29") to another; negative when `to` is earlier. */
export function daysBetween(from: string, to: string): number {
  const at = (iso: string) => {
    const [y, m, d] = iso.split("-").map(Number);
    return Date.UTC(y, m - 1, d);
  };
  return Math.round((at(to) - at(from)) / 86_400_000);
}

const ISO_DAY = /^\d{4}-\d{2}-\d{2}$/;

/** The countdown for a goal date ("31 days left", "Today", passed), counted in calendar days from `today` (an
 * ISO date; the device's own date when left out). Null when there is no usable date. */
export function countdownFor(
  goalDate: string | null | undefined,
  today: string = new Date().toLocaleDateString("en-CA"),
): Countdown | null {
  if (!goalDate || !ISO_DAY.test(goalDate) || !ISO_DAY.test(today)) return null;
  const days = daysBetween(today, goalDate);
  if (days > 0) return { kind: "days", figure: days.toLocaleString(), label: days === 1 ? "day left" : "days left" };
  if (days === 0) return { kind: "today", figure: "Today", label: "" };
  return { kind: "passed", figure: "Passed", label: days === -1 ? "yesterday" : `${(-days).toLocaleString()} days ago` };
}

/** One block as the page hands it over: its heading and the rendered block. */
export type FrameBlock = {
  /** A stable key for the block (the layout entry's id or position). */
  id: string;
  /** The heading the layout gave it; the frame draws it as a real heading above the block. */
  heading: string;
  /** The rendered block component. */
  content: ReactNode;
};

export type SpaceFrameProps = {
  look: Look;
  title: string;
  /** One line about the goal, under the title. */
  goal?: string | null;
  /** The goal date as an ISO day, for the countdown. */
  goalDate?: string | null;
  /** Today as an ISO day, for the countdown; the device's date when left out. */
  today?: string;
  blocks: FrameBlock[];
  /** The action row (buttons), drawn in the hero band under the first block. */
  actions?: ReactNode;
  /** One sentence on whether the goal date will be made, worked out by the server; drawn under the goal line. */
  pace?: string | null;
  /** How the space ended (the finish panel), drawn in the hero band under the title. Its `state` marks the hero;
   * a space whose target was reached stops counting once its day has passed. */
  finish?: { state: "reached" | "passed"; node: ReactNode } | null;
};

function BlockBody({ heading, children }: { heading: string; children: ReactNode }) {
  return (
    <ErrorBoundary
      fallback={(reset) => (
        <div className="space-block-error" role="alert">
          <p>{heading ? `${heading} could not be shown.` : "This part could not be shown."}</p>
          <Button onClick={reset}>Try again</Button>
        </div>
      )}
    >
      {children}
    </ErrorBoundary>
  );
}

function BlockSection({ block, index }: { block: FrameBlock; index: number }) {
  const headingId = useId();
  return (
    <section
      className="space-block"
      aria-labelledby={block.heading ? headingId : undefined}
      style={{ "--space-i": Math.min(index, 4) } as CSSProperties}
    >
      {block.heading && (
        <h2 className="space-block-heading" id={headingId}>
          {block.heading}
        </h2>
      )}
      <div className="space-block-body">
        <BlockBody heading={block.heading}>{block.content}</BlockBody>
      </div>
    </section>
  );
}

export function SpaceFrame({ look, title, goal, goalDate, today, blocks, actions, pace, finish }: SpaceFrameProps) {
  const days = countdownFor(goalDate, today);
  // A target reached before the day keeps its countdown: the day itself is still to come.
  const countdown = finish?.state === "reached" && days?.kind === "passed" ? null : days;
  const [first, ...rest] = blocks;
  return (
    <article className="space-frame" data-look={look}>
      <div className="space-band space-hero" data-band={1} data-finish={finish?.state}>
        <div className="space-inner">
          <header className="space-head">
            <div className="space-head-text">
              <h1 className="space-title">{title}</h1>
              {goal && <p className="space-goal">{goal}</p>}
              {pace && <p className="space-pace">{pace}</p>}
            </div>
            {countdown && (
              <p className="space-countdown" data-kind={countdown.kind}>
                <span className="space-count-figure">{countdown.figure}</span>
                {countdown.label && <span className="space-count-label"> {countdown.label}</span>}
              </p>
            )}
          </header>
          {finish?.node}
          {first && <BlockSection block={first} index={0} />}
          {actions && (
            <div className="space-actions" role="group" aria-label="Actions">
              {actions}
            </div>
          )}
        </div>
      </div>
      {rest.map((block, i) => (
        <div className="space-band" data-band={bandFor(i + 1)} key={block.id}>
          <div className="space-inner">
            <BlockSection block={block} index={i + 1} />
          </div>
        </div>
      ))}
    </article>
  );
}
