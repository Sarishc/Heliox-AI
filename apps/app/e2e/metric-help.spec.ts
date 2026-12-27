import { test, expect } from "@playwright/test";

/** HLX-103: every headline figure says how it is calculated. Needs the real API (see golden-path.spec.ts). */
const BASE_URL = process.env.PLAYWRIGHT_BASE_URL || "http://localhost:3000";
const FIGURES = {
  "/": [
    "GPU Spend (MTD)",
    "Expected this month",
    "Paid for idle time",
    "GPU utilization",
    "Active GPU Types",
    "Total Spend (All Time)",
  ],
  "/analytics": ["Total Spend", "Cost per GPU-hour", "Allocated GPU-hours", "GPU Types"],
  "/forecast": ["Next 7 days", "Average per day", "Highest day"],
  "/roi": ["Total Spend", "Potential Savings", "Savings Rate", "Anomalies"],
  "/recommendations": ["Potential Savings", "Opportunities", "High Severity"],
};

test("no headline figure lacks an explanation", async ({ page }) => {
  test.setTimeout(240_000);
  await page.goto(`${BASE_URL}/signup`);
  await page.getByLabel("Full name").fill("Metric Person");
  await page.getByLabel("Work email").fill(`metric-${Date.now()}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill("MetricHelp123!");
  await page.getByLabel("Confirm password").fill("MetricHelp123!");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/onboarding/, { timeout: 60_000 });
  // The web app sends this token with every change; a server with CSRF protection on refuses one without it
  const csrf = (await page.context().cookies()).find((cookie) => cookie.name === "heliox_csrf")?.value ?? "";
  const loaded = await page.request.post(`${BASE_URL}/api/v1/sample-data`, {
    headers: { Origin: BASE_URL, "X-CSRF-Token": csrf },
  });
  expect(loaded.ok(), await loaded.text()).toBe(true);

  const missing: string[] = [];
  for (const [path, expected] of Object.entries(FIGURES)) {
    await page.goto(`${BASE_URL}${path}`);
    const figures = page.locator("[data-kpi]");
    await expect(figures, path).toHaveCount(expected.length, { timeout: 60_000 });
    for (const figure of await figures.all()) {
      const label = (await figure.getAttribute("data-kpi")) ?? "";
      expect(expected).toContain(label);
      const help = figure.locator("details");
      if ((await help.count()) !== 1) {
        missing.push(`${path}: ${label}`);
        continue;
      }
      await help.locator("summary").click();
      await expect(help.locator("p")).toBeVisible();
    }
  }
  expect(missing).toEqual([]);
});
