import { expect, test } from "@playwright/test";

import { fakeApi } from "./fake-api";

// Today is Monday 2 November 2026 in Singapore, so December 2026 is a month ahead.
test.use({ timezoneId: "Asia/Singapore", reducedMotion: "reduce" });

test("set and clear a limit for a coming month on the Budgets page, other months unchanged", async ({ page }) => {
  const state = await fakeApi(page, { today: "2026-11-02" });
  state.budgets.push({ id: "b1", category_id: null, limit: 600, spent: 150 });
  await page.clock.setFixedTime(new Date("2026-11-02T04:00:00Z"));

  await page.goto("/accounting/budgets");
  const picker = page.getByRole("group", { name: "Month", exact: true });
  await expect(picker).toContainText(/November.*2026/);
  await expect(page.getByRole("region", { name: "Monthly limits" })).toContainText(/SGD.600\.00/);

  // A month ahead: its limits, at the usual one.
  await picker.getByRole("button", { name: "Next month" }).click();
  await expect(page).toHaveURL(/\/accounting\/budgets\?month=2026-12$/);
  await expect(picker).toContainText(/December.*2026/);
  const december = page.getByRole("list", { name: /Budgets for December/ });
  await expect(december).toContainText(/SGD.600\.00/);

  // Give December its own limit.
  await december.getByRole("button", { name: /Set for December/ }).click();
  const form = page.getByRole("form", { name: /Limit for December/ });
  await form.getByLabel(/Limit for December/).fill("900");
  await form.getByRole("button", { name: "Save" }).click();
  await expect(december).toContainText(/SGD.900\.00/);
  await expect(december).toContainText(/Usual SGD.600\.00.*December.*2026 SGD.900\.00/);

  // November and January keep the usual limit.
  await picker.getByRole("button", { name: "Previous month" }).click();
  await expect(page.getByRole("region", { name: "Monthly limits" })).toContainText(/SGD.600\.00/);
  await expect(page.getByRole("region", { name: "Monthly limits" })).not.toContainText(/SGD.900\.00/);
  await expect(page.getByRole("region", { name: "Monthly limits" })).toContainText(/Own limit also for.*December.*2026/);
  await picker.getByRole("button", { name: "Next month" }).click();
  await picker.getByRole("button", { name: "Next month" }).click();
  await expect(picker).toContainText(/January.*2027/);
  await expect(page.getByRole("list", { name: /Budgets for January/ })).toContainText(/SGD.600\.00/);

  // Back to December, and use the usual limit again.
  await picker.getByRole("button", { name: "Previous month" }).click();
  await expect(december).toContainText(/SGD.900\.00/);
  await december.getByRole("button", { name: "Use usual" }).click();
  await expect(december).toContainText(/SGD.600\.00/);
  await expect(december).not.toContainText(/SGD.900\.00/);
  await expect(december.getByRole("button", { name: /Set for December/ })).toBeVisible();

  // The picker stops twelve months ahead.
  await page.goto("/accounting/budgets?month=2027-11");
  await expect(page.getByRole("group", { name: "Month", exact: true })).toContainText(/November.*2027/);
  await expect(page.getByRole("button", { name: "Next month" })).toBeDisabled();
});
