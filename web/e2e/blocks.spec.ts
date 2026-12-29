import { readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test, type Page } from "@playwright/test";

import { LAYOUT_COUNT, LAYOUT_SEED } from "../src/spaces/lab/layouts";
import { LOOKS } from "../src/spaces/types";

/**
 * The block checks (ADR 0009, plan step 1.3). Every block in `src/spaces/blocks/` is drawn by the block lab (its own
 * build, `vite build --mode lab`, served from dist-lab) on the real space frame, in each look, in the hero band and
 * in the ordinary bands, with every example its `<name>.examples.ts` gives, and measured at 320, 390 and 1280 px:
 *
 *   sideways    the page does not scroll sideways, and nothing in the block, text or box, sticks out of it
 *   clipped     no text is cut off by a box (overflow, ellipsis, a line clamp) or hides behind a scroll
 *   overlap     no two pieces of text sit on top of each other
 *   tap         every control has a hit area of 44 x 44 px (the way e2e/tap-targets.spec.ts measures it)
 *   contrast    text is 4.5:1 against what it sits on (3:1 for large text)
 *   small-text  no drawn text is under 13px (an SVG's text is measured after its scaling)
 *   structure   no fixed or sticky position, no scrolling of its own, no margin outside the block
 *   ids         no id appears twice on a page
 *   motion      with reduced motion on, nothing is still moving
 *   error       a block that cannot be drawn, throws, or is listed without examples or without a component
 *   page errors no uncaught exception, console error or failed request while it loads
 *
 * Each failure names the block, the example, the look, the band and the width. Thirty random layouts from a fixed
 * seed (`LAYOUT_SEED`) are measured the same way, a few blocks together on one page.
 *
 * The one allowed opt-out is WCAG 2.5.8's "equivalent" exception: a control smaller than 44 px may say
 * `data-tap-equivalent="<key>"` when another control in the same block does the same job at full size and says
 * `data-tap-key="<key>"`. The check then requires that full-size control to exist and to measure 44 px. Nothing else
 * is waived; a real control belongs in the CSS at 44 px.
 *
 * It aims at under two minutes: a page holds every example of a block, so there is one page load for each block,
 * look and band group, not one for each example. The deliberately broken blocks at the end are written here as markup
 * and put into the lab's page by the test, so they never exist in the library or in either build.
 */

const BLOCKS_DIR = join(dirname(fileURLToPath(import.meta.url)), "../src/spaces/blocks");
const WIDTHS = [320, 390, 1280] as const;
const REQUIRED_STATES = ["empty", "one", "typical", "full", "longest"];
const BAND_GROUPS = ["hero", "ordinary"] as const;

type Check = "sideways" | "clipped" | "overlap" | "tap" | "contrast" | "small-text" | "structure" | "ids" | "motion" | "error";
type Violation = { check: Check; block: string; example: string; look: string; band: string; width: number; detail: string };

/** The blocks there are: a name for each examples file and each component file (a half-built block still counts). */
function blockNames(): string[] {
  const names = new Set<string>();
  for (const file of readdirSync(BLOCKS_DIR)) {
    const examples = /^(\w+)\.examples\.ts$/.exec(file);
    const component = /^(\w+)\.tsx$/.exec(file);
    if (examples) names.add(examples[1].toLowerCase());
    else if (component && !/\.test\.tsx$/.test(file)) names.add(component[1].toLowerCase());
  }
  return [...names].sort();
}

/**
 * Everything the checks measure, run inside the page. It must stay self-contained: Playwright sends its source to
 * the browser, so it can use nothing from this file.
 */
