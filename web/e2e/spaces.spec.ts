import { expect, test, type Page } from "@playwright/test";

import { fakeApi, openChat } from "./fake-api";

// The page for a space (ADR 0009, plan step 3.4): a training space and a dinner space, drawn from the server's
// blocks, changed by tap with Undo, on a phone and on a wide screen. The server is the stand-in in fake-spaces.ts.
// Set SHOT_DIR to also save pictures of both spaces and two forms to look at.

const SHOTS = process.env.SHOT_DIR;
const TRAIN = "/spaces/sp-train";
const DINNER = "/spaces/sp-dinner";

async function shot(page: Page, name: string) {
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: false });
}

const toast = (page: Page) => page.getByRole("status").filter({ hasText: /\S/ }).last();

/** No sideways scroll: neither the page nor its scrolling area is wider than the window. */
async function noSidewaysScroll(page: Page) {
  const wide = await page.evaluate(() => {
    const view = document.querySelector(".main-viewport");
    // The page's area clips what the bands' oversize backgrounds overshoot (overflow-x: hidden), so only an area that
    // can scroll sideways counts.
    const scrolls = view && !/hidden|clip/.test(getComputedStyle(view).overflowX);
    return { page: document.documentElement.scrollWidth - window.innerWidth, area: view && scrolls ? view.scrollWidth - view.clientWidth : 0 };
  });
  expect(wide.page).toBeLessThanOrEqual(0);
  expect(wide.area).toBeLessThanOrEqual(0);
}

/** The checks the repo's own specs stand for, on the page as it is: one h1, every control named, no id twice,
 * and a tap area of 44 px for each control inside the frame and in an open sheet. */
async function accessible(page: Page) {
  const found = await page.evaluate(() => {
    const problems: string[] = [];
    if (document.querySelectorAll("h1").length !== 1) problems.push(`h1 count ${document.querySelectorAll("h1").length}`);
    const named = (el: Element) =>
      (el.getAttribute("aria-label") || el.getAttribute("aria-labelledby") || el.textContent || (el as HTMLInputElement).placeholder || "").trim() !== "" ||
      Boolean((el as HTMLInputElement).labels?.length);
    for (const el of document.querySelectorAll("button, a[href], input, select, textarea")) {
      if ((el as HTMLElement).offsetParent === null && getComputedStyle(el).position !== "fixed") continue;
      if (!named(el)) problems.push(`unnamed ${el.tagName.toLowerCase()} ${el.className}`);
    }
    const ids = [...document.querySelectorAll("[id]")].map((e) => e.id);
    for (const id of new Set(ids.filter((v, i) => ids.indexOf(v) !== i))) problems.push(`duplicate id ${id}`);
    const roots = [...document.querySelectorAll(".space-frame, [role='dialog']")];
    for (const el of roots.flatMap((r) => [...r.querySelectorAll<HTMLElement>("button, a[href], input:not([type=checkbox]), select, textarea")])) {
      const r = el.getBoundingClientRect();
      if (r.width === 0 || r.height === 0) continue;
      if (r.height < 43 && !el.closest(".sheet-handle")) problems.push(`small ${el.tagName.toLowerCase()} "${(el.getAttribute("aria-label") || el.textContent || "").trim().slice(0, 30)}" ${Math.round(r.width)}x${Math.round(r.height)}`);
    }
    return problems;
  });
  expect(found).toEqual([]);
}

