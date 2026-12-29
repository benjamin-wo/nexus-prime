/**
 * What RollingText works out, with no DOM: which digits of a finished text changed, and which way they roll.
 *
 * The text always comes from the server ("S$1,240", "12:30", "18 of 24", "782 m"). Nothing here parses it into a
 * number to show, adds, rounds or reformats: digits are only compared with the digits that were there.
 */

const DIGIT = /[0-9]/;
const MINUS = /[-\u2212]/;

/** A piece of a word: one digit (its own column) or a run of anything else ("S$", ",", ":", " m"). */
export type Part = { kind: "digit"; id: string; digit: number } | { kind: "text"; key: string; text: string };

/** A word is a run without spaces. One with digits is kept on one line; spaces between words may wrap. */
export type Word =
  | { kind: "space"; key: string; text: string }
  | { kind: "word"; key: string; text: string; hasDigits: boolean; parts: Part[] };

/** The words of a text, keyed from the right, so the ones column keeps its identity when the figure grows a digit
 * on the left ("S$999" to "S$1,000") and the units at the end stay put ("782 m" to "1,024 m"). */
export function words(text: string): Word[] {
  const pieces = text.match(/\s+|\S+/g) ?? [];
  const out: Word[] = [];
  let w = 0;
  let s = 0;
  for (let i = pieces.length - 1; i >= 0; i--) {
    const piece = pieces[i];
    if (/^\s/.test(piece)) {
      out.unshift({ kind: "space", key: `s${s++}`, text: piece });
      continue;
    }
    const key = `w${w++}`;
    const chars = Array.from(piece);
    const parts: Part[] = [];
    let d = 0;
    let t = 0;
    for (let j = chars.length - 1; j >= 0; j--) {
      const c = chars[j];
      if (DIGIT.test(c)) {
        parts.unshift({ kind: "digit", id: `${key}:d${d++}`, digit: Number(c) });
        continue;
      }
      const first = parts[0];
      if (first && first.kind === "text") first.text = c + first.text;
      else parts.unshift({ kind: "text", key: `t${t++}`, text: c });
    }
    out.unshift({ kind: "word", key, text: piece, hasDigits: d > 0, parts });
  }
  return out;
}

/** One digit column that has to move. `from` is the digit it showed, or null for a column that is new. */
export type Change = { id: string; from: number | null; to: number };

export type Plan = { direction: 1 | -1; changes: Change[] };

/** The digits of a text with the sign, as a string that sorts like the number: `[sign, digits without leading zeros]`. */
function magnitude(text: string): { negative: boolean; digits: string } {
  const first = text.search(DIGIT);
  if (first < 0) return { negative: false, digits: "" };
  const negative = MINUS.test(text.slice(0, first));
  const digits = (text.match(/[0-9]/g) ?? []).join("").replace(/^0+(?=.)/, "");
  return { negative, digits };
}

/** 1 when `next` reads larger than `prev` (so digits roll up), -1 when smaller (down). The digits read in order, with a
 * minus sign taken into account; the same figure gives 1. This compares two texts; it never makes a figure. */
export function direction(prev: string, next: string): 1 | -1 {
  const a = magnitude(prev);
  const b = magnitude(next);
  if (a.digits === "" || b.digits === "") return 1;
  const cmp = (x: string, y: string) => (x.length !== y.length ? x.length - y.length : x < y ? -1 : x > y ? 1 : 0);
  let order: number;
  if (a.negative !== b.negative) order = a.negative ? 1 : -1;
  else {
    const m = cmp(b.digits, a.digits);
    order = a.negative ? -m : m;
  }
  return order < 0 ? -1 : 1;
}

/** The columns that move when `prev` becomes `next`: a digit that differs from the one in the same place, and the
 * leading digits a figure grows. A word with no digits before (a placeholder, "No result yet") is not rolled into. */
export function plan(prev: string, next: string): Plan {
  const before = new Map<string, number[]>();
  for (const w of words(prev)) {
    if (w.kind === "word") before.set(w.key, w.parts.filter((p) => p.kind === "digit").map((p) => (p as { digit: number }).digit).reverse());
  }
  const changes: Change[] = [];
  for (const w of words(next)) {
    if (w.kind !== "word" || !w.hasDigits) continue;
    const old = before.get(w.key) ?? [];
    for (const p of w.parts) {
      if (p.kind !== "digit") continue;
      const index = Number(p.id.slice(p.id.indexOf(":d") + 2));
      const was = old[index];
      if (was === undefined) {
        if (old.length > 0) changes.push({ id: p.id, from: null, to: p.digit });
      } else if (was !== p.digit) changes.push({ id: p.id, from: was, to: p.digit });
    }
  }
  // Left to right, as a counter reads.
  changes.sort((x, y) => order(x.id) - order(y.id));
  return { direction: direction(prev, next), changes };
}

/** The first time a figure is seen: every digit rolls up from 0 (a zero stays where it is). */
export function entrance(next: string): Plan {
  const changes: Change[] = [];
  for (const w of words(next)) {
    if (w.kind !== "word") continue;
    for (const p of w.parts) if (p.kind === "digit" && p.digit !== 0) changes.push({ id: p.id, from: 0, to: p.digit });
  }
  changes.sort((x, y) => order(x.id) - order(y.id));
  return { direction: 1, changes };
}

/** A column's place from the left, for ordering: higher word index (further left) and digit index first. */
function order(id: string): number {
  const m = /^w(\d+):d(\d+)$/.exec(id);
  return m ? -(Number(m[1]) * 1000 + Number(m[2])) : 0;
}

export const mod10 = (n: number) => ((n % 10) + 10) % 10;

/** Where a column is going, as a place on an endless number line (position p shows digit p mod 10): the nearest place
 * at or beyond `at` in the direction of travel that shows `to`. */
export function target(at: number, to: number, dir: 1 | -1): number {
  if (dir === 1) {
    const c = Math.ceil(at - 1e-6);
    return c + mod10(to - c);
  }
  const f = Math.floor(at + 1e-6);
  return f - mod10(f - to);
}