function inPage(arg: { width: number; reduced: boolean; tapMin: number; minText: number }): Violation[] {
  const out: Violation[] = [];
  const TOL = 1;
  const examples = Array.from(document.querySelectorAll<HTMLElement>("[data-lab-example]"));

  // Movement first: under reduced motion nothing may still be running; otherwise let every animation finish, so the
  // measures below are of the finished page.
  const running = document.getAnimations().filter((a) => a.playState === "running" || a.pending);
  const targetOf = (a: Animation) => (a.effect as KeyframeEffect | null)?.target ?? null;

  const labelOf = (el: Element | null) => {
    const ex = el?.closest<HTMLElement>("[data-lab-example]");
    return ex
      ? { block: ex.dataset.block ?? "?", example: ex.dataset.example ?? "?", look: ex.dataset.look ?? "?", band: ex.dataset.band ?? "?" }
      : { block: "(page)", example: "-", look: "-", band: "-" };
  };
  const add = (el: Element | null, check: Check, detail: string) => out.push({ check, ...labelOf(el), width: arg.width, detail });
  const name = (el: Element) => {
    const cls = typeof el.className === "string" ? el.className.trim().split(/\s+/).filter(Boolean).slice(0, 2).join(".") : "";
    return el.tagName.toLowerCase() + (cls ? `.${cls}` : "");
  };
  const snip = (text: string) => `"${text.replace(/\s+/g, " ").trim().slice(0, 40)}"`;

  if (arg.reduced) {
    for (const a of running) {
      const target = targetOf(a);
      if (target && target.closest("[data-lab-example]")) {
        add(target, "motion", `${name(target)} is still animating (${(a as CSSAnimation).animationName ?? (a as CSSTransition).transitionProperty ?? "an animation"}) with reduced motion on`);
      }
    }
  } else {
    for (const a of running) {
      try {
        a.finish();
      } catch {
        a.cancel(); // an endless one
      }
    }
  }

  // The page itself.
  const root = document.documentElement;
  if (root.scrollWidth > root.clientWidth + TOL) add(null, "sideways", `the page scrolls sideways: ${root.scrollWidth}px of content in ${root.clientWidth}px`);
  for (const el of Array.from(document.querySelectorAll("[data-lab-error], .space-block-error"))) {
    add(el, "error", snip(el.textContent ?? "") || "a block could not be drawn");
  }
  if (examples.length === 0) add(null, "error", "the page drew no block at all");

  // Colours and sizes, read the way the eye gets them.
  const ctx = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
  const rgba = (css: string): [number, number, number, number] => {
    if (!ctx) return [0, 0, 0, 1];
    ctx.clearRect(0, 0, 1, 1);
    ctx.fillStyle = "#000";
    ctx.fillStyle = css;
    ctx.fillRect(0, 0, 1, 1);
    const d = ctx.getImageData(0, 0, 1, 1).data;
    return [d[0], d[1], d[2], d[3] / 255];
  };
  const lum = (c: number[]) => {
    const f = (v: number) => {
      const s = v / 255;
      return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
    };
    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]);
  };
  const over = (top: number[], alpha: number, under: number[]) => [0, 1, 2].map((i) => top[i] * alpha + under[i] * (1 - alpha));
  /** Lay the colours that sit under a text over each other, top first, until one is solid; null for an image or gradient. */
  const stackColour = (under: Element[]): number[] | null => {
    const layers: [number, number, number, number][] = [];
    for (const a of under) {
      const cs = getComputedStyle(a);
      if (a instanceof SVGElement) {
        // a shape in an SVG is painted with its fill
        if (!/^(circle|ellipse|rect|path|polygon|polyline)$/i.test(a.tagName) || cs.fill === "none") continue;
        const c = rgba(cs.fill);
        const alpha = c[3] * Number(cs.fillOpacity) * Number(cs.opacity);
        if (alpha > 0) layers.push([c[0], c[1], c[2], alpha]);
        if (alpha >= 1) break;
        continue;
      }
      if (cs.backgroundImage !== "none") return null;
      const c = rgba(cs.backgroundColor);
      if (c[3] > 0) layers.push(c);
      if (c[3] >= 1) break;
    }
    let base = [255, 255, 255];
    for (const c of layers.reverse()) base = over(c, c[3], base);
    return base;
  };
  /**
   * What the text sits on: everything painted under it at its centre (a parent's background, a sibling's, an SVG
   * shape's fill). Falls back to the parents when the point cannot be hit.
   */
  const backdrop = (el: Element, rect: DOMRect | null): number[] | null => {
    if (rect) {
      const stack = document.elementsFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2);
      // the text's own box and everything below it; what sits above it (its own children) is the text itself
      const at = stack.indexOf(el);
      if (at >= 0) return stackColour(stack.slice(at));
    }
    const chain: Element[] = [];
    for (let a: Element | null = el; a; a = a.parentElement) chain.push(a);
    return stackColour(chain);
  };
  const opacityOf = (el: Element) => {
    let o = 1;
    for (let a: Element | null = el; a; a = a.parentElement) o *= Number(getComputedStyle(a).opacity);
    return o;
  };

  const isVisible = (el: Element) => {
    const cs = getComputedStyle(el);
    if (cs.visibility === "hidden" || cs.display === "none") return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  /** Read out but not drawn (a visually hidden label): a box of one pixel or less, on the element or above it. */
  const hiddenBox = (el: Element, upTo: Element) => {
    for (let a: Element | null = el; a && a !== upTo.parentElement; a = a.parentElement) {
      const r = a.getBoundingClientRect();
      if (r.width <= 1 && r.height <= 1) return true;
    }
    return false;
  };
  const clips = (cs: CSSStyleDeclaration) => cs.overflowX !== "visible" || cs.overflowY !== "visible";

  const ids = new Map<string, Element[]>();

  for (const ex of examples) {
    const box = ex.getBoundingClientRect();

    // Text, line by line.
    type Piece = { el: Element; rect: DOMRect; text: string };
    const pieces: Piece[] = [];
    const walker = document.createTreeWalker(ex, NodeFilter.SHOW_TEXT);
    const seenForColour = new Set<Element>();
    const jobs: { el: Element; text: string; size: number; firstRect: DOMRect | null }[] = [];
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      const text = n.textContent ?? "";
      const el = n.parentElement;
      if (!el || !text.trim() || /^(script|style|title)$/i.test(el.tagName)) continue;
      if (!isVisible(el) || hiddenBox(el, ex)) continue;
      const range = document.createRange();
      range.selectNodeContents(n);
      const rects = Array.from(range.getClientRects()).filter((r) => r.width > 0.5 && r.height > 0.5);
      for (const rect of rects) pieces.push({ el, rect, text });

      // small-text
      const cs = getComputedStyle(el);
      let size = parseFloat(cs.fontSize);
      if (el instanceof SVGGraphicsElement) {
        const m = el.getScreenCTM();
        if (m) size *= Math.hypot(m.a, m.b);
      }
      if (size < arg.minText - 0.01) add(el, "small-text", `${name(el)} ${snip(text)} is ${size.toFixed(1)}px, under ${arg.minText}px`);

      // contrast, once for each element, after the rest (it scrolls the text into view to see what is behind it)
      if (!seenForColour.has(el)) {
        seenForColour.add(el);
        jobs.push({ el, text, size, firstRect: rects[0] ?? null });
      }

      // sideways, for text: it must stay inside the block
      for (const rect of rects) {
        if (rect.left < box.left - TOL || rect.right > box.right + TOL) {
          add(el, "sideways", `${name(el)} ${snip(text)} sticks out of the block by ${Math.round(Math.max(box.left - rect.left, rect.right - box.right))}px`);
          break;
        }
      }
      // clipped: a box above it that cuts, or scrolls, what it holds
      let flagged = false;
      for (let a: Element | null = el; a && !flagged; a = a.parentElement) {
        const acs = getComputedStyle(a);
        if (clips(acs) && acs.display !== "inline") {
          const r = a.getBoundingClientRect();
          const l = r.left + a.clientLeft;
          const t = r.top + a.clientTop;
          for (const rect of rects) {
            const outX = acs.overflowX !== "visible" && (rect.left < l - TOL || rect.right > l + a.clientWidth + TOL);
            const outY = acs.overflowY !== "visible" && (rect.top < t - TOL || rect.bottom > t + a.clientHeight + TOL);
            if (outX || outY) {
              add(el, "clipped", `${name(el)} ${snip(text)} is cut off by ${name(a)}`);
              flagged = true;
              break;
            }
          }
        }
        if (a === ex) break;
      }
    }

    // overlap: two lines of different text that share more than a sliver of the same place
    let overlaps = 0;
    for (let i = 0; i < pieces.length && overlaps < 3; i++) {
      for (let j = i + 1; j < pieces.length && overlaps < 3; j++) {
        const a = pieces[i];
        const b = pieces[j];
        if (a.el === b.el) continue;
        const w = Math.min(a.rect.right, b.rect.right) - Math.max(a.rect.left, b.rect.left);
        const h = Math.min(a.rect.bottom, b.rect.bottom) - Math.max(a.rect.top, b.rect.top);
        if (w > 2 && h > 0.35 * Math.min(a.rect.height, b.rect.height)) {
          add(a.el, "overlap", `${snip(a.text)} (${name(a.el)}) overlaps ${snip(b.text)} (${name(b.el)})`);
          overlaps++;
        }
      }
    }

    // sideways, for boxes: what shows of an element must stay inside the block
    if (ex.scrollWidth > ex.clientWidth + TOL) add(ex, "sideways", `the block's box scrolls sideways: ${ex.scrollWidth}px in ${ex.clientWidth}px`);
    let wide = 0;
    for (const el of Array.from(ex.querySelectorAll("*"))) {
      if (wide >= 3 || !isVisible(el) || hiddenBox(el, ex)) continue;
      const r = el.getBoundingClientRect();
      let left = r.left;
      let right = r.right;
      for (let a = el.parentElement; a && a !== ex.parentElement; a = a.parentElement) {
        if (clips(getComputedStyle(a))) {
          const ar = a.getBoundingClientRect();
          left = Math.max(left, ar.left + a.clientLeft);
          right = Math.min(right, ar.left + a.clientLeft + a.clientWidth);
        }
      }
      if (right > left && (left < box.left - TOL || right > box.right + TOL)) {
        add(el, "sideways", `${name(el)} reaches ${Math.round(Math.max(box.left - left, right - box.right))}px outside the block`);
        wide++;
      }
    }

    // structure
    for (const child of Array.from(ex.children)) {
      const cs = getComputedStyle(child);
      const margins = [cs.marginTop, cs.marginRight, cs.marginBottom, cs.marginLeft].map(parseFloat);
      if (margins.some((m) => Math.abs(m) > 0.5)) add(child, "structure", `${name(child)} has a margin outside the block (${margins.join(" ")}); the frame sets the space`);
    }
    for (const el of Array.from(ex.querySelectorAll("*"))) {
      const cs = getComputedStyle(el);
      if (cs.position === "fixed" || cs.position === "sticky") add(el, "structure", `${name(el)} is position: ${cs.position}`);
      if ((cs.overflowX === "auto" || cs.overflowX === "scroll" || cs.overflowY === "auto" || cs.overflowY === "scroll") && (el.scrollWidth > el.clientWidth + TOL || el.scrollHeight > el.clientHeight + TOL)) {
        add(el, "structure", `${name(el)} scrolls inside the block`);
      }
      if (el.id) ids.set(el.id, [...(ids.get(el.id) ?? []), el]);
    }

    // tap targets: walk out from a control's centre for as long as a tap would still land on it
    const CONTROLS =
      'button, a[href], [role="button"], [role="tab"], [role="switch"], [role="checkbox"], [role="link"], input:not([type="hidden"]), select, textarea, summary, [tabindex]:not([tabindex="-1"])';
    const own = (el: Element, x: number, y: number) => {
      const hit = document.elementFromPoint(x, y);
      if (!hit) return false;
      if (el === hit || el.contains(hit)) return true;
      const label = hit.closest("label");
      return !!label && (label as HTMLLabelElement).control === el;
    };
    const run = (el: Element, x: number, y: number, dx: number, dy: number) => {
      let n = 0;
      while (n < 60 && own(el, x + dx * (n + 1), y + dy * (n + 1))) n++;
      return n;
    };
    /** The hit area of a control in px, or null when it cannot be tapped at all (it is hidden or covered). */
    const hitArea = (el: HTMLElement) => {
      el.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
      const r = el.getBoundingClientRect();
      const cx = Math.round(r.left + r.width / 2);
      const cy = Math.round(r.top + r.height / 2);
      if (!own(el, cx, cy)) return null;
      return { w: 1 + run(el, cx, cy, -1, 0) + run(el, cx, cy, 1, 0), h: 1 + run(el, cx, cy, 0, -1) + run(el, cx, cy, 0, 1), r };
    };
    const controls = Array.from(ex.querySelectorAll<HTMLElement>(CONTROLS)).filter((el) => {
      if (el.closest("[aria-hidden='true'], [inert], [hidden]")) return false;
      const cs = getComputedStyle(el);
      if (cs.visibility === "hidden" || cs.display === "none" || cs.pointerEvents === "none") return false;
      if ((el as HTMLButtonElement).disabled) return false;
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0;
    });
    for (const el of controls) {
      const hit = hitArea(el);
      if (!hit || (hit.w >= arg.tapMin && hit.h >= arg.tapMin)) continue;
      const key = el.getAttribute("data-tap-equivalent");
      if (key) {
        const twin = controls.find((o) => o !== el && o.getAttribute("data-tap-key") === key && !o.hasAttribute("data-tap-equivalent"));
        const twinHit = twin ? hitArea(twin) : null;
        if (twinHit && twinHit.w >= arg.tapMin && twinHit.h >= arg.tapMin) continue;
        add(el, "tap", `${name(el)} ${snip(el.getAttribute("aria-label") || el.textContent || "")} opts out as equivalent to "${key}", but no full-size control says data-tap-key="${key}"`);
        continue;
      }
      add(el, "tap", `${name(el)} ${snip(el.getAttribute("aria-label") || el.textContent || "")} is ${Math.round(hit.r.width)}x${Math.round(hit.r.height)}, hit area ${hit.w}x${hit.h}, needs ${arg.tapMin + 1}`);
    }

    // contrast
    for (const { el, text, size } of jobs) {
      const cs = getComputedStyle(el);
      const fg = rgba(el instanceof SVGElement && cs.fill !== "none" ? cs.fill : cs.color);
      const alpha = fg[3] * opacityOf(el);
      if (alpha <= 0.01) continue;
      (el as HTMLElement | SVGElement).scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
      const range = document.createRange();
      range.selectNodeContents(el);
      const here = Array.from(range.getClientRects()).find((r) => r.width > 0.5 && r.height > 0.5) ?? null;
      const inView = here && here.top >= 0 && here.bottom <= innerHeight && here.left >= 0 && here.right <= innerWidth;
      const bg = backdrop(el, inView ? here : null);
      if (!bg) continue;
      const mixed = over(fg, alpha, bg);
      const [hi, lo] = [lum(mixed), lum(bg)].sort((a, b) => b - a);
      const ratio = (hi + 0.05) / (lo + 0.05);
      const weight = Number(cs.fontWeight) || 400;
      const large = size >= 24 || (size >= 18.66 && weight >= 700);
      const need = large ? 3 : 4.5;
      if (ratio < need - 0.005) add(el, "contrast", `${name(el)} ${snip(text)} is ${ratio.toFixed(2)}:1, needs ${need}:1`);
    }
  }

  for (const [id, els] of ids) if (els.length > 1) add(els[0], "ids", `id "${id}" is used ${els.length} times on the page`);
  return out;
}

