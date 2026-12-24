import { test, expect } from "@playwright/test";

/** HLX-108: an owner downloads the team's data, deletes the team and takes it back. Needs the real API. */
const BASE_URL = process.env.PLAYWRIGHT_BASE_URL || "http://localhost:3000";

test("a team can be downloaded, deleted and restored", async ({ page }) => {
  test.setTimeout(180_000);
  const email = `leaver-${Date.now()}@example.com`;
  await page.goto(`${BASE_URL}/signup`);
  await page.getByLabel("Full name").fill("Leaver");
  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill("TeamData123!");
  await page.getByLabel("Confirm password").fill("TeamData123!");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/onboarding/, { timeout: 60_000 });

  await page.goto(`${BASE_URL}/settings`);
  const card = page.getByRole("region", { name: "Team data" });
  const download = page.waitForEvent("download");
  await card.getByRole("link", { name: "Download team data" }).click({ timeout: 45_000 });
  expect((await download).suggestedFilename()).toMatch(/^heliox-export-\d{4}-\d\d-\d\d\.zip$/);

  const remove = card.getByRole("button", { name: "Delete team" });
  await expect(remove).toBeDisabled();
  await card.getByRole("textbox").fill("Leaver's Team");
  await remove.click();

  await expect(page).toHaveURL(/\/onboarding/, { timeout: 60_000 });
  const deleted = page.getByRole("region", { name: "Deleted teams" });
  await expect(deleted).toContainText("Leaver's Team is deleted");
  await deleted.getByRole("button", { name: "Restore Leaver's Team" }).click();

  await expect(page.getByText("No cost data yet")).toBeVisible({ timeout: 60_000 });
  await page.goto(`${BASE_URL}/settings`);
  await expect(page.getByText("Restored the team")).toBeVisible({ timeout: 45_000 });
});
