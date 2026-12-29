import { expect, test } from "@playwright/test";

import { fakeApi } from "./fake-api";
import { openFilters } from "./ledger-filters";

// Names, navigation and Settings: where pages live, how the bottom bar reads, the Ledger's menu.

const OLD_ADDRESSES: [string, RegExp, string][] = [
  ["/accounting/plan", /\/accounting\/budgets$/, "Budgets"],
  ["/plan", /\/accounting\/budgets$/, "Budgets"],
  ["/budgets", /\/accounting\/budgets$/, "Budgets"],
  ["/accounting/email", /\/settings\/email$/, "Receipts by email"],
  ["/email", /\/settings\/email$/, "Receipts by email"],
  ["/accounting/import", /\/settings\/import$/, "Import a statement"],
  ["/import", /\/settings\/import$/, "Import a statement"],
];

for (const [old, now, heading] of OLD_ADDRESSES) {
  test(`the old address ${old} lands on ${heading}`, async ({ page }) => {
    await fakeApi(page, { emailConnected: true });
    await page.goto(old);
    await expect(page).toHaveURL(now);
    await expect(page.getByRole("heading", { name: heading, level: 1 })).toBeVisible();
  });
}

test("Money has four tabs, and Investment's plans are Trade plans", async ({ page }) => {
  await fakeApi(page);
  await page.goto("/accounting");
  await expect(page.getByRole("navigation", { name: "Money pages" }).getByRole("link")).toHaveText([
    "Overview",
    "Ledger",
    "Budgets",
    "Cash flow",
  ]);
  await page.goto("/investment");
  await expect(page.getByRole("navigation", { name: "Investment pages" }).getByRole("link")).toHaveText([
    "Portfolio",
    "Watchlist",
    "Trade plans",
  ]);
  await page.getByRole("navigation", { name: "Investment pages" }).getByRole("link", { name: "Trade plans" }).click();
  await expect(page).toHaveURL(/\/investment\/plans$/);
  await expect(page.getByRole("heading", { name: "Trade plans", level: 1 })).toBeVisible();
});

test("Settings leads to Receipts by email and back, with Settings still marked", async ({ page, isMobile }) => {
  await fakeApi(page, { emailConnected: true });
  await page.goto("/settings");
  await expect(page.locator("h2.section-title")).toHaveText(["Preferences", "Notifications", "Connections", "Your data", "Account"]);
  await page.getByRole("link", { name: /^Receipts by email/ }).click();
  await expect(page).toHaveURL(/\/settings\/email$/);
  await expect(page.getByRole("region", { name: "Checked emails" })).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Money pages" })).toHaveCount(0);
  if (!isMobile) {
    const rail = page.getByRole("navigation", { name: "Main", exact: true });
    await expect(rail.getByRole("link", { name: "Settings" })).toHaveAttribute("aria-current", "page");
  }
  await page.getByRole("link", { name: "Back to Settings" }).click();
  await expect(page).toHaveURL(/\/settings$/);

  await page.getByRole("link", { name: /^Import a statement/ }).click();
  await expect(page).toHaveURL(/\/settings\/import$/);
  await expect(page.getByLabel("Choose a CSV or PDF")).toBeVisible();
  await page.getByRole("link", { name: "Back to Settings" }).click();
  await expect(page).toHaveURL(/\/settings$/);
});