const measure = (page: Page, width: number, reduced = false) =>
  page.evaluate(inPage, { width, reduced, tapMin: 44 - 1, minText: 13 });

/** Errors the page raises while it loads and runs. */
function watch(page: Page): string[] {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(`uncaught: ${e.message}`));
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(`console error: ${m.text()}`);
  });
  page.on("requestfailed", (r) => errors.push(`request failed: ${r.url()} (${r.failure()?.errorText})`));
  page.on("response", (r) => {
    if (r.status() >= 400) errors.push(`${r.status()} for ${r.url()}`);
  });
  return errors;
}

async function open(page: Page, query: string, width: number) {
  await page.setViewportSize({ width, height: width >= 1000 ? 900 : 800 });
  await page.goto(`/lab.html?${query}`);
  await page.waitForFunction(() => document.documentElement.dataset.labReady === "1");
}

/** Fonts in, and two frames painted, so a width change has been laid out. */
const settle = (page: Page) =>
  page.evaluate(() => document.fonts.ready.then(() => new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => done())))));

const lines = (found: Violation[]) =>
  [...new Set(found.map((v) => `${v.block} / ${v.example} / ${v.look} band ${v.band} / ${v.width}px / ${v.check}: ${v.detail}`))];

/** All the checks on one lab page: each width, then once more with reduced motion on. */
async function measureAt(page: Page, query: string, withReduced: boolean) {
  const found: Violation[] = [];
  const errors = watch(page);
  await open(page, query, WIDTHS[2]);
  for (const width of [...WIDTHS].reverse()) {
    await page.setViewportSize({ width, height: width >= 1000 ? 900 : 800 });
    await settle(page);
    found.push(...(await measure(page, width)));
  }
  if (withReduced) {
    await page.emulateMedia({ reducedMotion: "reduce" });
    await open(page, query, WIDTHS[0]);
    await settle(page);
    found.push(...(await measure(page, WIDTHS[0], true)));
  }
  return { found, errors };
}