test.describe("a training space", () => {
  test("is drawn from its blocks, with its goal and countdown", async ({ page }) => {
    await fakeApi(page, { spaces: true });
    await page.goto(TRAIN);
    await expect(page.getByRole("heading", { level: 1, name: "Spring 10K" })).toBeVisible();
    await expect(page.getByText("14 March 2027")).toBeVisible();
    await expect(page.getByText(/75\s+days left/)).toBeVisible();
    for (const name of ["10 km", "Push-ups", "Sessions", "Everything"]) await expect(page.getByRole("region", { name })).toBeVisible();
    await expect(page.locator(".space-frame")).toHaveAttribute("data-look", "track");
    // A name the heading already says is not written twice ("10 km" over "10 km time", "Push-ups" over "Push-ups").
    for (const name of ["10 km", "Push-ups"]) await expect(page.getByRole("region", { name }).locator(".race-measure, .fill-measure")).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Log 10 km time" })).toBeVisible();
    await noSidewaysScroll(page);
    await accessible(page);
    await shot(page, `training-${page.viewportSize()?.width}`);
  });

  test("keeps the progress bar and its target when the count is a big one", async ({ page }) => {
    const state = await fakeApi(page, { spaces: true });
    const push = state.spaces.spaces.find((s) => s.id === "sp-train")!.items.find((i) => i.id === "m-push")!;
    (push.data as Record<string, unknown>).target = "75.0000";
    const swapped: string[] = [];
    page.on("console", (m) => m.text().includes("space block overflow") && swapped.push(m.text()));
    await page.goto(TRAIN);
    const block = page.getByRole("region", { name: "Push-ups" });
    await block.scrollIntoViewIfNeeded();
    await page.waitForTimeout(2500); // the page measures each block once its own movement has ended
    expect(swapped).toEqual([]);
    await expect(block).toContainText("22 of 75");
    await expect(block.locator(".fill-bar")).toBeVisible();
    await shot(page, `big-target-${page.viewportSize()?.width}`);
  });

  test("logs a result as mm:ss", async ({ page }) => {
    const state = await fakeApi(page, { spaces: true });
    await page.goto(TRAIN);
    await page.getByRole("button", { name: "Log 10 km time" }).click();
    const sheet = page.getByRole("dialog", { name: "Log a result" });
    await expect(sheet).toBeVisible();
    await expect(sheet.getByRole("textbox")).toHaveCount(1);
    await shot(page, `form-log-${page.viewportSize()?.width}`);
    // A time that is not mm:ss is refused in words, and nothing is sent.
    await sheet.getByRole("textbox").fill("52");
    await sheet.getByRole("button", { name: "Log result" }).click();
    await expect(sheet.getByRole("alert")).toContainText("like 24:10");
    expect(state.spaces.changes).toBe(0);
    await sheet.getByRole("textbox").fill("52:30");
    await sheet.getByRole("button", { name: "Log result" }).click();
    await expect(sheet).toBeHidden();
    await expect(toast(page)).toContainText("Logged 52:30.");
    await expect(page.getByRole("region", { name: "10 km" })).toContainText("52:30");
    expect(state.spaces.changes).toBe(1);
    // Opening the next form takes the toast away: it would cover the form's own field.
    await page.getByRole("button", { name: "Log Push-ups" }).click();
    await expect(page.getByRole("dialog", { name: "Log a result" })).toBeVisible();
    await expect(page.getByText("Logged 52:30.")).toHaveCount(0);
    await page.keyboard.press("Escape");
  });

  test("Undo takes a logged time back", async ({ page }) => {
    await fakeApi(page, { spaces: true });
    await page.goto(TRAIN);
    await page.getByRole("button", { name: "Log 10 km time" }).click();
    await page.getByRole("dialog", { name: "Log a result" }).getByRole("textbox").fill("52:30");
    await page.getByRole("dialog", { name: "Log a result" }).getByRole("button", { name: "Log result" }).click();
    await toast(page).getByRole("button", { name: "Undo" }).click();
    await expect(toast(page)).toContainText("Undone.");
    await expect(page.getByRole("region", { name: "10 km" })).not.toContainText("52:30");
    await accessible(page);
  });

  test("logs a count as a number", async ({ page }) => {
    await fakeApi(page, { spaces: true });
    await page.goto(TRAIN);
    await page.getByRole("button", { name: "Log Push-ups" }).click();
    const sheet = page.getByRole("dialog", { name: "Log a result" });
    await sheet.getByRole("textbox").fill("27");
    await sheet.getByRole("button", { name: "Log result" }).click();
    await expect(toast(page)).toContainText("Logged 27.");
    await expect(page.getByRole("region", { name: "Push-ups" })).toContainText("27");
  });

  test("shows the last and best result while logging, and the date is a one-tap choice", async ({ page }) => {
    const state = await fakeApi(page, { spaces: true });
    await page.goto(TRAIN);
    await page.getByRole("button", { name: "Log 10 km time" }).click();
    const sheet = page.getByRole("dialog", { name: "Log a result" });
    // Its two earlier results are 1:02:30 (1 Dec) and 59:40 (15 Dec, also its best so far).
    await expect(sheet.getByText("Last 59:40, Tue 15 Dec · Best 59:40")).toBeVisible();
    await expect(sheet.getByRole("radio", { name: "Today" })).toHaveAttribute("aria-checked", "true");
    await expect(sheet.locator('input[type="date"]')).toHaveCount(0);
    await sheet.getByRole("textbox").fill("52:30");
    await sheet.getByRole("radio", { name: "Yesterday" }).click();
    await sheet.getByRole("button", { name: "Log result" }).click();
    await expect(toast(page)).toContainText("Logged 52:30.");
    const added = state.spaces.spaces[0].items.find((i) => i.kind === "result" && i.data.value === "3150")!;
    expect(added.data.on).toBe("2026-12-28"); // the day before SPACES_TODAY
  });

  test("picks a date beyond today or yesterday", async ({ page }) => {
    const state = await fakeApi(page, { spaces: true });
    await page.goto(TRAIN);
    await page.getByRole("button", { name: "Log Push-ups" }).click();
    const sheet = page.getByRole("dialog", { name: "Log a result" });
    await sheet.getByRole("radio", { name: "A date" }).click();
    const date = sheet.getByRole("textbox", { name: "Date" });
    await expect(date).toBeVisible();
    await date.fill("2026-12-10");
    await sheet.getByRole("textbox", { name: /how many/ }).fill("20");
    await sheet.getByRole("button", { name: "Log result" }).click();
    await expect(toast(page)).toContainText("Logged 20.");
    const added = state.spaces.spaces[0].items.find((i) => i.kind === "result" && i.data.value === "20")!;
    expect(added.data.on).toBe("2026-12-10");
  });

  test("ticks a job at once, with Undo", async ({ page }) => {
    const state = await fakeApi(page, { spaces: true });
    await page.goto(TRAIN);
    const list = page.getByRole("region", { name: "Everything" });
    const box = list.getByRole("checkbox", { name: "Long run" });
    await expect(box).toHaveAttribute("aria-checked", "false");
    await box.click();
    await expect(toast(page)).toContainText("Long run done.");
    await expect(box).toHaveAttribute("aria-checked", "true");
    expect(state.spaces.changes).toBe(1);
    await toast(page).getByRole("button", { name: "Undo" }).click();
    await expect(box).toHaveAttribute("aria-checked", "false");
  });

  test("sends a change again with the same op_id when the answer was lost, and it is made once", async ({ page }) => {
    const state = await fakeApi(page, { spaces: true });
    await page.goto(TRAIN);
    state.spaces.dropNextAnswer = true;
    const box = page.getByRole("region", { name: "Everything" }).getByRole("checkbox", { name: "Long run" });
    await box.click();
    await expect(toast(page)).toContainText("Couldn't reach Nexus");
    await toast(page).getByRole("button", { name: "Try again" }).click();
    await expect(toast(page)).toContainText("Long run done.");
    expect(state.spaces.opIds).toHaveLength(2);
    expect(state.spaces.opIds[0]).toBe(state.spaces.opIds[1]);
    expect(state.spaces.changes).toBe(1);
  });

  test("changes a target from the measure's own form", async ({ page }) => {
    const state = await fakeApi(page, { spaces: true });
    await page.goto(TRAIN);
    await page.getByRole("region", { name: "Everything" }).getByRole("button", { name: /10 km time/ }).first().click();
    const sheet = page.getByRole("dialog", { name: "Change measure" });
    await sheet.getByLabel("Target time (optional)").fill("54:00");
    await sheet.getByRole("button", { name: "Save" }).click();
    await expect(toast(page)).toContainText("Saved 10 km time.");
    expect(state.spaces.spaces[0].items.find((i) => i.id === "m-run")!.data.target).toBe("3240");
    await expect(page.getByRole("region", { name: "10 km" })).toContainText("54:00");
  });

  test("adds a measure with a plain choice of how results count", async ({ page }) => {
    const state = await fakeApi(page, { spaces: true });
    await page.goto(TRAIN);
    await page.getByRole("button", { name: "Add", exact: true }).click();
    const sheet = page.getByRole("dialog", { name: "Add to this space" });
    // The kinds the space uses come first, then the rest.
    await expect(sheet.getByRole("button").filter({ hasText: /^A (result|task|measure)/ }).first()).toContainText("A result");
    await sheet.getByRole("button", { name: /A measure/ }).click();
    const form = page.getByRole("dialog", { name: "Add a measure" });
    await form.getByLabel("Name").fill("Pull-ups");
    await form.getByRole("radio", { name: "Count" }).click();
    await form.getByRole("radio", { name: "Best one counts" }).click();
    await form.getByLabel("Target (optional)").fill("12");
    await form.getByRole("button", { name: "Add", exact: true }).click();
    await expect(toast(page)).toContainText("Added Pull-ups.");
    const added = state.spaces.spaces[0].items.find((i) => i.data.label === "Pull-ups")!;
    expect(added.data).toMatchObject({ kind: "measure", unit: "count", adds_up: false, target: "12" });
  });
});

