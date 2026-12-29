import { expect, test, type Page } from "@playwright/test";

import { fakeApi, openChat } from "./fake-api";

// The chat knows which page is open (plan step 0.4) and, over a space on a phone, takes 60% of the screen so
// the page shows behind it (step 3.5). Made-up data only. CHAT_SHOTS=<dir> also writes screenshots there.

const shots = process.env.CHAT_SHOTS;
async function shoot(page: Page, name: string) {
  if (shots) await page.screenshot({ path: `${shots}/${name}.png` });
}

const noOverflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

async function say(page: Page, text: string) {
  const chat = page.getByRole("dialog", { name: "Prime" });
  await chat.getByLabel("Message").fill(text);
  await chat.getByRole("button", { name: "Send" }).click();
}

test("the chat says what page it is looking at and sends it; turned off, it sends nothing", async ({ page }) => {
  const state = await fakeApi(page);
  await page.goto("/accounting/budgets");
  await openChat(page);
  const chat = page.getByRole("dialog", { name: "Prime" });
  const chip = chat.getByRole("group", { name: "The page Prime can see" });
  await expect(chip).toContainText("Budget");
  await shoot(page, `chip-${page.viewportSize()!.width}`);

  await say(page, "how am I doing here?");
  await expect(chat.getByText(/Delete 2026-09-27/)).toBeVisible();
  expect(state.chatContexts).toEqual([{ kind: "budget" }]);

  await chip.getByRole("button", { name: "Stop sharing this page with Prime" }).click();
  await expect(chip).toContainText("Page not shared");
  await say(page, "and now?");
  await expect(chat.locator(".msg-bot")).toHaveCount(2);
  expect(state.chatContexts).toEqual([{ kind: "budget" }, null]);
  await shoot(page, `chip-off-${page.viewportSize()!.width}`);

  await chip.getByRole("button", { name: "Share this page with Prime" }).click();
  await expect(chip).toContainText("Budget");
  expect(await noOverflow(page)).toBeLessThanOrEqual(0);
});

test("a page with no kind has no chip and sends no context", async ({ page }) => {
  const state = await fakeApi(page);
  await page.goto("/settings");
  await openChat(page);
  const chat = page.getByRole("dialog", { name: "Prime" });
  await expect(chat.getByRole("group", { name: "The page Prime can see" })).toHaveCount(0);
  await say(page, "hello");
  await expect(chat.locator(".msg-bot").first()).toBeVisible();
  expect(state.chatContexts).toEqual([null]);
});

test("an older server, which refuses fields it doesn't know, still gets every message", async ({ page }) => {
  const state = await fakeApi(page, { pageContext: false });
  await page.goto("/accounting/budgets");
  await openChat(page);
  const chat = page.getByRole("dialog", { name: "Prime" });
  await expect(chat.getByRole("group", { name: "The page Prime can see" })).toHaveCount(0);
  await say(page, "hello");
  await expect(chat.getByText(/Delete 2026-09-27/)).toBeVisible();
  expect(state.chatContexts).toEqual([null]);
});