// ---- the blocks ----------------------------------------------------------------------------------------------

const BLOCKS = blockNames();

test.describe("every block in the library", () => {
  test("there are blocks to check", () => {
    expect(BLOCKS.length, "no blocks/*.examples.ts or blocks/*.tsx found").toBeGreaterThan(0);
  });

  for (const block of BLOCKS) {
    test(`${block}: has examples, a component, and an example for each state`, async ({ page }) => {
      const errors = watch(page);
      await open(page, `block=${block}&look=track&band=hero`, 1280);
      const names = await page.$$eval("[data-lab-example]", (els) => els.map((e) => (e as HTMLElement).dataset.example ?? ""));
      const problems = await page.$$eval("[data-lab-error]", (els) => els.map((e) => e.textContent ?? ""));
      expect(problems, `${block}: the lab could not draw it`).toEqual([]);
      const missing = REQUIRED_STATES.filter((s) => !names.map((n) => n.toLowerCase()).includes(s));
      expect(missing, `${block}: no example named for these states (examples: ${names.join(", ")})`).toEqual([]);
      expect(errors).toEqual([]);
    });

    for (const look of LOOKS) {
      for (const band of BAND_GROUPS) {
        test(`${block} in ${look}, ${band} band: layout, tap targets, contrast, text size, motion`, async ({ page }) => {
          const { found, errors } = await measureAt(page, `block=${block}&look=${look}&band=${band}`, true);
          expect(lines(found), `${block} (${look}, ${band}): measured at ${WIDTHS.join(", ")} px and with reduced motion`).toEqual([]);
          expect(errors, `${block} (${look}, ${band}): errors while it loaded`).toEqual([]);
        });
      }
    }
  }
});

