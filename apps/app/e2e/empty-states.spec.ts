import { test, expect, type Page } from "@playwright/test";

/**
 * HLX-077: a brand-new account opens every page in the navigation. Nothing fails, no figure is
 * invented, and each page says what to do next. Needs the real API (see golden-path.spec.ts).
 */
const BASE_URL = process.env.PLAYWRIGHT_BASE_URL || "http://localhost:3000";

const connect = (page: Page) =>
  page.getByRole("main").getByRole("link", { name: /^Connect (a data source|data source|cloud provider)$/ }).first();

const PAGES: { path: string; nextStep: (page: Page) => ReturnType<Page["locator"]>; says?: string[] }[] = [
  { path: "/", nextStep: connect, says: ["No cost data yet"] },
  { path: "/analytics", nextStep: connect, says: ["No model costs in this period", "No project costs in this period"] },
  { path: "/roi", nextStep: connect },
  {
    path: "/forecast",
    nextStep: connect,
    says: [
      "A forecast needs 7 days of spend data; you have 0.",
      "Capacity risk needs 7 days of GPU usage data; you have 0.",
    ],
  },
  { path: "/optimization", nextStep: connect, says: ["No savings opportunities in this period"] },
  {
    path: "/budgets",
    nextStep: (page) => page.getByRole("button", { name: "Create budget" }),
    says: ["No budgets configured yet. Create your first with the form above"],
  },
  {
    path: "/settings/integrations",
    nextStep: (page) => page.getByRole("button", { name: "Choose a provider" }),
    says: ["No integrations yet"],
  },
  { path: "/billing", nextStep: (page) => page.getByRole("button", { name: "Upgrade" }).first() },
  { path: "/settings", nextStep: (page) => page.getByRole("button", { name: "Create key" }) },
];

test("a new account finds no errors, no invented numbers and a next step on every page", async ({ page }) => {
  test.setTimeout(300_000);
  await page.goto(`${BASE_URL}/signup`);
  await page.getByLabel("Full name").fill("New Person");
  await page.getByLabel("Work email").fill(`empty-${Date.now()}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill("EmptyState123!");
  await page.getByLabel("Confirm password").fill("EmptyState123!");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/onboarding/, { timeout: 60_000 });

  const problems: string[] = [];
  page.on("response", (r) => {
    if (r.url().includes("/api/") && r.status() >= 400) {
      problems.push(`${new URL(page.url()).pathname}: ${r.status()} ${new URL(r.url()).pathname}`);
    }
  });
  page.on("pageerror", (e) => problems.push(`${new URL(page.url()).pathname}: ${e.message}`));

  for (const { path, nextStep, says = [] } of PAGES) {
    await test.step(path, async () => {
      await page.goto(`${BASE_URL}${path}`);
      await expect(nextStep(page), `${path} names its next step`).toBeVisible({ timeout: 45_000 });
      for (const text of says) await expect(page.getByText(text).first()).toBeVisible({ timeout: 30_000 });
      // The app keeps an event stream open, so "networkidle" never comes: give late requests a moment
      await page.waitForTimeout(1500);

      const main = await page.getByRole("main").innerText();
      expect(main, `${path} shows sample data`).not.toContain("Sample data");
      expect(main, `${path} shows an error`).not.toMatch(/could ?n[o']t load|unable to|failed to|something went wrong/i);
      if (path !== "/billing") {
        // Plan prices are real; anywhere else a new account has spent and can save nothing
        const amounts = (main.match(/\$\d[\d,.]*/g) ?? []).filter((a) => Number(a.replace(/[^\d.]/g, "")) > 0);
        expect(amounts, `${path} shows amounts this account never had`).toEqual([]);
      }
    });
  }
  expect(problems).toEqual([]);
});