test.describe("on a phone", () => {
  test.beforeEach(({}, info) => {
    test.skip(info.project.name !== "mobile", "a phone's sheet");
  });

  for (const width of [390, 320]) {
    test(`over a space the sheet is about 60% tall and the page shows behind it (${width}px)`, async ({ page }) => {
      await page.setViewportSize({ width, height: 800 });
      const state = await fakeApi(page, { spaces: true });
      await page.goto("/spaces/sp-train");
      await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible();
      await openChat(page);
      const chat = page.getByRole("dialog", { name: "Prime" });
      await expect(chat).toHaveClass(/drawer-over-page/);
      await page.waitForTimeout(600); // slid up
      const box = (await chat.boundingBox())!;
      expect(box.height).toBeGreaterThan(800 * 0.55);
      expect(box.height).toBeLessThan(800 * 0.65);
      expect(box.y + box.height).toBeGreaterThanOrEqual(799);
      // The page's own heading is above the sheet, not under it.
      const heading = (await page.getByRole("heading", { level: 1 }).first().boundingBox())!;
      expect(heading.y + heading.height).toBeLessThan(box.y);
      // The chip is there, in generic words, and the box is not crowded: chip, field and button all inside the sheet.
      const chip = chat.getByRole("group", { name: "The page Prime can see" });
      await expect(chip).toContainText("Spring 10K"); // the title the page already loaded; "This space" if it hadn't
      // Starters that suit any space; no empty-chat logo taking the room.
      await expect(chat.getByRole("group", { name: "Suggestions" }).getByRole("button")).toHaveText(["Log a result", "What's next?", "Change this page"]);
      await expect(chat.locator(".chat-hush")).toHaveCount(0);
      for (const part of [chip, chat.getByLabel("Message"), chat.locator("form button").last()]) {
        const b = (await part.boundingBox())!;
        expect(b.x).toBeGreaterThanOrEqual(box.x);
        expect(b.x + b.width).toBeLessThanOrEqual(box.x + box.width + 0.5);
        expect(b.y + b.height).toBeLessThanOrEqual(box.y + box.height + 0.5);
      }
      expect((await chip.boundingBox())!.height).toBeLessThanOrEqual(32);
      expect(await noOverflow(page)).toBeLessThanOrEqual(0);
      await shoot(page, `space-sheet-${width}`);
      // Without the keyboard (the field let go) it is the same 60%.
      await chat.getByLabel("Message").blur();
      await expect(page.locator("html.keyboard")).toHaveCount(0);
      const settled = (await chat.boundingBox())!;
      expect(settled.height).toBeGreaterThan(800 * 0.55);
      expect(settled.height).toBeLessThan(800 * 0.65);
      await chat.getByLabel("Message").focus();

      // It still works: the focus is in the box and stays in the sheet, a message goes with the space, and it closes.
      await expect(chat.getByLabel("Message")).toBeFocused();
      for (let i = 0; i < 8; i++) {
        await page.keyboard.press("Tab");
        expect(await page.evaluate(() => !!document.activeElement?.closest("[role=dialog]"))).toBe(true);
      }
      await chat.getByRole("button", { name: "Log a result" }).click();
      await expect(chat.getByLabel("Message")).toHaveValue("Log a result: ");
      expect(state.chatContexts).toEqual([]);
      await chat.getByLabel("Message").fill("");
      await say(page, "add a task");
      await expect(chat.getByText(/Delete 2026-09-27/)).toBeVisible();
      expect(state.chatContexts).toEqual([{ kind: "space", id: "sp-train" }]);
      await chat.getByRole("button", { name: "Close chat" }).click();
      await expect(chat).toHaveCount(0);
    });
  }

  for (const width of [390, 320]) {
    test(`the chip stays one short line and the box is not crowded (${width}px)`, async ({ page }) => {
      await page.setViewportSize({ width, height: 800 });
      await fakeApi(page);
      await page.goto("/accounting/budgets");
      await openChat(page);
      const chat = page.getByRole("dialog", { name: "Prime" });
      const chip = chat.getByRole("group", { name: "The page Prime can see" });
      await expect(chip).toContainText("Budget");
      await page.waitForTimeout(600);
      const field = (await chat.getByLabel("Message").boundingBox())!;
      const row = (await chip.boundingBox())!;
      expect(row.height).toBeLessThanOrEqual(32);
      expect(row.y + row.height).toBeLessThanOrEqual(field.y); // above the box, not over it
      expect(field.y - (row.y + row.height)).toBeLessThanOrEqual(16);
      const off = (await chip.getByRole("button").boundingBox())!;
      expect(off.width).toBeGreaterThanOrEqual(44);
      expect(off.height).toBeGreaterThanOrEqual(44);
      expect(off.x + off.width).toBeLessThanOrEqual(width);
      expect(await noOverflow(page)).toBeLessThanOrEqual(0);
      await shoot(page, `chip-phone-${width}`);
      await chip.getByRole("button").click();
      await expect(chip).toContainText("Page not shared");
      expect((await chip.boundingBox())!.height).toBeLessThanOrEqual(32);
      await shoot(page, `chip-off-phone-${width}`);
    });
  }

  test("everywhere else the sheet is the tall one it was", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 800 });
    await fakeApi(page);
    await page.goto("/accounting/budgets");
    await openChat(page);
    const chat = page.getByRole("dialog", { name: "Prime" });
    await expect(chat).not.toHaveClass(/drawer-over-page/);
    await page.waitForTimeout(600);
    const box = (await chat.boundingBox())!;
    expect(box.y).toBeLessThan(40);
    expect(box.height).toBeGreaterThan(800 * 0.9);
    await shoot(page, "budget-sheet-390");
  });

  test("a swipe down on the grab bar still closes the sheet over a space", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 800 });
    await fakeApi(page, { spaces: true });
    await page.goto("/spaces/sp-train");
    await openChat(page);
    const chat = page.getByRole("dialog", { name: "Prime" });
    await page.waitForTimeout(600);
    const box = (await chat.boundingBox())!;
    const cdp = await page.context().newCDPSession(page);
    const send = (type: "touchStart" | "touchMove" | "touchEnd", y?: number) =>
      cdp.send("Input.dispatchTouchEvent", { type, touchPoints: y === undefined ? [] : [{ x: 195, y }] });
    await send("touchStart", box.y + 14);
    for (let i = 1; i <= 20; i++) await send("touchMove", box.y + 14 + 20 * i);
    await send("touchEnd");
    await expect(chat).toHaveCount(0);
  });
});
