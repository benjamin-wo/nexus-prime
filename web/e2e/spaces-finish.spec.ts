import { expect, test, type Page } from "@playwright/test";

import { fakeApi } from "./fake-api";

// The pace line and the finish of a space (ADR 0009): a sentence near the title, "Target reached" in the hero when every target is
// reached, and a plain closing note with "How did it go?" once the date has passed. The server's rules are tested
// in its own tests; here the stand-in server is told what to say and the page is driven. Set SHOT_DIR to also save
// pictures of each state in both looks, on a phone and on a wide screen, named finish-*.png.

const SHOTS = process.env.SHOT_DIR;
const TRAIN = "/spaces/sp-train";
const DINNER = "/spaces/sp-dinner";

const PACE = "At this pace you reach 30 around 12 Feb, 30 days before your date.";
const REACHED = { state: "reached", title: "Target reached, 5 days early", recap: null, ask: false, measure_id: "m-push" } as const;
const PASSED = { state: "passed", title: "The date has passed", recap: "Best 22 of 30; 1 of 3 tasks done.", ask: true, measure_id: null } as const;

type State = Awaited<ReturnType<typeof fakeApi>>;

/** The training space has met its targets: a result at the target for each of its two measures. */
function reach(state: State) {
  const space = state.spaces.spaces.find((s) => s.id === "sp-train")!;
  space.items.push(
    { id: "r-9", kind: "result", data: { kind: "result", measure_id: "m-run", value: "3290.0000", on: "2026-12-28" } },
    { id: "r-10", kind: "result", data: { kind: "result", measure_id: "m-push", value: "30.0000", on: "2026-12-28" } },
  );
  space.finish = { ...REACHED };
  return space;
}

async function noSidewaysScroll(page: Page) {
  const wide = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(wide).toBeLessThanOrEqual(0);
}

test.describe("the pace", () => {
  test("is said in the hero, beside the goal and the countdown", async ({ page }) => {
    const state = await fakeApi(page, { spaces: true });
    state.spaces.spaces[0].pace = PACE;
    await page.goto(TRAIN);
    const pace = page.getByText(PACE);
    await expect(pace).toBeVisible();
    await expect(page.locator(".space-hero").getByRole("heading", { level: 1 })).toBeVisible();
    await expect(page.getByText(/75\s+days left/)).toBeVisible();
    await noSidewaysScroll(page);
  });
});

test.describe("a space that is done", () => {
  test("says the target is reached beside the countdown, offers a new target and archives only when asked", async ({ page }) => {
    const state = await fakeApi(page, { spaces: true });
    reach(state);
    await page.goto(TRAIN);
    const finish = page.getByRole("region", { name: "Target reached, 5 days early" });
    await expect(finish).toBeVisible();
    await expect(page.getByText(/days left/)).toBeVisible();
    await expect(finish.locator("svg[data-art='chequer']")).toBeVisible();
    await noSidewaysScroll(page);

    await finish.getByRole("button", { name: "Set a new target" }).click();
    const sheet = page.getByRole("dialog", { name: "Change measure" });
    await expect(sheet).toBeVisible();
    await expect(sheet.getByLabel(/Target/)).toHaveValue("30");
    await page.keyboard.press("Escape");

    expect(state.spaces.changes).toBe(0); // nothing is archived by itself
    await finish.getByRole("button", { name: "Archive" }).click();
    const toast = page.getByRole("status").filter({ hasText: /\S/ }).last();
    await expect(toast).toContainText("Archived Spring 10K.");
    await expect(page.getByRole("region", { name: "Target reached, 5 days early" })).toHaveCount(0);
    await expect(page.getByText("Archived", { exact: true })).toBeVisible();
    await toast.getByRole("button", { name: "Undo" }).click();
    await expect(page.getByRole("region", { name: "Target reached, 5 days early" })).toBeVisible();
  });

  test("has no motion under reduced motion", async ({ page }) => {
    const state = await fakeApi(page, { spaces: true });
    reach(state);
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.goto(TRAIN);
    const title = page.locator(".space-finish-title");
    await expect(title).toBeVisible();
    expect(await title.evaluate((el) => getComputedStyle(el).animationName)).toBe("none");
    expect(await page.locator(".space-finish-art").evaluate((el) => getComputedStyle(el).animationName)).toBe("none");
  });

  test("moves its title in once when motion is allowed", async ({ page }) => {
    const state = await fakeApi(page, { spaces: true });
    reach(state);
    await page.emulateMedia({ reducedMotion: "no-preference" });
    await page.goto(TRAIN);
    const title = page.locator(".space-finish-title");
    expect(await title.evaluate((el) => getComputedStyle(el).animationName)).toBe("space-finish-settle");
    expect(await title.evaluate((el) => getComputedStyle(el).animationIterationCount)).toBe("1");
  });
});

