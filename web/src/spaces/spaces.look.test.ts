// @vitest-environment node
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { BAND_COUNT, bandFor } from "./SpaceFrame";
import { LOOKS } from "./types";

/**
 * The looks (DESIGN.md "Spaces"): every look gives every band the same nine role tokens, and every pair a block can
 * draw is worked out here from the values in looks.css, so a palette change that breaks contrast fails this test.
 * Text is 4.5:1, a mark and a hairline 3:1.
 */

const HERE = dirname(fileURLToPath(import.meta.url));
const read = (...p: string[]) => readFileSync(join(HERE, ...p), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
const looksCss = read("looks.css");

const ROLES = [
  "--look-band",
  "--look-ink",
  "--look-quiet",
  "--look-mark-1",
  "--look-mark-2",
  "--look-mark-3",
  "--look-on-mark-1",
  "--look-on-mark-2",
  "--look-on-mark-3",
] as const;

/** look -> band -> token -> value, from `[data-look="x"] [data-band="n"] { --token: value; }`. */
function readLooks(css: string): Record<string, Record<number, Record<string, string>>> {
  const out: Record<string, Record<number, Record<string, string>>> = {};
  for (const [, look, band, body] of css.matchAll(/\[data-look="([a-z]+)"\]\s+\[data-band="(\d)"\]\s*\{([^}]*)\}/g)) {
    const tokens: Record<string, string> = {};
    for (const [, name, value] of body.matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)) tokens[name] = value.trim();
    ((out[look] ??= {})[Number(band)] ??= {}), Object.assign(out[look][Number(band)], tokens);
  }
  return out;
}

const looks = readLooks(looksCss);

function luminance(hex: string): number {
  expect(hex).toMatch(/^#[0-9a-f]{6}$/i);
  const [r, g, b] = [1, 3, 5]
    .map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
function ratio(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

describe("looks.css", () => {
  it("has the looks the contract names, and no others", () => {
    expect(Object.keys(looks).sort()).toEqual([...LOOKS].sort());
  });

  for (const look of LOOKS) {
    describe(look, () => {
      const bands = looks[look] ?? {};

      it(`has ${BAND_COUNT} bands, each with the same nine role tokens`, () => {
        expect(Object.keys(bands).map(Number).sort()).toEqual([1, 2, 3, 4]);
        for (const n of [1, 2, 3, 4]) expect(Object.keys(bands[n]).sort(), `band ${n}`).toEqual([...ROLES].sort());
      });

      for (const n of [1, 2, 3, 4]) {
        const t = () => bands[n];
        it(`band ${n}: text, hairline, marks and text on marks reach their contrast`, () => {
          const fails: string[] = [];
          const need = (name: string, fg: string, bg: string, min: number) => {
            const r = ratio(fg, bg);
            if (r < min) fails.push(`${name} ${fg} on ${bg} is ${r.toFixed(2)}:1, needs ${min}:1`);
          };
          need("ink", t()["--look-ink"], t()["--look-band"], 4.5);
          need("quiet", t()["--look-quiet"], t()["--look-band"], 3);
          for (const i of [1, 2, 3]) {
            need(`mark-${i}`, t()[`--look-mark-${i}`], t()["--look-band"], 3);
            need(`on-mark-${i}`, t()[`--look-on-mark-${i}`], t()[`--look-mark-${i}`], 4.5);
          }
          expect(fails).toEqual([]);
        });

        it(`band ${n}: the three marks are three different colours`, () => {
          const marks = [1, 2, 3].map((i) => t()[`--look-mark-${i}`].toLowerCase());
          expect(new Set(marks).size).toBe(3);
        });
      }

      it("never puts two bands of the same colour side by side, however many blocks", () => {
        for (let i = 0; i < 30; i++) {
          expect(bands[bandFor(i)]["--look-band"], `block ${i}`).not.toBe(bands[bandFor(i + 1)]["--look-band"]);
        }
      });
    });
  }

  it("gives the hero its own colour, which no other band repeats", () => {
    for (const look of LOOKS) {
      const hero = looks[look][1]["--look-band"];
      for (const n of [2, 3, 4]) expect(looks[look][n]["--look-band"]).not.toBe(hero);
    }
  });
});

describe("the frame sits where the app's page area does", () => {
  // The frame bleeds to the edges of .main-viewport with negative margins that repeat its padding.
  const styles = read("..", "styles.css");
  const frame = read("spaces.css");
  const desktop = /\.main-viewport\s*\{[^}]*?padding:\s*([^;]+);/.exec(styles)?.[1].trim().split(/\s+/);
  const phone = /@media \(max-width: 900px\) \{[\s\S]*?\.main-viewport\s*\{\s*padding:\s*([^;]+);/.exec(styles)?.[1];
  const own = (name: string, from: string) => new RegExp(`${name}:\\s*([^;]+);`).exec(from)?.[1].trim();

  it("matches the desktop padding of .main-viewport (top and bottom)", () => {
    expect(desktop).toHaveLength(3);
    expect(own("--frame-pt", frame)).toBe(desktop?.[0]);
    expect(own("--frame-pb", frame)).toBe(desktop?.[2]);
  });

  it("matches the phone padding of .main-viewport: the top, and the bottom bar's height and 24px", () => {
    expect(phone).toBeTruthy();
    const [, top, , bottom] = /^(\S+)\s+(\S+)\s+(.+)$/.exec((phone as string).trim()) ?? [];
    const phoneFrame = /@media \(max-width: 900px\) \{\s*\.space-frame \{([^}]*)\}/.exec(frame)?.[1] ?? "";
    expect(own("--frame-pt", phoneFrame)).toBe(top);
    expect(own("--frame-pb", phoneFrame)).toBe(bottom);
  });
});
