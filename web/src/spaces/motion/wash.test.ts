// @vitest-environment node
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

/**
 * A changed table cell is washed with the look's ink at a low opacity (effects.ts `wash`), over text that is also the look's
 * ink. This reads every band the looks define and checks that text keeps 4.5:1 at the strongest the wash ever gets.
 */
const DIR = dirname(fileURLToPath(import.meta.url));
const PEAK = 0.1;
const rgb = (hex: string) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
const lin = (c: number) => ((c /= 255) <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
const lum = ([r, g, b]: number[]) => 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
const ratio = (a: number[], b: number[]) => {
  const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
};

describe("the wash on a changed cell", () => {
  const css = readFileSync(join(DIR, "../looks.css"), "utf8");
  const pairs = [...css.matchAll(/--look-band:\s*(#[0-9a-fA-F]{6});[^}]*?--look-ink:\s*(#[0-9a-fA-F]{6});/g)].map((m) => [m[1], m[2]]);

  it("finds the bands of both looks", () => {
    expect(pairs.length).toBeGreaterThanOrEqual(8);
  });

  it("keeps ink on band at 4.5:1 or better at its peak, in every band of every look", () => {
    for (const [band, ink] of pairs) {
      const b = rgb(band);
      const i = rgb(ink);
      const washed = b.map((c, k) => c * (1 - PEAK) + i[k] * PEAK);
      expect(ratio(i, washed), `${ink} on ${band} washed`).toBeGreaterThanOrEqual(4.5);
    }
  });

  it("uses a peak opacity no stronger than the one checked here", () => {
    const effects = readFileSync(join(DIR, "effects.ts"), "utf8");
    const peaks = [...effects.matchAll(/opacity:\s*([0-9.]+)/g)].map((m) => Number(m[1]));
    for (const p of peaks) expect(p).toBeLessThanOrEqual(PEAK);
  });
});