test.describe("random layouts", () => {
  for (let i = 0; i < LAYOUT_COUNT; i++) {
    test(`layout ${i} of seed ${LAYOUT_SEED}`, async ({ page }) => {
      const { found, errors } = await measureAt(page, `layout=${i}&seed=${LAYOUT_SEED}`, false);
      expect(lines(found), `layout ${i} (seed ${LAYOUT_SEED}, open /lab.html?layout=${i}&seed=${LAYOUT_SEED})`).toEqual([]);
      expect(errors, `layout ${i}: errors while it loaded`).toEqual([]);
    });
  }
});

// ---- each check can fail -------------------------------------------------------------------------------------
//
// A check that cannot fail proves nothing, so each one is run on a block that is broken on purpose. These blocks are
// only markup in this file: the test puts one into the lab's page in place of the real examples and measures it with
// the very same function. They are not in the library, and so not in the lab's build or the production one.

type Probe = { name: string; check: Check; html: string; css?: string; copies?: number; reduced?: boolean };

const CLEAN = `
  <div style="display:grid;gap:8px;font-family:var(--font-ui)">
    <p style="margin:0;font-size:16px;color:var(--look-ink);overflow-wrap:anywhere">A well-behaved block keeps its words inside its box and wraps a long unbroken word_like_this_one_that_has_no_break_at_all_in_it.</p>
    <button type="button" style="min-width:44px;min-height:44px;border:2px solid var(--look-ink);background:transparent;color:var(--look-ink);font:inherit">Press</button>
    <p class="ok-motion" style="margin:0;font-size:15px;color:var(--look-ink)">Moves only when allowed</p>
  </div>`;