test.describe("Notifications", () => {
  // Times are in the user's timezone; the made-up messages are around this moment.
  test.use({ locale: "en-US", timezoneId: "Asia/Singapore" });

  test("opens from the bell on Home, shows the days, goes back to Settings and shows up in Settings", async ({ page, isMobile }) => {
    await fakeApi(page);
    await page.clock.setFixedTime(new Date("2026-10-22T04:00:00Z"));
    await page.goto("/");
    const head = page.getByRole("region", { name: "Daily brief", exact: true });
    const bell = head.getByRole("link", { name: "Notifications" });
    await expect(bell).toBeVisible();
    // Log, Settings and the bell sit on the date's line, inside the page, apart from each other and 44px high.
    const buttons = await head.locator(".home-label-actions > *").evaluateAll((els) => els.map((el) => el.getBoundingClientRect()));
    expect(buttons).toHaveLength(3);
    expect(buttons[1].left).toBeGreaterThanOrEqual(buttons[0].right - 1);
    expect(buttons[2].left).toBeGreaterThanOrEqual(buttons[1].right - 1);
    for (const b of buttons) expect(b.height).toBeGreaterThanOrEqual(44);
    expect(buttons[2].right).toBeLessThanOrEqual(page.viewportSize()!.width);
    await bell.click();
    await expect(page).toHaveURL(/\/settings\/notifications$/);
    await expect(page.getByRole("heading", { name: "Notifications", level: 1 })).toBeVisible();
    await expect(page.getByText(/Urgent ones always come/)).toBeVisible();
    await expect(page.locator("main h2, .main-viewport h2")).toHaveText(["Today", "Yesterday", /Tue,? (Oct 20|20 Oct)/, /Fri,? (Oct 9|9 Oct)/]);

    const today = page.getByRole("region", { name: "Today" });
    const tsla = today.getByRole("listitem").filter({ hasText: "TSLA is down 6.2%" });
    await expect(tsla.getByText("Urgent")).toBeVisible();
    await expect(tsla.getByText("Sent")).toBeVisible();
    await expect(tsla.getByRole("link", { name: /TSLA is down/ })).toHaveAttribute("href", "/investment/stocks/TSLA");
    await expect(today.getByRole("listitem").filter({ hasText: "Fresh Mart" }).getByText("Held until 8:00am")).toBeVisible();
    const yesterday = page.getByRole("region", { name: "Yesterday" });
    await expect(yesterday.getByText("In a digest")).toHaveCount(2);
    await expect(page.getByText("Not sent — Telegram not linked")).toBeVisible();

    // A long message shows two lines until Show more.
    const summary = page.getByRole("listitem").filter({ hasText: "Good morning. Your portfolio" });
    const text = summary.locator(".note-text");
    const folded = (await text.boundingBox())!.height;
    await summary.getByRole("button", { name: "Show more" }).click();
    expect((await text.boundingBox())!.height).toBeGreaterThan(folded * 1.5);
    await summary.getByRole("button", { name: "Show less" }).click();
    expect((await text.boundingBox())!.height).toBeCloseTo(folded, 1);

    if (!isMobile) {
      const rail = page.getByRole("navigation", { name: "Main", exact: true });
      await expect(rail.getByRole("link", { name: "Settings" })).toHaveAttribute("aria-current", "page");
    }
    await expect(page.getByRole("navigation", { name: "Money pages" })).toHaveCount(0);
    // Opened from the bell on Home, so the way back is to Home, not up to Settings.
    await page.getByRole("link", { name: "Back", exact: true }).click();
    await expect(page).toHaveURL(/\/app$/);

    await page.goto("/settings");
    await page.getByRole("link", { name: /^Notifications/ }).click();
    await expect(page).toHaveURL(/\/settings\/notifications$/);
  });

  test("a message's link opens what it is about", async ({ page }) => {
    await fakeApi(page);
    await page.goto("/settings/notifications");
    await page.getByRole("link", { name: /Reminder: Rent is due/ }).click();
    await expect(page).toHaveURL(/\/accounting$/);
  });

  test("says so when nothing was sent", async ({ page }) => {
    await fakeApi(page);
    await page.route("**/api/notifications/history", (route) => route.fulfill({ json: [] }));
    await page.goto("/settings/notifications");
    await expect(page.getByText("Nothing sent in the last 30 days.")).toBeVisible();
  });
});

test("the Ledger has a compact Add and a More menu that opens, closes and goes to the import", async ({ page }) => {
  await fakeApi(page);
  await page.goto("/accounting/ledger");
  const add = page.getByRole("button", { name: "Add transaction" });
  await expect(add).toBeVisible();
  expect((await add.boundingBox())!.width).toBeLessThan(120);
  const more = page.getByRole("button", { name: "More" });
  await expect(more).toHaveAttribute("aria-expanded", "false");
  await expect(page.getByRole("link", { name: "Import statement" })).toHaveCount(0);

  await more.click();
  await expect(more).toHaveAttribute("aria-expanded", "true");
  const menu = page.getByRole("menu", { name: "More" });
  await expect(menu.getByRole("menuitem")).toHaveText(["Import statement", "Export CSV"]);
  await page.keyboard.press("Escape");
  await expect(menu).toHaveCount(0);
  await expect(more).toBeFocused();

  await more.click();
  await page.getByRole("heading", { name: "Ledger", level: 1 }).click();
  await expect(menu).toHaveCount(0);

  await more.click();
  await page.getByRole("menuitem", { name: "Import statement" }).click();
  await expect(page).toHaveURL(/\/settings\/import$/);
  await expect(page.getByRole("heading", { name: "Import a statement", level: 1 })).toBeVisible();
});

