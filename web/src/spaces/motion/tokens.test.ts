import { readFileSync, readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

import { TOKEN_FALLBACKS, bezier, ms } from "./tokens";

const HERE = dirname(fileURLToPath(import.meta.url));
const css = readFileSync(join(HERE, "motion.css"), "utf8");

describe("motion tokens", () => {
  it("the code's fallbacks are the CSS's values: there is one place", () => {
    for (const [name, value] of Object.entries(TOKEN_FALLBACKS)) {
      const m = new RegExp(`${name}:\\s*([^;]+);`).exec(css);
      expect(m, name).not.toBeNull();
      expect(m![1].trim()).toBe(value);
    }
  });

  it("has two or three durations and easings, and the spring is built with linear()", () => {
    const names = Object.keys(TOKEN_FALLBACKS);
    expect(names.filter((n) => n.startsWith("--mo-dur-"))).toHaveLength(3);
    expect(names.filter((n) => n.startsWith("--mo-ease-"))).toHaveLength(3);
    expect(TOKEN_FALLBACKS["--mo-ease-spring"]).toMatch(/^linear\(/);
    expect(ms(null, "--mo-dur-quick")).toBe(180);
    expect(ms(null, "--mo-dur-normal")).toBe(420);
    expect(ms(null, "--mo-dur-figure")).toBe(700);
  });

  it("no block writes a duration or an easing of its own", () => {
    const dirs = [join(HERE, "..", "blocks"), HERE];
    const offences: string[] = [];
    for (const dir of dirs) {
      for (const f of readdirSync(dir).filter((n) => n.endsWith(".css") && n !== "motion.css")) {
        readFileSync(join(dir, f), "utf8")
          .split("\n")
          .forEach((line, i) => {
            if (!/(^|[\s;{])(animation|transition)[a-z-]*:/.test(line)) return;
            const bare = line.replace(/var\([^)]*\)/g, "");
            if (/\d(ms|s)\b/.test(bare) && !/animation-delay/.test(line)) offences.push(`${f}:${i + 1}: ${line.trim()}`);
            if (/cubic-bezier|\bease(-in|-out|-in-out)?\b|linear\(/.test(bare)) offences.push(`${f}:${i + 1}: ${line.trim()}`);
          });
      }
    }
    expect(offences).toEqual([]);
  });
});

describe("bezier", () => {
  it("follows a cubic-bezier token and gives up on anything else", () => {
    const f = bezier("cubic-bezier(0.16, 1, 0.3, 1)")!;
    expect(f(0)).toBe(0);
    expect(f(1)).toBe(1);
    expect(f(0.2)).toBeGreaterThan(0.6); // arrives fast
    expect(bezier("linear(0, 1)")).toBeNull();
  });
});
