import { LAYOUT_LIMITS, LOOKS, type Look } from "../types";

/**
 * Random layouts for the block lab: a few blocks in a look, chosen from a fixed seed so a failure comes back
 * with the same blocks. A layout is valid by the rules of plan step 1.1: one to eight blocks, each a block
 * the lab knows, a heading of at most 40 characters, and no block twice with the same data.
 */

export const LAYOUT_SEED = 20261229;
export const LAYOUT_COUNT = 30;

export type LabLayoutBlock = { block: string; example: string; heading: string };
export type LabLayout = { index: number; seed: number; look: Look; blocks: LabLayoutBlock[] };
export type Catalogue = { name: string; examples: { name: string; heading: string }[] }[];

/** A small seeded generator (mulberry32): the same seed gives the same numbers on every machine. */
export function rng(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function makeLayout(seed: number, index: number, catalogue: Catalogue): LabLayout {
  const next = rng(Math.imul(seed ^ 0x9e3779b1, index + 1) ^ index);
  const pairs = catalogue
    .filter((b) => b.examples.length > 0)
    .flatMap((b) => b.examples.map((e) => ({ block: b.name, example: e.name, heading: e.heading })))
    .sort((x, y) => `${x.block}/${x.example}`.localeCompare(`${y.block}/${y.example}`));
  const look = LOOKS[Math.floor(next() * LOOKS.length)];
  const count = Math.min(pairs.length, 1 + Math.floor(next() * LAYOUT_LIMITS.maxBlocks));
  const blocks: LabLayoutBlock[] = [];
  for (let i = 0; i < count; i++) {
    const at = Math.floor(next() * pairs.length);
    const [pick] = pairs.splice(at, 1);
    blocks.push({ ...pick, heading: pick.heading.slice(0, LAYOUT_LIMITS.maxHeading) });
  }
  return { index, seed, look, blocks };
}

/** The rules a layout must meet, as a list of what is wrong with it (empty when it is valid). */
export function layoutProblems(layout: LabLayout, known: readonly string[]): string[] {
  const problems: string[] = [];
  const n = layout.blocks.length;
  if (n < 1 || n > LAYOUT_LIMITS.maxBlocks) problems.push(`${n} blocks`);
  if (!(LOOKS as readonly string[]).includes(layout.look)) problems.push(`look ${layout.look}`);
  const seen = new Set<string>();
  for (const b of layout.blocks) {
    if (!known.includes(b.block)) problems.push(`unknown block ${b.block}`);
    if (b.heading.length > LAYOUT_LIMITS.maxHeading) problems.push(`heading too long on ${b.block}`);
    const key = `${b.block}/${b.example}`;
    if (seen.has(key)) problems.push(`${key} twice`);
    seen.add(key);
  }
  return problems;
}
