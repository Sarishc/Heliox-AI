import { test, expect } from "@playwright/test";

/**
 * HLX-076: a new account loads sample data from the empty dashboard, sees it labelled on every page
 * in the navigation, and removes it with one click. Needs the real API (see golden-path.spec.ts).
 */
const BASE_URL = process.env.PLAYWRIGHT_BASE_URL || "http://localhost:3000";
const PAGES = [
  "/", "/analytics", "/roi", "/customers", "/auto-stop", "/reservations", "/forecast", "/optimization", "/recommendations", "/budgets", "/alerts", "/reports",
  "/reconciliation", "/settings", "/settings/integrations", "/billing", "/whats-new",
];

test("sample data is one click to load, labelled on every page and one click to remove", async ({ page }) => {
  test.setTimeout(300_000);
  await page.goto(`${BASE_URL}/signup`);
  await page.getByLabel("Full name").fill("Sample Person");
  await page.getByLabel("Work email").fill(`sample-${Date.now()}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill("SampleData123!");
  await page.getByLabel("Confirm password").fill("SampleData123!");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/onboarding/, { timeout: 60_000 });

  await page.goto(`${BASE_URL}/`);
  await page.getByRole("button", { name: "Explore with sample data" }).click({ timeout: 45_000 });
  const notice = page.getByRole("region", { name: "Sample data" });
  await expect(notice).toBeVisible({ timeout: 45_000 });
  await expect(page.getByText("No cost data yet")).toHaveCount(0);

  // HLX-028: the overview ranks the sample team's projects
  await expect(page.getByRole("listitem").filter({ hasText: "support-llm" }).first()).toBeVisible();

  for (const path of PAGES) {
    await page.goto(`${BASE_URL}${path}`);
    await expect(notice, `${path} labels sample data`).toBeVisible({ timeout: 45_000 });
  }

  await page.goto(`${BASE_URL}/`);
  await notice.getByRole("button", { name: "Remove sample data" }).click();
  await expect(page.getByText("No cost data yet")).toBeVisible({ timeout: 45_000 });
  await expect(notice).toHaveCount(0);
});
