import { test, expect } from "@playwright/test";

/** HLX-117: the menu opens a page with what CHANGELOG.md says. */
test("What's new shows the changelog", async ({ page }) => {
  test.setTimeout(120_000);
  await page.goto("/signup");
  await page.getByLabel("Full name").fill("News Person");
  await page.getByLabel("Work email").fill(`news-${Date.now()}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill("WhatsNew12345!");
  await page.getByLabel("Confirm password").fill("WhatsNew12345!");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/onboarding/, { timeout: 60_000 });

  await page.goto("/settings");
  await page.getByRole("link", { name: "What's new" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "What's new" })).toBeVisible({ timeout: 45_000 });
  await expect(page.getByRole("heading", { level: 2 }).first()).toHaveText(/^[A-Z][a-z]+ 20\d\d$/);
  await expect(page.getByRole("heading", { level: 3, name: "Upload costs as a CSV" })).toBeVisible();
  await expect(page.getByText("Leave out internal work")).toHaveCount(0); // the notes for authors
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/whats-new.png` });
});
