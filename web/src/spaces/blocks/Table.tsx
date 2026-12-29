import { useId, useMemo } from "react";
import type { CSSProperties, ReactNode } from "react";

import { lift, spring, useChanges, wash } from "../motion/effects";
import { useFlip } from "../motion/flip";
import { useEnter } from "../motion/hooks";
import { RollingText } from "../motion/RollingText";
import type { BlockProps, PersonStatus, TableData } from "../types";
import "./table.css";

/**
 * Table (ADR 0009, plan step 1.6): who's in? People round an oval table, one seat each.
 *
 * The seats are decoration. Each person is a seat, spaced evenly by arc length so nobody overlaps, and
 * the four statuses differ in form and not only colour: filled round (in), filled with a double rim
 * (maybe), dashed and empty (waiting), thin, hollow and struck through (out). At 24 people on a 320px
 * phone a seat is about 32px, under the 44px tap size, so seats take no taps. Everyone is also a full-size
 * button in the list beneath, grouped by status, with the status written in words. Waiting is a status
 * like the rest, and the server's tally decides the order of the groups.
 *
 * The middle of the table carries the headline figure and, if the page supplies one, a `centre` slot for a
 * drawing that suits the occasion. The block has no theme of its own. Without an `onAction` (an archived space) a person
 * is a plain chip, not a button.
 *
 * Motion (shows what changed): a person whose status changes gets a brief wash over their chip, their chip lifts and
 * settles and their seat springs; they slide to their new group (FLIP, transform only); the headline is a RollingText;
 * the seats spring in around the table, one after another, once, as the block first comes into view. Nothing of it
 * under reduced motion.
 */

/** The ellipse the seats sit on, in units of the table's width; the table is `HEIGHT` of its width tall. */
const RX = 0.44;
const RY = 0.37;
const HEIGHT = 0.86;
/** A seat's width as a percent of the table, at most this, and at most `SHARE / count` so they never touch. */
const SEAT_MAX = 12;
const SEAT_SHARE = 230;
/** Empty seats drawn round an empty table. */
const GHOSTS = 6;

const FALLBACK_ORDER: PersonStatus[] = ["in", "maybe", "waiting", "out"];

/** Where seat i of n goes: equal steps of arc length from the top, clockwise, as percents of the table box. */
export function seatSpots(count: number): { left: number; top: number }[] {
  if (count <= 0) return [];
  const steps = 720;
  const length = [0];
  for (let i = 1; i <= steps; i++) {
    const t = (i / steps) * 2 * Math.PI - Math.PI / 2;
    length.push(length[i - 1] + Math.hypot(RX * Math.sin(t), RY * Math.cos(t)) * ((2 * Math.PI) / steps));
  }
  const total = length[steps];
  const spots: { left: number; top: number }[] = [];
  let at = 0;
  for (let i = 0; i < count; i++) {
    const goal = (total * i) / count;
    while (at < steps && length[at] < goal) at++;
    const t = (at / steps) * 2 * Math.PI - Math.PI / 2;
    spots.push({
      left: round(50 + 100 * RX * Math.cos(t)),
      top: round(50 + (100 * RY * Math.sin(t)) / HEIGHT),
    });
  }
  return spots;
}

function round(n: number): number {
  return Math.round(n * 100) / 100;
}

const segmenter =
  typeof Intl !== "undefined" && typeof Intl.Segmenter === "function"
    ? new Intl.Segmenter(undefined, { granularity: "grapheme" })
    : null;

/** The first whole letter, digit or emoji of a name, so "Émile", "李雷" and a family emoji each give one mark. */
export function initialOf(name: string): string {
  const text = name.trim();
  const parts = segmenter ? Array.from(segmenter.segment(text), (s) => s.segment) : Array.from(text);
  const pick = parts.find((p) => /[\p{L}\p{N}\p{Extended_Pictographic}]/u.test(p)) ?? parts[0] ?? "?";
  return pick.toLocaleUpperCase();
}

function StatusIcon({ status }: { status: PersonStatus }) {
  return (
    <svg className="tb-icon" viewBox="0 0 20 20" aria-hidden="true" focusable="false">
      {status === "in" && <path d="M4.5 10.5l4 4 7-8.5" />}
      {status === "maybe" && (
        <>
          <path d="M7.4 7.6a2.7 2.7 0 1 1 3.9 2.4c-.9.5-1.3 1-1.3 2.1" />
          <circle cx="10" cy="15.2" r="0.6" />
        </>
      )}
      {status === "waiting" && (
        <>
          <circle cx="4.5" cy="10" r="0.9" />
          <circle cx="10" cy="10" r="0.9" />
          <circle cx="15.5" cy="10" r="0.9" />
        </>
      )}
      {status === "out" && <path d="M5.5 5.5l9 9M14.5 5.5l-9 9" />}
    </svg>
  );
}