test("the Ledger's filters are one row; the Filter sheet has the types and Dates, and Custom dates shows From and To", async ({ page }) => {
  await fakeApi(page);
  await page.goto("/accounting/ledger");
  // One row: the search and the Filter button, with nothing else to filter by on the page.
  await expect(page.getByRole("searchbox", { name: "Search merchant or notes" })).toBeVisible();
  await expect(page.getByRole("group", { name: "Show" })).toHaveCount(0);
  await expect(page.getByRole("combobox", { name: "Dates" })).toHaveCount(0);
  await expect(page.getByRole("group", { name: "Active filters" })).toHaveCount(0);

  const sheet = await openFilters(page);
  const dates = sheet.getByRole("combobox", { name: "Dates" });
  await expect(dates).toHaveValue("any");
  await expect(sheet.getByLabel("From")).toHaveCount(0);
  await dates.selectOption("this");
  await expect(dates).toHaveValue("this");
  await dates.selectOption("custom");
  await expect(sheet.getByLabel("From")).toBeVisible();
  await expect(sheet.getByLabel("To", { exact: true })).toBeVisible();
  await dates.selectOption("any");
  await expect(sheet.getByLabel("From")).toHaveCount(0);
  await expect(sheet.getByRole("group", { name: "Show" }).getByRole("button")).toHaveText([
    "All",
    "Money out",
    "Money in",
    "Transfers",
    "Pending",
  ]);

  // Escape closes the sheet and the Filter button has the focus again.
  await page.keyboard.press("Escape");
  await expect(sheet).toHaveCount(0);
  await expect(page.getByRole("button", { name: /^Filter/ })).toBeFocused();
});

test("the Ledger's Filter sheet shows a count, chips and Clear, and nothing spills on a phone", async ({ page }) => {
  await fakeApi(page);
  await page.goto("/accounting/ledger");
  const sheet = await openFilters(page);
  await sheet.getByRole("button", { name: "Money out", exact: true }).click();
  await sheet.getByRole("combobox", { name: "Dates" }).selectOption("this");
  await expect(page.getByRole("button", { name: "Filter, 2 active" })).toBeVisible();
  await sheet.getByRole("button", { name: /^Show \d+ transactions?$/ }).click();
  await expect(sheet).toHaveCount(0);
  const chips = page.getByRole("group", { name: "Active filters" });
  await expect(chips.locator(".filter-chip")).toHaveText(["Money out×", "This month×"]);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);

  await (await openFilters(page)).getByRole("button", { name: "Clear" }).click();
  await page.keyboard.press("Escape");
  await expect(chips).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Filter", exact: true })).toBeVisible();
});

test("a Ledger row names its category under the merchant on a phone, and in its column on a wide screen", async ({ page, isMobile }) => {
  await fakeApi(page);
  await page.goto("/accounting/ledger");
  const row = page.getByRole("row").filter({ hasText: "Maxwell Food Centre" });
  const caption = row.locator(".category-line");
  if (isMobile) {
    await expect(caption).toBeVisible();
    await expect(caption).toHaveText("Dining Out");
    // Under the merchant, and clear of the amount on the right.
    const merchant = (await row.getByRole("button", { name: "Maxwell Food Centre" }).boundingBox())!;
    const category = (await caption.boundingBox())!;
    const amount = (await row.locator("td.amount").boundingBox())!;
    // On a line of its own: it starts below the middle of the merchant's line (font metrics
    // differ between machines, so not pinned to the merchant's exact bottom edge).
    expect(category.y).toBeGreaterThan(merchant.y + merchant.height / 2);
    expect(category.x + category.width).toBeLessThanOrEqual(amount.x + 1);
  } else {
    await expect(caption).toBeHidden();
    await expect(row.locator("td.secondary")).toContainText("Dining Out");
  }
});

