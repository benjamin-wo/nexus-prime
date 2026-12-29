// @vitest-environment node
import { readdirSync, readFileSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

/**
 * Guards DESIGN.md's token-only rule in styles.css and the stylesheets split out of it (overlay.css).
 *
 * - Colour literals (hex, rgb(), rgba(), hsl(), hsla()) live only in `:root` blocks (the light tokens, the dark
 *   tokens under prefers-color-scheme and under data-theme). Everywhere else a colour is a `var(--token)`.
 *   `rgba(var(--rose-rgb), 0.16)` is fine: the colour is still a token.
 * - No linear-gradient / radial-gradient / conic-gradient, anywhere.
 * - A box-shadow is `none` or built only from `var(--shadow-*)` tokens: no coloured or glow shadows.
 * - font-family is `inherit`, a `var(--font-*)` token, or one of the stacks named in DESIGN.md.
 * - Spaces (DESIGN.md "Spaces"): the stylesheets under spaces/ follow the same rules, and a colour literal is
 *   allowed only in spaces/looks.css, inside a `[data-look="..."]` rule. Their other rules are at the end of this file.
 *
 * styles.css still breaks these rules in places the token and component PRs have not reached. Each one is
 * listed in KNOWN_OFFENDERS as "selector :: kind". The test fails on a violation that is not listed, and also
 * on a listed offender that no longer exists, so the list can only shrink. KNOWN_OFFENDERS MUST ONLY SHRINK:
 * never add to it to make a new rule pass, fix the rule; when you fix one, delete its line.
 */

type Kind = "colour" | "gradient" | "shadow" | "font";

const SRC = dirname(fileURLToPath(import.meta.url));
const CSS_PATH = join(SRC, "styles.css");
/** Split-out stylesheets are held to the same rules (styles.css is being split up, overlay.css first). */
const UI_DIR = join(SRC, "components/ui");
/** Spaces: the shared frame, the looks and every block's stylesheet (plan steps 1.2 and 1.4 to 1.7). */
const SPACES_DIR = join(SRC, "spaces");
const LOOKS_CSS = join(SPACES_DIR, "looks.css");
const FRAME_CSS = join(SPACES_DIR, "spaces.css");
function spacesCss(dir: string = SPACES_DIR): string[] {
  return readdirSync(dir, { withFileTypes: true })
    .sort((a, b) => a.name.localeCompare(b.name))
    .flatMap((e) => {
      const path = join(dir, e.name);
      if (e.isDirectory()) return spacesCss(path);
      return e.name.endsWith(".css") ? [path] : [];
    });
}
const OTHER_CSS = [
  join(SRC, "components/overlay/overlay.css"),
  join(SRC, "components/shell.css"),
  join(SRC, "health/body/body-map.css"),
  join(SRC, "health/health.css"),
  join(SRC, "pages/home.css"),
  join(SRC, "pages/invest.css"),
  join(SRC, "pages/money.css"),
  join(SRC, "pages/settings.css"),
  join(SRC, "pages/travel.css"),
  ...spacesCss().filter((f) => f !== LOOKS_CSS),
  ...readdirSync(UI_DIR).filter((f) => f.endsWith(".css")).sort().map((f) => join(UI_DIR, f)),
];

const FONT_STACKS = [
  // Paper: Bricolage Grotesque (headings, figures, UI) and Newsreader (body), plus mono.
  '"Bricolage Grotesque", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
  '"Newsreader", Georgia, "Times New Roman", serif',
  "ui-monospace, SFMono-Regular, Menlo, monospace",
];

const COLOUR_LITERAL = /#[0-9a-f]{3,8}\b|\b(?:rgba?|hsla?)\((?!\s*var\()/i;
const GRADIENT = /\b(?:linear|radial|conic)-gradient\(/i;

interface Decl { selector: string; prop: string; value: string }

function stripComments(css: string): string {
  return css.replace(/\/\*[\s\S]*?\*\//g, "");
}

/** A small CSS reader: every declaration with the selector it sits under (media blocks are looked through). */
function readDeclarations(css: string): Decl[] {
  const out: Decl[] = [];
  interface Block { kind: "group" | "rule" | "keyframes" | "skip"; selector: string }
  const stack: Block[] = [];
  let buf = "";
  let paren = 0;
  let quote = "";

  const owner = (): Block | undefined => {
    for (let i = stack.length - 1; i >= 0; i--) if (stack[i].kind !== "group") return stack[i];
    return undefined;
  };
  const flush = () => {
    const text = buf.trim();
    buf = "";
    const b = owner();
    if (!text || !b || b.kind === "skip") return;
    const at = text.indexOf(":");
    if (at < 0) return;
    out.push({ selector: b.selector, prop: text.slice(0, at).trim().toLowerCase(), value: text.slice(at + 1).trim() });
  };

  for (const ch of stripComments(css)) {
    if (quote) {
      buf += ch;
      if (ch === quote) quote = "";
      continue;
    }
    if (ch === '"' || ch === "'") { quote = ch; buf += ch; continue; }
    if (ch === "(") paren++;
    if (ch === ")") paren--;
    if (ch === "{" && paren === 0) {
      const prelude = buf.replace(/\s+/g, " ").trim();
      buf = "";
      const parent = owner();
      if (parent?.kind === "keyframes" || parent?.kind === "skip") {
        stack.push({ kind: parent.kind, selector: parent.selector }); // a keyframe step: same owner
      } else if (prelude.startsWith("@font-face")) {
        stack.push({ kind: "skip", selector: prelude });
      } else if (/^@(?:-\w+-)?keyframes/.test(prelude)) {
        stack.push({ kind: "keyframes", selector: prelude });
      } else if (prelude.startsWith("@")) {
        stack.push({ kind: "group", selector: prelude });
      } else {
        stack.push({ kind: "rule", selector: prelude });
      }
      continue;
    }
    if (ch === "}" && paren === 0) {
      flush();
      stack.pop();
      continue;
    }
    if (ch === ";" && paren === 0) { flush(); continue; }
    buf += ch;
  }
  return out;
}

const isRootSelector = (selector: string) =>
  selector.split(",").every((s) => s.trim().startsWith(":root"));

/** A rule that belongs to one look: `[data-look="track"] [data-band="2"]`, never `:root` or a bare element. */
const isLookSelector = (selector: string) =>
  selector.split(",").every((s) => /^\[data-look="[a-z]+"\](?:\s|$)/.test(s.trim()));

function violations(decls: Decl[], literalsIn: (selector: string) => boolean = isRootSelector): Map<string, { kind: Kind; value: string }> {
  const found = new Map<string, { kind: Kind; value: string }>();
  const add = (d: Decl, kind: Kind) => {
    const key = `${d.selector} :: ${kind}`;
    if (!found.has(key)) found.set(key, { kind, value: `${d.prop}: ${d.value}` });
  };
  for (const d of decls) {
    if (GRADIENT.test(d.value)) add(d, "gradient");
    if (d.prop === "box-shadow") {
      const parts = d.value.split(/,(?![^(]*\))/).map((p) => p.trim());
      const ok = d.value.trim() === "none" || parts.every((p) => /^var\(--shadow-[\w-]+\)$/.test(p));
      if (!ok) add(d, "shadow");
    }
    if (d.prop === "font-family") {
      const v = d.value.replace(/\s+/g, " ").trim();
      if (!(v === "inherit" || /^var\(--font-[\w-]+\)$/.test(v) || FONT_STACKS.includes(v))) add(d, "font");
    }
    if (!literalsIn(d.selector) && COLOUR_LITERAL.test(d.value) && !GRADIENT.test(d.value) && d.prop !== "box-shadow") {
      add(d, "colour");
    }
    // A coloured shadow or gradient also carries literals; they are reported once, as shadow or gradient.
  }
  return found;
}

// Today's violations. This list must only shrink (see the header).
const KNOWN_OFFENDERS: string[] = [
  ".day-strip[data-fade=\"both\"] :: gradient",
  ".day-strip[data-fade=\"end\"] :: gradient",
  ".day-strip[data-fade=\"start\"] :: gradient",
  ".drop-after :: shadow",
  ".drop-before :: shadow",
  ".key.over :: gradient",
  ".ledger td.select input[type=\"checkbox\"], .ledger th input[type=\"checkbox\"], .import-table td.select input[type=\"checkbox\"], .import-table th input[type=\"checkbox\"] :: shadow",
  ".ledger td.select input[type=\"checkbox\"]:checked, .ledger th input[type=\"checkbox\"]:checked, .import-table td.select input[type=\"checkbox\"]:checked, .import-table th input[type=\"checkbox\"]:checked :: shadow",
  ".money-seg-planned :: gradient",
  ".month-bar.over :: gradient",
  ".seg-btn[aria-pressed=\"true\"] :: shadow",
  ".voice-preset[aria-pressed=\"true\"] :: shadow",
];

const found = new Map([
  ...violations(readDeclarations([CSS_PATH, ...OTHER_CSS].map((f) => readFileSync(f, "utf8")).join("\n"))),
  // looks.css may hold colour literals, but only inside a look's own rules (`:root` is not one of them).
  ...violations(readDeclarations(readFileSync(LOOKS_CSS, "utf8")), isLookSelector),
]);

describe("styles.css follows DESIGN.md", () => {
  it("reads the token blocks", () => {
    const decls = readDeclarations(readFileSync(CSS_PATH, "utf8"));
    expect(decls.some((d) => isRootSelector(d.selector) && d.prop === "--bg-shell")).toBe(true);
    expect(decls.length).toBeGreaterThan(1000);
  });

  for (const [label, kind] of [
    ["colour literals outside :root", "colour"],
    ["gradients", "gradient"],
    ["box-shadows that are not --shadow-* tokens", "shadow"],
    ["font-family that is not a token or the allowed stack", "font"],
  ] as const) {
    const known = KNOWN_OFFENDERS.filter((k) => k.endsWith(` :: ${kind}`));
    const now = [...found].filter(([, v]) => v.kind === kind);

    it(`has no new ${label}`, () => {
      const fresh = now.filter(([k]) => !known.includes(k)).map(([k, v]) => `${k}  (${v.value})`);
      expect(fresh).toEqual([]);
    });

    it(`has no stale KNOWN_OFFENDERS for ${label} (delete the line)`, () => {
      const stale = known.filter((k) => !found.has(k));
      expect(stale).toEqual([]);
    });
  }
});

/**
 * Buttons and chips are written with the building blocks in components/ui (Button, ButtonLink, Chip, ChipGroup),
 * not as raw markup. Pages not yet redone still write the classes by hand; this counts them (in .tsx outside
 * components/ui, tests left out): a string that starts with a btn class (`className="btn …"`, `{`btn …`}`, a
 * ternary's `"btn-primary"`) and a "day-pill" or "ask-chip" class anywhere in a class string.
 * RAW_CONTROLS is 0 and stays 0: new code must use the components (Button, ButtonLink, Chip, ChipGroup), never raw
 * markup with these classes.
 */
const RAW_CONTROLS = 0;
const RAW_CONTROL = /["'`]btn\b|["'`\s]day-pill\b|["'`\s]ask-chip\b/g;

function tsxFiles(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const path = join(dir, e.name);
    if (e.isDirectory()) return path === UI_DIR ? [] : tsxFiles(path);
    return e.name.endsWith(".tsx") && !/\.test\.tsx$/.test(e.name) ? [path] : [];
  });
}

describe("buttons and chips use components/ui", () => {
  const counts = tsxFiles(SRC)
    .map((f) => [relative(SRC, f), (readFileSync(f, "utf8").match(RAW_CONTROL) ?? []).length] as const)
    .filter(([, n]) => n > 0);
  const total = counts.reduce((sum, [, n]) => sum + n, 0);

  it(`has no more than ${RAW_CONTROLS} raw .btn / .day-pill / .ask-chip controls`, () => {
    expect(total, `use Button or Chip from components/ui; by file: ${JSON.stringify(counts)}`).toBeLessThanOrEqual(
      RAW_CONTROLS,
    );
  });
});

/**
 * Tokens and helpers Paper removed (DESIGN.md). They must not come back anywhere in web/src, in CSS or TSX.
 * Their uses were moved to the Paper tokens: --bg-raised, --bg-input, --text-secondary, --pal-slate, --rose-accent.
 */
const REMOVED = [
  "--hero-top", "--hero-mid", "--hero-fade",
  "--nexus-from", "--nexus-to",
  "--accent-glow", "--accent-soft", "--accent-rgb", "--danger-rgb",
  "--emerald-soft", "--status-warning-soft", "--emerald-border", "--status-warning-border", "--sky-soft",
  "--title-accent",
  "--cyan-accent", "--cyan-text", "--sky-accent", "--sky-text", "--pal-teal",
  "--pal-lime", "--bar-active-bg", "--nav-active-glyph",
  "--tabs-bg", "--tab-active-bg",
  "--shadow-frame", "--shadow-card", "--shadow-tab", "--shadow-bar", "--shadow-slim",
  "accent-serif", "AccentTitle",
];

function sourceFiles(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const path = join(dir, e.name);
    if (e.isDirectory()) return sourceFiles(path);
    return /\.(css|tsx?)$/.test(e.name) && path !== fileURLToPath(import.meta.url) ? [path] : [];
  });
}

describe("removed Paper tokens stay removed", () => {
  it("appear nowhere in web/src", () => {
    const hits = sourceFiles(SRC).flatMap((f) => {
      const text = readFileSync(f, "utf8");
      return REMOVED.filter((t) => new RegExp(`${t.replace(/[-]/g, "\\-")}(?![\\w-])`).test(text)).map((t) => `${relative(SRC, f)}: ${t}`);
    });
    expect(hits).toEqual([]);
  });
});

/**
 * The earth hues (--pal-earth-*) are data colours (DESIGN.md sections 2 and 8): the fill, background or stroke of a
 * chart mark or a category swatch. Never text, and never a button, chip, link or control's edge.
 */
describe("earth data hues stay in data", () => {
  const EARTH = /--pal-earth-/;
  const DATA_PROPS = new Set(["background", "background-color", "fill", "stroke"]);
  const CONTROL = /\b(?:btn|button|chip|link|tab|switch|field|input|select|ask-chip|day-pill|seg-btn)\b|^a\b|[\s,]a[:\s,.[]|\ba:/;
  const decls = readDeclarations([CSS_PATH, ...OTHER_CSS].map((f) => readFileSync(f, "utf8")).join("\n"));
  const uses = decls.filter((d) => !isRootSelector(d.selector) && EARTH.test(d.value));

  it("finds the earth tokens in use", () => {
    expect(uses.length).toBeGreaterThan(3);
  });

  it("are only used as a background, fill or stroke", () => {
    const bad = uses.filter((d) => !DATA_PROPS.has(d.prop)).map((d) => `${d.selector} { ${d.prop}: ${d.value} }`);
    expect(bad).toEqual([]);
  });

  it("are never on button, chip or link rules", () => {
    const bad = uses.filter((d) => CONTROL.test(d.selector)).map((d) => d.selector);
    expect(bad).toEqual([]);
  });

  it("are defined only in :root", () => {
    const defs = decls.filter((d) => d.prop.startsWith("--pal-earth-"));
    expect(defs.length).toBeGreaterThanOrEqual(9); // three hues, light + the dark set twice
    expect(defs.every((d) => isRootSelector(d.selector))).toBe(true);
  });

  it("are not used as a colour in markup (no text colour, no inline colour)", () => {
    const hits = sourceFiles(SRC)
      .filter((f) => /\.tsx?$/.test(f))
      .flatMap((f) => {
        const lines = readFileSync(f, "utf8").split("\n");
        return lines
          .map((l, i) => ({ l, i }))
          .filter(({ l }) => EARTH.test(l) && /\bcolor\s*:|\bcolor=/.test(l.replace(/background(Color)?\s*:/g, "")))
          .map(({ i }) => `${relative(SRC, f)}:${i + 1}`);
      });
    expect(hits).toEqual([]);
  });
});

/** The pairs DESIGN.md section 2 promises (4.5:1 for text, 3:1 for a field's edge and a chart mark), worked out
 * from the tokens each rule really uses, in both schemes. */
describe("contrast of the chat bubble, fields and cash flow bars", () => {
  const decls = readDeclarations(readFileSync(CSS_PATH, "utf8"));
  const token = (name: string, dark: boolean): string => {
    const of = (selector: string) => decls.find((d) => d.selector === selector && d.prop === name)?.value;
    return (dark ? of(':root[data-theme="dark"]') : undefined) ?? of(":root") ?? "";
  };
  /** The token a rule sets a property to: the last declaration wins, and it must be a single token. */
  const tokenOf = (selector: string, prop: string): string => {
    const value = decls.filter((d) => d.selector === selector && d.prop === prop).at(-1)?.value ?? "";
    const name = /var\((--[\w-]+)\)/.exec(value)?.[1];
    if (!name) throw new Error(`${selector} sets no ${prop} token (${value})`);
    return name;
  };
  const luminance = (hex: string): number => {
    expect(hex).toMatch(/^#[0-9a-f]{6}$/i);
    const [r, g, b] = [1, 3, 5]
      .map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
      .map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const ratio = (a: string, b: string): number => {
    const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
    return (hi + 0.05) / (lo + 0.05);
  };
  const INPUT = ".input, select.input, textarea.input";

  for (const dark of [false, true]) {
    const scheme = dark ? "dark" : "light";
    it(`holds in the ${scheme} scheme`, () => {
      const on = (a: string, b: string) => ratio(token(a, dark), token(b, dark));
      expect(on(tokenOf(".msg-user .msg-via", "color"), tokenOf(".msg-user", "background"))).toBeGreaterThanOrEqual(4.5);
      for (const ground of ["--bg-shell", "--bg-card"])
        expect(on(tokenOf(INPUT, "border"), ground)).toBeGreaterThanOrEqual(3);
      for (const bar of [".cal-bar.out", ".cal-bar.in"])
        expect(on(tokenOf(bar, "background"), tokenOf(".cal-day", "background"))).toBeGreaterThanOrEqual(3);
    });
  }

  it("tells spent from money in by shape, not only by colour", () => {
    expect(tokenOf(".cal-bar.out", "background")).not.toBe(tokenOf(".cal-bar.in", "background"));
    expect(decls.some((d) => d.selector === ".cal-bar.in" && d.prop === "flex-basis")).toBe(true);
  });
});

/**
 * Spaces (DESIGN.md "Spaces"): a look's colours live only in spaces/looks.css and every rule there belongs to one
 * look; a block or the frame uses the `--look-*` role tokens and never a colour of its own; and a block never owns
 * its height, its position on the page or a scroll. The contrast of the looks is worked out in
 * spaces/spaces.look.test.ts.
 */
describe("spaces follow DESIGN.md", () => {
  const files = spacesCss();
  const decls = (f: string) => readDeclarations(readFileSync(f, "utf8"));
  const others = files.filter((f) => f !== LOOKS_CSS);

  it("finds the looks and the frame", () => {
    expect(files.map((f) => relative(SPACES_DIR, f))).toEqual(expect.arrayContaining(["looks.css", "spaces.css"]));
  });

  it("scopes every rule in looks.css to one look, never :root or the rest of the app", () => {
    const loose = decls(LOOKS_CSS).filter((d) => !isLookSelector(d.selector)).map((d) => d.selector);
    expect(loose).toEqual([]);
    expect(decls(LOOKS_CSS).length).toBeGreaterThan(40);
  });

  it("has no colour literal in any other stylesheet under spaces/, even in :root", () => {
    const bad = others.flatMap((f) =>
      decls(f)
        .filter((d) => COLOUR_LITERAL.test(d.value) || /\b(?:white|black)\b/i.test(d.value))
        .map((d) => `${relative(SRC, f)}: ${d.selector} { ${d.prop}: ${d.value} }`),
    );
    expect(bad).toEqual([]);
  });

  it("has no colour literal in a space's markup", () => {
    const bad = sourceFiles(SPACES_DIR)
      .filter((f) => /\.tsx?$/.test(f) && !/\.test\.tsx?$/.test(f))
      .filter((f) => COLOUR_LITERAL.test(readFileSync(f, "utf8").replace(/\/\*[\s\S]*?\*\/|\/\/.*$/gm, "")))
      .map((f) => relative(SRC, f));
    expect(bad).toEqual([]);
  });

  it("defines the --look-* tokens only in looks.css, and uses them only inside spaces/", () => {
    const defined = others.flatMap((f) => decls(f).filter((d) => d.prop.startsWith("--look-")).map((d) => `${relative(SRC, f)}: ${d.prop}`));
    expect(defined).toEqual([]);
    const outside = sourceFiles(SRC)
      .filter((f) => !f.startsWith(`${SPACES_DIR}/`) && f !== fileURLToPath(import.meta.url))
      .filter((f) => /--look-/.test(readFileSync(f, "utf8")))
      .map((f) => relative(SRC, f));
    expect(outside).toEqual([]);
  });

  it("gives a block no fixed or sticky position and no scroll, and the frame no height of its own", () => {
    // Heights of a block's own shapes (a bar, a tick) are measured by the block lab; the frame has none to set.
    const FLEXIBLE = /^(?:auto|inherit|initial|unset|0|100%|fit-content|min-content|max-content)$/;
    const bad = files.flatMap((f) =>
      decls(f)
        .filter(
          (d) =>
            (f === FRAME_CSS &&
              /^(?:height|max-height|block-size|max-block-size)$/.test(d.prop) &&
              !FLEXIBLE.test(d.value.replace(/\s*!important$/, ""))) ||
            (d.prop === "position" && /^(?:fixed|sticky)\b/.test(d.value)) ||
            (/^overflow(?:-[xy])?$/.test(d.prop) && /\b(?:auto|scroll)\b/.test(d.value)),
        )
        .map((d) => `${relative(SRC, f)}: ${d.selector} { ${d.prop}: ${d.value} }`),
    );
    expect(bad).toEqual([]);
  });

  it("answers to its own width: container queries, not viewport media queries, for a block's layout", () => {
    // The frame may use @media for the page area it sits in; a block's own stylesheet (blocks/) may not.
    const bad = files
      .filter((f) => relative(SPACES_DIR, f).startsWith("blocks/"))
      .filter((f) => /@media[^{]*\b(?:min|max)-(?:width|height)\b/.test(readFileSync(f, "utf8")))
      .map((f) => relative(SRC, f));
    expect(bad).toEqual([]);
  });

  it("moves nothing under prefers-reduced-motion: every animation sits in a no-preference query", () => {
    const text = files.map((f) => readFileSync(f, "utf8").replace(/\/\*[\s\S]*?\*\//g, "")).join("\n");
    // Drop each `@media (prefers-reduced-motion: no-preference) { ... }` whole, braces balanced.
    let outside = "";
    for (let i = 0; i < text.length; ) {
      const at = text.slice(i).search(/@media\s*\(prefers-reduced-motion:\s*no-preference\)\s*\{/);
      if (at < 0) { outside += text.slice(i); break; }
      outside += text.slice(i, i + at);
      let depth = 0;
      let j = i + at + text.slice(i + at).indexOf("{");
      for (; j < text.length; j++) {
        if (text[j] === "{") depth++;
        if (text[j] === "}" && --depth === 0) break;
      }
      i = j + 1;
    }
    expect(outside).not.toMatch(/(?:^|[;{\s])animation(?:-name)?\s*:/);
    expect(outside).not.toMatch(/(?:^|[;{\s])transition\s*:(?!\s*none)/);
  });
});