function Person({ row }: { row: TableData["rows"][number] }) {
  return (
    <>
      <StatusIcon status={row.status} />
      <span className="tb-who">
        <span className="tb-name" dir="auto">
          {row.name}
        </span>
        <span className="tb-sr">, {row.statusText}</span>
        {row.note ? (
          <span className="tb-note" dir="auto">
            {row.note}
          </span>
        ) : null}
      </span>
    </>
  );
}

type Group = { status: PersonStatus; heading: string; rows: TableData["rows"] };

function groupRows(data: TableData): Group[] {
  const order = [...data.tally.map((t) => t.status), ...FALLBACK_ORDER].filter((s, i, all) => all.indexOf(s) === i);
  const groups: Group[] = [];
  for (const status of order) {
    const rows = data.rows.filter((r) => r.status === status);
    if (rows.length === 0) continue;
    const tally = data.tally.find((t) => t.status === status);
    groups.push({ status, heading: tally?.text ?? rows[0].statusText, rows });
  }
  return groups;
}

export function Table({ data, onAction, centre }: BlockProps<"table"> & { centre?: ReactNode }) {
  const { rows, headline } = data;
  const id = useId();
  const spots = useMemo(() => seatSpots(rows.length || GHOSTS), [rows.length]);
  const groups = useMemo(() => groupRows(data), [data]);
  const empty = rows.length === 0;
  const size = Math.min(SEAT_MAX, SEAT_SHARE / (rows.length || GHOSTS));
  const [rootRef, enter] = useEnter<HTMLDivElement>();
  useFlip(rootRef, { arrive: true, easing: "out" });
  const statuses = new Map(rows.map((r) => [r.itemId, r.status as string]));
  useChanges(statuses, (key) => {
    const find = (sel: string, attr: string) =>
      Array.from(rootRef.current?.querySelectorAll<HTMLElement>(sel) ?? []).find((el) => el.dataset[attr] === key) ?? null;
    const chip = find(".tb-chip", "person");
    wash(chip);
    lift(chip);
    spring(find(".tb-seat", "seat"));
  });

  return (
    <div className="tb" ref={rootRef} data-enter={enter} data-state={empty ? "empty" : rows.length === 1 ? "one" : "some"}>
      <div className="tb-table">
        <div className="tb-surface">
          {centre ? <div className="tb-centre">{centre}</div> : null}
          <p className="tb-headline">
            <RollingText text={headline.text} />
          </p>
        </div>
        <div className="tb-seats" aria-hidden="true">
          {empty
            ? spots.map((spot, i) => (
                <i key={i} className="tb-seat" data-status="ghost" style={seatStyle(spot, size, i)} />
              ))
            : rows.map((row, i) => (
                <i key={row.itemId} className="tb-seat" data-seat={row.itemId} data-status={row.status} style={seatStyle(spots[i], size, i)}>
                  {initialOf(row.name)}
                </i>
              ))}
        </div>
      </div>

      {empty ? (
        <p className="tb-none">No one on the list yet</p>
      ) : (
        <div className="tb-groups">
          {groups.map((group) => (
            <section key={group.status} className="tb-group" data-status={group.status} aria-labelledby={`${id}-${group.status}`}>
              <h3 id={`${id}-${group.status}`} className="tb-group-title">
                <StatusIcon status={group.status} />
                <span>{group.heading}</span>
              </h3>
              <ul className="tb-people">
                {group.rows.map((row) => (
                  <li key={row.itemId} data-flip={row.itemId}>
                    {onAction ? (
                      <button
                        type="button"
                        className="tb-chip"
                        data-person={row.itemId}
                        data-status={row.status}
                        onClick={() => onAction({ name: "open_item", itemId: row.itemId })}
                      >
                        <Person row={row} />
                      </button>
                    ) : (
                      <div className="tb-chip" data-person={row.itemId} data-status={row.status} data-plain="">
                        <Person row={row} />
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
      )}
    </div>
  );
}

function seatStyle(spot: { left: number; top: number }, size: number, index: number): CSSProperties {
  return { left: `${spot.left}%`, top: `${spot.top}%`, width: `${size}%`, "--tb-i": index } as CSSProperties;
}