test("the bottom bar on a phone is text labels with the Nexus mark in the middle and no icons, and nothing spills", async ({ page }, info) => {
  test.skip(info.project.name !== "mobile", "the bottom bar is a phone's");
  await fakeApi(page);
  for (const width of [390, 320, 280]) {
    await page.setViewportSize({ width, height: 640 });
    await page.goto("/");
    const bar = page.getByRole("navigation", { name: "Main (mobile)" });
    await expect(bar).toBeVisible();
    for (const label of ["Today", "Ask Prime", "Library"]) {
      await expect(bar.getByText(label, { exact: true }), `${label} at ${width}px`).toBeVisible();
    }
    // The names a screen reader hears still say what each is.
    const names = await bar.getByRole("link").evaluateAll((els) => els.map((e) => e.getAttribute("aria-label") ?? e.textContent));
    expect(names).toEqual(["Today (Home)"]);
    await expect(bar.getByRole("button")).toHaveCount(2); // Ask Prime and Library
    await expect(bar.getByRole("link").locator("svg")).toHaveCount(0);

    const problems = await bar.evaluate((el, w) => {
      const out: string[] = [];
      const bounds = (e: Element) => e.getBoundingClientRect();
      for (const target of el.querySelectorAll("a, button")) {
        const r = bounds(target);
        const name = target.getAttribute("aria-label") ?? target.textContent;
        if (r.left < 0 || r.right > w + 0.5) out.push(`${name} is outside the screen`);
        if (r.height < 44) out.push(`${name} is ${r.height}px tall`);
        if (r.width < 44) out.push(`${name} is ${r.width}px wide`);
      }
      for (const label of el.querySelectorAll(".nav-label")) {
        if (label.scrollWidth > label.clientWidth + 0.5) out.push(`${label.textContent} is clipped`);
      }
      if (document.documentElement.scrollWidth > document.documentElement.clientWidth) out.push("the page scrolls sideways");
      return out;
    }, width);
    expect(problems, `bottom bar at ${width}px`).toEqual([]);
  }
});

test("the bottom bar marks where you are, by weight as well as colour", async ({ page }, info) => {
  test.skip(info.project.name !== "mobile", "the bottom bar is a phone's");
  await fakeApi(page);
  await page.goto("/accounting/ledger");
  const bar = page.getByRole("navigation", { name: "Main (mobile)" });
  const library = bar.getByRole("button", { name: "Library" });
  await expect(library).toHaveAttribute("aria-current", "page");
  const weight = (name: string) =>
    bar.getByRole(name === "Library" ? "button" : "link", { name }).locator(".nav-label").evaluate((e) => Number(getComputedStyle(e).fontWeight));
  expect(await weight("Library")).toBeGreaterThan(await weight("Today (Home)"));
});

test("the Library sheet marks the area you are in", async ({ page }, info) => {
  test.skip(info.project.name !== "mobile", "the Library sheet opens from the phone's bottom bar");
  await fakeApi(page);
  await page.goto("/investment");
  await page.getByRole("navigation", { name: "Main (mobile)" }).getByRole("button", { name: "Library" }).click();
  const pages = page.getByRole("navigation", { name: "Library pages" });
  const here = pages.getByRole("link", { name: /Investment/ });
  await expect(here).toHaveAttribute("aria-current", "page");
  const colour = (name: RegExp) => pages.getByRole("link", { name }).locator("strong").evaluate((e) => getComputedStyle(e).color);
  expect(await colour(/Investment/)).not.toBe(await colour(/Money/));
  const weight = (name: RegExp) => pages.getByRole("link", { name }).locator("strong").evaluate((e) => Number(getComputedStyle(e).fontWeight));
  expect(await weight(/Investment/)).toBeGreaterThan(await weight(/Money/));
});

test("the rail on a wide screen keeps the full names", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "the rail is for wide screens");
  await fakeApi(page);
  await page.goto("/");
  const rail = page.getByRole("navigation", { name: "Main", exact: true });
  await expect(rail.getByRole("link")).toHaveText(["Today", "Money", "Investment", "Travel", "Settings"]);
});