const CLEAN_CSS = `
  @keyframes probe-slide { from { transform: translateX(0) } to { transform: translateX(6px) } }
  @media (prefers-reduced-motion: no-preference) { .ok-motion { animation: probe-slide 1s ease-in-out infinite alternate; } }`;

const PROBES: Probe[] = [
  {
    name: "a bar wider than the block",
    check: "sideways",
    html: `<div style="width:900px;height:12px;background:currentColor"></div>`,
  },
  {
    name: "a line of text that runs out of the block",
    check: "sideways",
    html: `<p style="margin:0;width:900px;white-space:nowrap;color:var(--look-ink);font-size:16px">This sentence is far too long to fit in a phone and does not wrap, so it runs off the side of the block.</p>`,
  },
  {
    name: "text cut off by a box that hides its overflow",
    check: "clipped",
    html: `<div style="width:90px;height:22px;overflow:hidden;color:var(--look-ink);font-size:16px">This long sentence is cut off by its box</div>`,
  },
  {
    name: "text cut to an ellipsis",
    check: "clipped",
    html: `<div style="width:90px;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;color:var(--look-ink);font-size:16px">A name much longer than its box</div>`,
  },
  {
    name: "two lines of text on top of each other",
    check: "overlap",
    html: `<div style="position:relative;height:44px;color:var(--look-ink);font-size:16px"><span style="position:absolute;left:0;top:0">First line of words</span><span style="position:absolute;left:12px;top:5px">Second line over it</span></div>`,
  },
  {
    name: "a 20 px button",
    check: "tap",
    html: `<button type="button" style="width:20px;height:20px;padding:0;color:var(--look-ink)">x</button>`,
  },
  {
    name: "an opt-out that names no full-size control",
    check: "tap",
    html: `<button type="button" data-tap-equivalent="row" style="width:20px;height:20px;padding:0;color:var(--look-ink)">x</button><button type="button" data-tap-key="other" style="min-width:44px;min-height:44px">Open</button>`,
  },
  {
    name: "an opt-out whose full-size control is also small",
    check: "tap",
    html: `<button type="button" data-tap-equivalent="row" style="width:20px;height:20px;padding:0">x</button><button type="button" data-tap-key="row" style="width:30px;height:30px;padding:0">o</button>`,
  },
  {
    name: "pale grey text on white",
    check: "contrast",
    html: `<p style="margin:0;font-size:16px;color:#bdbdbd;background:#ffffff">Pale grey on white</p>`,
  },
  {
    name: "text of 10 px",
    check: "small-text",
    html: `<p style="margin:0;font-size:10px;color:var(--look-ink)">Tiny text</p>`,
  },
  {
    name: "text of 8 px in an SVG scaled up to 12 px",
    check: "small-text",
    html: `<svg viewBox="0 0 100 20" width="150" height="30" style="display:block"><text x="0" y="14" font-size="8" fill="currentColor" style="color:var(--look-ink)">Eight units</text></svg>`,
  },
  {
    name: "a fixed element",
    check: "structure",
    html: `<div style="position:fixed;top:0;left:0;color:var(--look-ink)">Pinned</div>`,
  },
  {
    name: "a sticky element",
    check: "structure",
    html: `<div style="position:sticky;top:0;color:var(--look-ink)">Stuck</div>`,
  },
  {
    name: "a box that scrolls on its own",
    check: "structure",
    html: `<div style="height:40px;overflow:auto;color:var(--look-ink)"><div style="height:200px">tall</div></div>`,
  },
  {
    name: "a margin outside the block",
    check: "structure",
    html: `<div style="margin-top:24px;color:var(--look-ink)">Pushed down</div>`,
  },
  {
    name: "the same id in two blocks",
    check: "ids",
    html: `<span id="same-id" style="color:var(--look-ink)">one</span>`,
    copies: 2,
  },
  {
    name: "an animation that ignores reduced motion",
    check: "motion",
    html: `<p class="bad-motion" style="margin:0;color:var(--look-ink);font-size:16px">Always moving</p>`,
    css: `@keyframes probe-spin { from { transform: translateX(0) } to { transform: translateX(8px) } } .bad-motion { animation: probe-spin 1s linear infinite alternate; }`,
    reduced: true,
  },
];

