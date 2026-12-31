import { expect, test } from "@playwright/test";

import { fakeApi } from "./fake-api";

// Numbers-free mode on a space that tracks the body (ADR 0009, decision 7): the page the server sends has no figure of
// the body, and what it shows in their place is words and shapes that fit a phone and a wide screen alike. The blocks
// below are what the server sends then (invented data). Set SHOT_DIR to also save a picture of each width.

const SHOTS = process.env.SHOT_DIR;
const none = { text: "", value: 0 };
const base = { version: 1, fellBackFrom: null };

function hiddenPage(detail: Record<string, unknown>) {
  const items = [
    { id: "m-w", kind: "measure", data: { kind: "measure", label: "Morning weight", unit: "number", better: "lower", target: null, distance_m: null, currency: null, adds_up: null, unit_label: "kg", hidden: true } },
    { id: "r-1", kind: "result", data: { kind: "result", measure_id: "m-w", value: null, on: "2026-12-20", hidden: true } },
    { id: "r-2", kind: "result", data: { kind: "result", measure_id: "m-w", value: null, on: "2026-12-27", hidden: true } },
    { id: "m-c", kind: "measure", data: { kind: "measure", label: "Calories today", unit: "count", better: null, target: null, distance_m: null, currency: null, adds_up: true, unit_label: null, hidden: true } },
    { id: "n-1", kind: "note", data: { kind: "note", text: "Eat a proper breakfast (figure hidden)" } },
  ];
  return {
    ...detail,
    title: "Eating well",
    tracks_body: true,
    numbers_hidden: true,
    pace: null,
    finish: null,
    items,
    blocks: [
      {
        ...base,
        block: "trend",
        heading: "Weight",
        itemIds: ["m-w"],
        data: { itemId: "m-w", measure: "Morning weight", unit: "", points: [], target: null, direction: "down", change: "down", lowerIsBetter: true, hidden: true, checkIns: 2, targetSet: true },
      },
      {
        ...base,
        block: "fill",
        heading: "Calories today",
        itemIds: ["m-c"],
        data: { itemId: "m-c", measure: "Calories today", done: none, total: none, remaining: none, shape: "bar", fraction: 0.62, addsUp: true, hidden: true },
      },
      {
        ...base,
        block: "list",
        heading: "Check-ins",
        itemIds: ["r-1", "r-2"],
        data: {
          visible: 8,
          rows: [
            { itemId: "r-2", kind: "result", title: "Check-in", detail: "27 Dec", figure: null, done: null },
            { itemId: "r-1", kind: "result", title: "Check-in", detail: "20 Dec", figure: null, done: null },
          ],
        },
      },
      { ...base, block: "notes", heading: "Notes", itemIds: ["n-1"], data: { notes: [{ itemId: "n-1", text: "Eat a proper breakfast (figure hidden)", dateText: null }], visible: 3 } },
    ],
  };
}

for (const [name, width, height] of [["320", 320, 1500], ["390", 390, 1500], ["1280", 1280, 1100]] as const) {
  test(`a body space in numbers-free mode shows words and shapes and fits ${name}px`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await page.emulateMedia({ reducedMotion: "reduce" });
    const state = await fakeApi(page, { spaces: true });
    state.spaces.tweak = hiddenPage;
    await page.goto("/spaces/sp-train");
    await expect(page.getByRole("heading", { level: 1, name: "Eating well" })).toBeVisible();
    await expect(page.getByText("Heading down")).toBeVisible();
    await expect(page.getByText("2 check-ins")).toBeVisible();
    await expect(page.getByText("More than halfway")).toBeVisible();
    const text = (await page.locator("main").innerText()) ?? "";
    expect(text).not.toMatch(/\b\d+(\.\d+)?\s?(kg|kcal|lb|cm)\b/i);
    const wide = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(wide).toBeLessThanOrEqual(0);
    if (SHOTS) await page.screenshot({ path: `${SHOTS}/numbers-free-${name}.png`, fullPage: true });
  });
}