test.describe("a space whose date passed", () => {
  test("says so plainly, asks how it went and offers Archive", async ({ page }) => {
    const state = await fakeApi(page, { spaces: true });
    const space = state.spaces.spaces.find((s) => s.id === "sp-dinner")!;
    space.goal_date = "2026-12-20";
    space.goal_text = "9 days ago";
    space.finish = { ...PASSED, recap: "1 of 2 jobs done." };
    await page.goto(DINNER);
    const finish = page.getByRole("region", { name: "The date has passed" });
    await expect(finish).toBeVisible();
    await expect(finish.getByText("1 of 2 jobs done.")).toBeVisible();
    await expect(finish.locator("svg")).toHaveCount(0);
    await expect(page.getByText(/Passed/)).toBeVisible();
    await finish.getByRole("button", { name: "How did it go?" }).click();
    const sheet = page.getByRole("dialog", { name: "Add a note" });
    await expect(sheet).toBeVisible();
    await expect(sheet.getByLabel("Note")).toBeVisible();
    await noSidewaysScroll(page);
  });

  test("an archived space asks nothing", async ({ page }) => {
    const state = await fakeApi(page, { spaces: true });
    const space = state.spaces.spaces.find((s) => s.id === "sp-dinner")!;
    space.finish = { ...PASSED };
    space.status = "archived";
    await page.goto(DINNER);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expect(page.getByRole("button", { name: "How did it go?" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Archive" })).toHaveCount(0);
  });
});

// Pictures of every state, in both looks, on a phone and on a wide screen.
if (SHOTS) {
  const sizes = [
    { width: 390, height: 900 },
    { width: 1280, height: 900 },
  ];
  const states: { name: string; id: string; set: (state: State) => void }[] = [
    { name: "pace-track", id: "sp-train", set: (s) => void (s.spaces.spaces.find((x) => x.id === "sp-train")!.pace = PACE) },
    {
      name: "pace-party",
      id: "sp-dinner",
      set: (s) => void (s.spaces.spaces.find((x) => x.id === "sp-dinner")!.pace = "At this pace you'd be at about 26 of 30 by 16 Jan."),
    },
    { name: "reached-track", id: "sp-train", set: (s) => void reach(s) },
    {
      name: "reached-party",
      id: "sp-dinner",
      set: (s) => void (s.spaces.spaces.find((x) => x.id === "sp-dinner")!.finish = { state: "reached", title: "Target reached on Tue 5 Jan", recap: null, ask: false, measure_id: "m-x" }),
    },
    {
      name: "passed-track",
      id: "sp-train",
      set: (s) => {
        const space = s.spaces.spaces.find((x) => x.id === "sp-train")!;
        space.goal_date = "2026-12-20";
        space.goal_text = "9 days ago";
        space.finish = { ...PASSED };
      },
    },
    {
      name: "passed-party",
      id: "sp-dinner",
      set: (s) => {
        const space = s.spaces.spaces.find((x) => x.id === "sp-dinner")!;
        space.goal_date = "2026-12-20";
        space.goal_text = "9 days ago";
        space.finish = { ...PASSED, recap: "8 of 9 tasks done; 240.00 of 400.00 SGD spent." };
      },
    },
  ];
  test.describe("pictures", () => {
    for (const size of sizes)
      for (const shot of states)
        test(`${shot.name} at ${size.width}`, async ({ browser }, info) => {
          test.skip(info.project.name !== "desktop", "the pictures set their own window size");
          const context = await browser.newContext({ viewport: size, deviceScaleFactor: 2, isMobile: size.width < 600, hasTouch: size.width < 600 });
          const page = await context.newPage();
          const state = await fakeApi(page, { spaces: true });
          shot.set(state);
          await page.emulateMedia({ reducedMotion: "reduce" });
          await page.goto(`/spaces/${shot.id}`);
          await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
          await page.waitForTimeout(600);
          await page.screenshot({ path: `${SHOTS}/finish-${shot.name}-${size.width}.png` });
          await context.close();
        });
  });
}