const PROBE_PAGE = "block=list&example=one&look=track&band=hero";

/** Replace the lab's examples with a probe, as `copies` labelled blocks, ready to be measured. */
async function inject(page: Page, name: string, p: { html: string; css?: string; copies?: number }) {
  await page.evaluate(
    ({ name, html, css, copies }) => {
      for (const el of Array.from(document.querySelectorAll("[data-lab-example]"))) el.remove();
      if (css) {
        const style = document.createElement("style");
        style.textContent = css;
        document.head.append(style);
      }
      const host = document.querySelector(".space-block-body");
      if (!host) throw new Error("the lab page has no block body to put the probe in");
      for (let i = 0; i < copies; i++) {
        const ex = document.createElement("div");
        ex.setAttribute("data-lab-example", "");
        ex.dataset.block = `broken: ${name}`;
        ex.dataset.example = "probe";
        ex.dataset.look = "track";
        ex.dataset.band = "1";
        ex.innerHTML = html;
        host.append(ex);
      }
    },
    { name, html: p.html, css: p.css ?? "", copies: p.copies ?? 1 },
  );
}

test.describe("each check fails on a block that is broken on purpose", () => {
  test("a well-behaved block passes every check, at every width, with and without reduced motion", async ({ page }) => {
    for (const reduced of [false, true]) {
      await page.emulateMedia({ reducedMotion: reduced ? "reduce" : "no-preference" });
      await open(page, PROBE_PAGE, 1280);
      await inject(page, "clean", { html: CLEAN, css: CLEAN_CSS });
      for (const width of WIDTHS) {
        await page.setViewportSize({ width, height: 800 });
        await settle(page);
        expect(lines(await measure(page, width, reduced)), `clean probe at ${width}px, reduced motion ${reduced}`).toEqual([]);
      }
    }
  });

  test("an opt-out for a control with a full-size equivalent is allowed", async ({ page }) => {
    await open(page, PROBE_PAGE, 320);
    await inject(page, "equivalent", {
      html: `<div style="display:flex;gap:16px;align-items:center"><button type="button" data-tap-equivalent="row" aria-label="Open" style="width:20px;height:20px;padding:0;background:transparent;color:var(--look-ink)">x</button><button type="button" data-tap-key="row" style="min-width:44px;min-height:44px;background:transparent;color:var(--look-ink)">Open</button></div>`,
    });
    await settle(page);
    expect(lines(await measure(page, 320))).toEqual([]);
  });

  for (const probe of PROBES) {
    test(`${probe.check} fails on ${probe.name}`, async ({ page }) => {
      if (probe.reduced) await page.emulateMedia({ reducedMotion: "reduce" });
      await open(page, PROBE_PAGE, 320);
      await inject(page, probe.name, probe);
      await settle(page);
      const found = await measure(page, 320, probe.reduced ?? false);
      const mine = found.filter((v) => v.check === probe.check && v.block === `broken: ${probe.name}`);
      expect(mine.length, `no ${probe.check} failure named for the broken block; got: ${lines(found).join(" | ") || "nothing"}`).toBeGreaterThan(0);
      // the report names the block, the example, the look and the width
      expect(lines(mine)[0]).toMatch(new RegExp(`^broken: .+ / probe / track band 1 / 320px / ${probe.check}: `));
    });
  }

  test("sideways scroll of the whole page fails", async ({ page }) => {
    await open(page, PROBE_PAGE, 320);
    await inject(page, "page", { html: `<div style="width:900px;height:4px"></div>` });
    await page.evaluate(() => {
      document.querySelector(".lab-stage")?.setAttribute("style", "overflow-x:visible");
    });
    await settle(page);
    const found = await measure(page, 320);
    expect(found.some((v) => v.check === "sideways" && v.block === "(page)")).toBe(true);
  });

  test("a block the lab cannot draw fails by name", async ({ page }) => {
    await open(page, "block=nothing-here", 320);
    const found = await measure(page, 320);
    expect(found.some((v) => v.check === "error")).toBe(true);
  });

  test("an uncaught exception and a console error are caught", async ({ page }) => {
    const errors = watch(page);
    await open(page, PROBE_PAGE, 320);
    expect(errors).toEqual([]);
    await page.evaluate(() => {
      setTimeout(() => {
        throw new Error("a broken block threw");
      });
      console.error("a broken block logged an error");
    });
    await expect.poll(() => errors.length).toBeGreaterThanOrEqual(2);
    expect(errors.join("\n")).toContain("a broken block threw");
    expect(errors.join("\n")).toContain("a broken block logged an error");
  });
});