test.describe("a dinner space", () => {
  test("is drawn in its own look", async ({ page }) => {
    await fakeApi(page, { spaces: true });
    await page.goto(DINNER);
    await expect(page.getByRole("heading", { level: 1, name: "Dinner for eight" })).toBeVisible();
    await expect(page.locator(".space-frame")).toHaveAttribute("data-look", "party");
    for (const name of ["Who's coming?", "Where the money goes", "Jobs to do", "Notes"]) await expect(page.getByRole("region", { name })).toBeVisible();
    await noSidewaysScroll(page);
    await accessible(page);
    await shot(page, `dinner-${page.viewportSize()?.width}`);
  });

  test("sets a person's reply and note, and Undo restores them", async ({ page }) => {
    const state = await fakeApi(page, { spaces: true });
    await page.goto(DINNER);
    await page.getByRole("region", { name: "Who's coming?" }).getByRole("button", { name: /Priya/ }).first().click();
    const sheet = page.getByRole("dialog", { name: "Change person" });
    await shot(page, `form-person-${page.viewportSize()?.width}`);
    await sheet.getByRole("radio", { name: "In", exact: true }).click();
    await sheet.getByLabel("Note (optional)").fill("Brings dessert");
    await sheet.getByRole("button", { name: "Save" }).click();
    await expect(toast(page)).toContainText("Saved Priya.");
    expect(state.spaces.spaces[1].items.find((i) => i.id === "p-3")!.data).toMatchObject({ status: "in", note: "Brings dessert" });
    await expect(page.getByRole("region", { name: "Who's coming?" })).toContainText("Brings dessert");
    await toast(page).getByRole("button", { name: "Undo" }).click();
    await expect(page.getByRole("region", { name: "Who's coming?" })).not.toContainText("Brings dessert");
  });

  test("adds a cost, counted against the budget", async ({ page }) => {
    const state = await fakeApi(page, { spaces: true });
    await page.goto(DINNER);
    await page.getByRole("button", { name: "Add", exact: true }).click();
    await page.getByRole("dialog", { name: "Add to this space" }).getByRole("button", { name: /A cost/ }).click();
    const form = page.getByRole("dialog", { name: "Add a cost" });
    // The currency starts as the budget's own.
    await expect(form.getByLabel("Currency")).toHaveValue("SGD");
    await form.getByLabel("What it is for").fill("Cake");
    await form.getByLabel("Amount").fill("45");
    await form.getByRole("button", { name: "Add", exact: true }).click();
    await expect(toast(page)).toContainText("Added Cake.");
    expect(state.spaces.spaces[1].items.find((i) => i.data.label === "Cake")!.data).toMatchObject({ kind: "cost", amount: "45", currency: "SGD" });
    await expect(page.getByRole("region", { name: "Where the money goes" })).toContainText("Cake");
    await toast(page).getByRole("button", { name: "Undo" }).click();
    await expect(page.getByRole("region", { name: "Where the money goes" })).not.toContainText("Cake");
  });

  test("renames it, sets the goal date, and changes the look, each with Undo", async ({ page }) => {
    const state = await fakeApi(page, { spaces: true });
    await page.goto(DINNER);
    await page.getByRole("button", { name: "More" }).click();
    const menu = page.getByRole("dialog", { name: "This space" });
    await menu.getByRole("button", { name: /Rename/ }).click();
    await page.getByLabel("Title").fill("Dinner for ten");
    await page.getByRole("dialog", { name: "Rename" }).getByRole("button", { name: "Save" }).click();
    await expect(toast(page)).toContainText("Renamed to Dinner for ten.");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Dinner for ten");

    await page.getByRole("button", { name: "More" }).click();
    await page.getByRole("button", { name: /Change look/ }).click();
    await page.getByRole("radio", { name: /Track/ }).click();
    await expect(page.locator(".space-frame")).toHaveAttribute("data-look", "track");
    expect(state.spaces.spaces[1].look).toBe("track");

    await page.getByRole("button", { name: "More" }).click();
    await page.getByRole("button", { name: /Budget/ }).click();
    await page.getByLabel("Amount").fill("500");
    await page.getByRole("dialog", { name: "Budget" }).getByRole("button", { name: "Save" }).click();
    await expect(toast(page)).toContainText("Budget set to SGD 500.");
    expect(state.spaces.spaces[1].budget).toEqual({ amount: "500", currency: "SGD" });
  });

  test("archives, reads as read-only with Restore, and restores", async ({ page }) => {
    await fakeApi(page, { spaces: true });
    await page.goto(DINNER);
    await page.getByRole("button", { name: "More" }).click();
    await page.getByRole("dialog", { name: "This space" }).getByRole("button", { name: /Archive/ }).click();
    await expect(toast(page)).toContainText("Archived Dinner for eight.");
    await expect(page.getByText("Archived", { exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "Add", exact: true })).toHaveCount(0);
    // Read-only: the blocks are given no action, so nothing in them is a button.
    await expect(page.getByRole("region", { name: "Who's coming?" }).getByText("Priya").first()).toBeVisible();
    await expect(page.getByRole("region", { name: "Who's coming?" }).getByRole("button")).toHaveCount(0);
    await expect(page.getByRole("region", { name: "Jobs to do" }).getByRole("button")).toHaveCount(0);
    await shot(page, `archived-${page.viewportSize()?.width}`);
    await page.getByRole("button", { name: "Restore" }).click();
    await expect(toast(page)).toContainText("Restored Dinner for eight.");
    await expect(page.getByRole("button", { name: "Add", exact: true })).toBeVisible();
  });

  test("deletes after asking, and says linked spending stays in the ledger", async ({ page }) => {
    const state = await fakeApi(page, { spaces: true });
    await page.goto(DINNER);
    await page.getByRole("button", { name: "More" }).click();
    await page.getByRole("dialog", { name: "This space" }).getByRole("button", { name: /Delete/ }).click();
    const box = page.getByRole("group", { name: "Delete Dinner for eight" });
    await expect(box).toContainText("stays in the ledger");
    await box.getByRole("button", { name: "Keep" }).click();
    expect(state.spaces.spaces).toHaveLength(2);
    await page.getByRole("button", { name: /Delete/ }).click();
    await page.getByRole("button", { name: "Delete space" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Deleted Dinner for eight" })).toBeVisible();
    expect(state.spaces.spaces.map((s) => s.id)).toEqual(["sp-train"]);
  });
});

test.describe("the +1 on a Fill block", () => {
  test("adds a result of 1 for today, with no sheet, and Undo", async ({ page }) => {
    const state = await fakeApi(page, { spaces: true });
    await page.goto(DINNER);
    const block = page.getByRole("region", { name: "Chairs set up" });
    await expect(block).toContainText("3 of 8");
    await block.getByRole("button", { name: "Add 1 to Chairs set up" }).click();
    await expect(toast(page)).toContainText("Logged 1 for Chairs set up.");
    await expect(block).toContainText("4 of 8");
    expect(state.spaces.changes).toBe(1);
    await toast(page).getByRole("button", { name: "Undo" }).click();
    await expect(toast(page)).toContainText("Undone.");
    await expect(block).toContainText("3 of 8");
  });

  test("two fast taps make two results, not one", async ({ page }) => {
    const state = await fakeApi(page, { spaces: true });
    await page.goto(DINNER);
    const plusOne = page.getByRole("region", { name: "Chairs set up" }).getByRole("button", { name: "Add 1 to Chairs set up" });
    await Promise.all([plusOne.click(), plusOne.click()]);
    await expect(page.getByRole("region", { name: "Chairs set up" })).toContainText("5 of 8");
    expect(state.spaces.changes).toBe(2);
    expect(new Set(state.spaces.opIds)).toEqual(new Set(state.spaces.opIds)); // op_ids are tracked below
    expect(state.spaces.opIds.length).toBe(2);
    expect(new Set(state.spaces.opIds).size).toBe(2);
  });

  test("a dropped answer is retried with the same op_id, and made once", async ({ page }) => {
    const state = await fakeApi(page, { spaces: true });
    state.spaces.dropNextAnswer = true;
    await page.goto(DINNER);
    const plusOne = page.getByRole("region", { name: "Chairs set up" }).getByRole("button", { name: "Add 1 to Chairs set up" });
    await plusOne.click();
    await expect(toast(page)).toContainText("Couldn't reach Nexus");
    await toast(page).getByRole("button", { name: "Try again" }).click();
    await expect(toast(page)).toContainText("Logged 1 for Chairs set up.");
    expect(state.spaces.changes).toBe(1);
    expect(new Set(state.spaces.opIds).size).toBe(1);
  });

  test("a tap while offline says so", async ({ page, context }) => {
    const state = await fakeApi(page, { spaces: true });
    await page.goto(DINNER);
    const plusOne = page.getByRole("region", { name: "Chairs set up" }).getByRole("button", { name: "Add 1 to Chairs set up" });
    await expect(plusOne).toBeVisible();
    await context.setOffline(true);
    await plusOne.click();
    await expect(toast(page)).toContainText("offline");
    expect(state.spaces.changes).toBe(0);
    await context.setOffline(false);
  });

  test("is not offered in a read-only, archived space", async ({ page }) => {
    const state = await fakeApi(page, { spaces: true });
    state.spaces.spaces.find((s) => s.id === "sp-dinner")!.status = "archived";
    await page.goto(DINNER);
    await expect(page.getByRole("region", { name: "Chairs set up" }).getByRole("button", { name: "Add 1 to Chairs set up" })).toHaveCount(0);
  });
});

test.describe("Save and add another", () => {
  test("stays open, clears the form, and keeps the measure and date for another result", async ({ page }) => {
    const state = await fakeApi(page, { spaces: true });
    await page.goto(TRAIN);
    await page.getByRole("button", { name: "Log Push-ups" }).click();
    const sheet = page.getByRole("dialog", { name: "Log a result" });
    await sheet.getByRole("textbox").fill("10");
    await sheet.getByRole("button", { name: "Save and add another" }).click();
    await expect(sheet).toBeVisible();
    await expect(sheet.getByText("Saved 10.")).toBeVisible();
    await expect(sheet.getByRole("textbox")).toHaveValue("");
    await expect(sheet.getByRole("radio", { name: "Today" })).toHaveAttribute("aria-checked", "true");
    await expect(sheet.getByRole("textbox")).toBeFocused();
    // Nothing lies over the form while it is open: the toast waits for the sheet to close.
    await expect(page.getByRole("button", { name: "Undo" })).toHaveCount(0);
    // Typing the same value twice on purpose records two results.
    await sheet.getByRole("textbox").fill("10");
    await sheet.getByRole("button", { name: "Log result" }).click();
    await expect(sheet).toBeHidden();
    expect(state.spaces.spaces[0].items.filter((i) => i.kind === "result" && i.data.measure_id === "m-push" && i.data.value === "10")).toHaveLength(2);
    expect(state.spaces.changes).toBe(2);
  });

  test("the last one can still be undone once the sheet is closed", async ({ page }) => {
    const state = await fakeApi(page, { spaces: true });
    await page.goto(TRAIN);
    const results = () => state.spaces.spaces[0].items.filter((i) => i.kind === "result" && i.data.measure_id === "m-push").length;
    const before = results();
    await page.getByRole("button", { name: "Log Push-ups" }).click();
    const sheet = page.getByRole("dialog", { name: "Log a result" });
    await sheet.getByRole("textbox").fill("10");
    await sheet.getByRole("button", { name: "Save and add another" }).click();
    await expect(sheet.getByText("Saved 10.")).toBeVisible();
    expect(results()).toBe(before + 1);
    await page.keyboard.press("Escape");
    await expect(sheet).toBeHidden();
    await page.getByRole("button", { name: "Undo" }).click();
    await expect.poll(results).toBe(before);
  });

  test("is not offered on the measure's own form, or while editing", async ({ page }) => {
    await fakeApi(page, { spaces: true });
    await page.goto(TRAIN);
    // The measure's own settings form (changing its target, not logging a result).
    await page.getByRole("region", { name: "Everything" }).getByRole("button", { name: /10 km time/ }).first().click();
    await expect(page.getByRole("dialog", { name: "Change measure" }).getByRole("button", { name: "Save and add another" })).toHaveCount(0);
    await page.keyboard.press("Escape");
    // Editing an existing task: there is nothing sensible to add another of.
    await page.getByRole("region", { name: "Sessions" }).getByRole("button", { name: "Rest day" }).click();
    await expect(page.getByRole("dialog", { name: "Change task" }).getByRole("button", { name: "Save and add another" })).toHaveCount(0);
  });
});

test.describe("chat over a space", () => {
  test("scrolls to the block a chat reply changed", async ({ page }) => {
    const state = await fakeApi(page, { spaces: true });
    await page.goto(DINNER);
    const notes = page.getByRole("region", { name: "Notes" });
    await expect(notes).toBeAttached();
    await expect(notes).not.toBeInViewport();
    // The chat says the space may have changed, and a note has appeared on the server.
    await page.evaluate(() => window.dispatchEvent(new CustomEvent("nexus:space-changed", { detail: { spaceId: "sp-dinner" } })));
    state.spaces.spaces[1].items.push({ id: "n-chat", kind: "note", data: { kind: "note", text: "Prime wrote this one down." } });
    // The page then fetches the space again. A rename stands in for that refresh: it changes no block, and its answer
    // is the whole space, which now holds the new note.
    await page.getByRole("button", { name: "More" }).click();
    await page.getByRole("button", { name: /Rename/ }).click();
    await page.getByLabel("Title").fill("Dinner for nine");
    await page.getByRole("dialog", { name: "Rename" }).getByRole("button", { name: "Save" }).click();
    await expect(notes).toContainText("Prime wrote this one down.");
    await expect(notes).toBeInViewport();
    await expect(page.locator("[data-space-block]")).toHaveCount(5);
  });
});

test.describe("chat beside a space on a wide screen", () => {
  test.skip(({ isMobile }) => isMobile, "the phone's chat is a sheet over the page");

  /** The right edge of the space page's area (what the frame is drawn in) and of the chat's panel, if it is open. */
  const edges = (page: Page) =>
    page.evaluate(() => ({
      area: document.querySelector(".main-viewport")!.getBoundingClientRect().right,
      frame: document.querySelector(".space-frame")?.getBoundingClientRect().right ?? null,
      drawer: document.querySelector(".overlay-panel.drawer")?.getBoundingClientRect().left ?? null,
    }));

  test("from 1100px the page makes room, so all of it shows beside the chat, and it returns on close", async ({ page }) => {
    await fakeApi(page, { spaces: true });
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.goto(TRAIN);
    await expect(page.getByRole("heading", { level: 1, name: "Spring 10K" })).toBeVisible();
    const before = await edges(page);
    await openChat(page);
    const chat = page.getByRole("dialog", { name: "Prime" });
    await expect(chat).toBeVisible();
    const open = await edges(page);
    expect(open.drawer).toBeGreaterThan(800);
    expect(open.area).toBeLessThanOrEqual(open.drawer!);
    expect(open.frame!).toBeLessThanOrEqual(open.drawer!);
    for (const name of ["10 km", "Push-ups", "Sessions", "Everything"]) {
      const box = await page.getByRole("region", { name }).boundingBox();
      expect(box!.x + box!.width, name).toBeLessThanOrEqual(open.drawer! + 0.5);
    }
    await noSidewaysScroll(page);
    await shot(page, "chat-desktop");
    await page.keyboard.press("Escape");
    await expect(chat).toHaveCount(0);
    expect(await edges(page)).toEqual(before);
  });

  test("below 1100px the chat still covers the page, as before", async ({ page }) => {
    await fakeApi(page, { spaces: true });
    await page.setViewportSize({ width: 1000, height: 800 });
    await page.goto(TRAIN);
    await expect(page.getByRole("heading", { level: 1, name: "Spring 10K" })).toBeVisible();
    const before = await edges(page);
    await openChat(page);
    await expect(page.getByRole("dialog", { name: "Prime" })).toBeVisible();
    expect((await edges(page)).area).toBe(before.area);
  });

  test("on a page that is not a space the page keeps its width", async ({ page }) => {
    await fakeApi(page);
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.goto("/settings");
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    const before = await edges(page);
    await openChat(page);
    await expect(page.getByRole("dialog", { name: "Prime" })).toBeVisible();
    expect((await edges(page)).area).toBe(before.area);
  });
});

test.describe("states", () => {
  test("a space that is not there says so", async ({ page }) => {
    await fakeApi(page, { spaces: true });
    await page.goto("/spaces/nope");
    await expect(page.getByRole("heading", { level: 1, name: "This space isn't here" })).toBeVisible();
    await expect(page.getByRole("link", { name: "Back to Home" })).toBeVisible();
  });

  test("a body-tracking space without Health says so and points to Health", async ({ page }) => {
    await fakeApi(page, { spaces: true, spacesNeedHealth: true });
    await page.goto(TRAIN);
    await expect(page.getByRole("heading", { level: 1, name: "This space needs Health" })).toBeVisible();
    await expect(page.getByRole("link", { name: "Open Health" })).toHaveAttribute("href", "/health");
  });

  test("a failed load says so, with Retry", async ({ page }) => {
    await fakeApi(page, { spaces: true });
    await page.route("**/api/spaces/sp-train", (route) => route.abort("failed"), { times: 4 });
    await page.goto(TRAIN);
    await expect(page.getByRole("alert")).toContainText("Couldn't load this space.", { timeout: 20_000 });
    await page.getByRole("button", { name: "Retry" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Spring 10K" })).toBeVisible();
  });

  test("offline, changes wait and say so", async ({ page, context }) => {
    await fakeApi(page, { spaces: true });
    await page.goto(TRAIN);
    await expect(page.getByRole("heading", { level: 1, name: "Spring 10K" })).toBeVisible();
    await context.setOffline(true);
    await expect(page.getByText("You're offline. Changes wait until you're back.")).toBeVisible();
    await expect(page.getByRole("button", { name: "Add", exact: true })).toBeDisabled();
    await context.setOffline(false);
    await expect(page.getByRole("button", { name: "Add", exact: true })).toBeEnabled();
  });

  test("a block the app does not know shows one plain row, not a crash", async ({ page }) => {
    const state = await fakeApi(page, { spaces: true });
    state.spaces.tweak = (body) => {
      const blocks = body.blocks as Record<string, unknown>[];
      blocks.push({ block: "orbit", version: 1, heading: "Orbits", itemIds: [], fellBackFrom: null, data: {} });
      blocks[1].version = 9;
      return body;
    };
    await page.goto(TRAIN);
    await expect(page.getByText("Update the app to see this")).toHaveCount(2);
    await expect(page.getByRole("region", { name: "Orbits" })).toBeVisible();
    await expect(page.getByRole("region", { name: "10 km" })).toBeVisible();
  });

  test("a block that does not fit is swapped for a plain list, and says only its name and width", async ({ page }) => {
    await fakeApi(page, { spaces: true });
    const warnings: unknown[] = [];
    page.on("console", async (msg) => {
      if (msg.type() === "warning" && msg.text().startsWith("space block overflow")) warnings.push(await Promise.all(msg.args().map((a) => a.jsonValue())));
    });
    // Make the push-ups block too wide for its container, from the start: a page that has already measured its blocks
    // does not measure them again for a style alone.
    await page.addInitScript(() => {
      document.addEventListener("DOMContentLoaded", () => {
        const wide = document.createElement("style");
        wide.textContent = ".space-block-body .fill { min-width: 900px !important; }";
        document.head.append(wide);
      });
    });
    await page.goto(TRAIN);
    await expect(page.getByRole("region", { name: "Push-ups" })).toBeVisible();
    await expect(page.getByRole("region", { name: "Push-ups" }).locator(".blk-list")).toBeVisible({ timeout: 10_000 });
    await expect(page.getByRole("region", { name: "Push-ups" })).toContainText("Push-ups");
    await expect.poll(() => warnings.length).toBeGreaterThan(0); // its words are read from the browser a moment later
    expect(warnings).toHaveLength(1);
    expect(JSON.stringify(warnings)).toContain('"block":"fill"');
    expect(JSON.stringify(warnings)).not.toContain("Push-ups");
    await noSidewaysScroll(page);
  });
});

test.describe("Library", () => {
  async function openLibrary(page: Page) {
    await page.goto("/app");
    await page.getByRole("button", { name: "Library" }).filter({ visible: true }).first().click();
    return page.getByRole("dialog", { name: "Library" });
  }

  test("lists the spaces with a dot and the goal, and opens one", async ({ page }) => {
    await fakeApi(page, { spaces: true });
    const library = await openLibrary(page);
    const group = library.getByRole("navigation", { name: "Your spaces" });
    await expect(group.getByRole("link")).toHaveCount(2);
    await expect(group.getByRole("link", { name: /Spring 10K/ })).toContainText("in 75 days");
    await shot(page, `library-${page.viewportSize()?.width}`);
    await group.getByRole("link", { name: /Spring 10K/ }).click();
    await expect(page).toHaveURL(/\/spaces\/sp-train$/);
    await expect(page.getByRole("heading", { level: 1, name: "Spring 10K" })).toBeVisible();
  });

  test("without the switch there is nothing new and no request to /api/spaces", async ({ page }) => {
    const state = await fakeApi(page);
    const library = await openLibrary(page);
    await expect(library.getByRole("link", { name: "Settings and menu preferences" })).toBeVisible();
    await expect(library.getByText("Your spaces")).toHaveCount(0);
    await page.waitForTimeout(300);
    expect(state.spaces.requests).toEqual([]);
  });
});

test("at 320 px nothing scrolls sideways and a form works with the keyboard's room taken", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 420 });
  await fakeApi(page, { spaces: true });
  for (const path of [TRAIN, DINNER]) {
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await noSidewaysScroll(page);
  }
  // A short window stands in for the keyboard being up: the form's field and its button both stay reachable.
  await page.getByRole("button", { name: "Add", exact: true }).click();
  await page.getByRole("button", { name: /A cost/ }).click();
  const form = page.getByRole("dialog", { name: "Add a cost" });
  await form.getByLabel("What it is for").fill("Flowers");
  await form.getByLabel("Amount").fill("20");
  const save = form.getByRole("button", { name: "Add", exact: true });
  await save.scrollIntoViewIfNeeded();
  await expect(save).toBeInViewport();
  const box = await form.boundingBox();
  expect(box!.x).toBeGreaterThanOrEqual(0);
  expect(box!.x + box!.width).toBeLessThanOrEqual(320);
  await shot(page, "form-cost-320");
  await save.click();
  await expect(toast(page)).toContainText("Added Flowers.");
});

test("Escape closes a sheet and focus goes back to the button that opened it", async ({ page }) => {
  await fakeApi(page, { spaces: true });
  await page.goto(TRAIN);
  const add = page.getByRole("button", { name: "Add", exact: true });
  await add.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("dialog", { name: "Add to this space" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(add).toBeFocused();
});

// Pictures to look at: both spaces on a phone and a wide screen at double density, and two forms at 320 px.
test.describe("pictures", () => {
  test.skip(!SHOTS, "set SHOT_DIR to take them");
  for (const [name, width, height] of [["phone", 390, 844], ["wide", 1280, 800]] as const) {
    test(`both spaces, ${name}`, async ({ browser }) => {
      const context = await browser.newContext({ viewport: { width, height }, deviceScaleFactor: 2, isMobile: width < 600, hasTouch: width < 600 });
      const page = await context.newPage();
      await fakeApi(page, { spaces: true });
      for (const [label, path] of [["training", TRAIN], ["dinner", DINNER]] as const) {
        await page.goto(path);
        await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
        await page.waitForTimeout(700);
        await page.screenshot({ path: `${SHOTS}/${label}-${width}-top.png` });
        await page.screenshot({ path: `${SHOTS}/${label}-${width}-full.png`, fullPage: true });
        // The page area scrolls, not the window: scroll it to take the lower half too.
        await page.evaluate(() => document.querySelector(".main-viewport")?.scrollTo(0, 99999));
        await page.waitForTimeout(500);
        await page.screenshot({ path: `${SHOTS}/${label}-${width}-end.png` });
      }
      await context.close();
    });
  }

  test("two forms at 320 px", async ({ browser }) => {
    const context = await browser.newContext({ viewport: { width: 320, height: 520 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true });
    const page = await context.newPage();
    await fakeApi(page, { spaces: true });
    await page.goto(DINNER);
    await page.getByRole("region", { name: "Who's coming?" }).getByRole("button", { name: /Leo/ }).first().click();
    await expect(page.getByRole("dialog", { name: "Change person" })).toBeVisible();
    await page.waitForTimeout(500);
    await page.screenshot({ path: `${SHOTS}/form-person-320-2x.png` });
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: "Add", exact: true }).click();
    await page.getByRole("button", { name: /A cost/ }).click();
    await page.waitForTimeout(500);
    await page.screenshot({ path: `${SHOTS}/form-cost-320-2x.png` });
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: "Add", exact: true }).click();
    await page.getByRole("button", { name: /A measure/ }).click();
    await page.getByRole("radio", { name: "Count" }).click();
    await page.waitForTimeout(500);
    await page.screenshot({ path: `${SHOTS}/form-measure-320-2x.png` });
    await context.close();
  });

  test("logging a result: its sheet, the +1 on a block, and Save and add another", async ({ browser }) => {
    for (const [label, width, height] of [["320", 320, 760], ["phone", 390, 844], ["wide", 1280, 800]] as const) {
      const context = await browser.newContext({ viewport: { width, height }, deviceScaleFactor: 2, isMobile: width < 600, hasTouch: width < 600 });
      const page = await context.newPage();
      await fakeApi(page, { spaces: true });
      await page.goto(DINNER);
      const chairs = page.getByRole("region", { name: "Chairs set up" });
      await chairs.waitFor();
      await chairs.scrollIntoViewIfNeeded();
      await page.waitForTimeout(700);
      await page.screenshot({ path: `${SHOTS}/logging-plusone-${label}.png` });

      await page.goto(TRAIN);
      await page.getByRole("button", { name: "Log Push-ups" }).click();
      const sheet = page.getByRole("dialog", { name: "Log a result" });
      await expect(sheet).toBeVisible();
      await page.waitForTimeout(700);
      await page.screenshot({ path: `${SHOTS}/logging-sheet-${label}.png` });

      await sheet.getByRole("textbox").fill("10");
      await sheet.getByRole("button", { name: "Save and add another" }).click();
      await expect(sheet.getByText("Saved 10.")).toBeVisible();
      await page.waitForTimeout(700);
      await page.screenshot({ path: `${SHOTS}/logging-addanother-${label}.png` });
      await context.close();
    }
  });
});
