import { test, expect } from "@playwright/test";

/**
 * HLX-049: the golden path a new customer walks on day one.
 * signup -> onboarding creates the team's API key -> data sent with that key
 * -> the dashboard shows it -> the forecast is built from it.
 *
 * Runs against a real backend (PLAYWRIGHT_API_URL) behind the app's /api proxy.
 */
const BASE_URL = process.env.PLAYWRIGHT_BASE_URL || "http://localhost:3000";
const API_URL = process.env.PLAYWRIGHT_API_URL || "http://localhost:8000";

const DAYS = 14;
const DAILY_COST = 1234.5;

function isoDay(daysAgo: number): string {
  const d = new Date();
  d.setUTCDate(d.getUTCDate() - daysAgo);
  return d.toISOString().slice(0, 10);
}

test("golden path: signup -> key -> ingest -> dashboard -> forecast", async ({ page, request }) => {
  test.setTimeout(120_000);
  const stamp = Date.now();
  const email = `golden-${stamp}@example.com`;
  const password = "GoldenPath123!";

  // 1. Sign up
  await page.goto(`${BASE_URL}/signup`);
  await page.getByLabel("Full name").fill("Golden Path");
  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByLabel("Confirm password").fill(password);
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/onboarding/, { timeout: 20_000 });

  // 2. Onboarding names the team and creates its API key, shown once
  await page.getByRole("button", { name: "Get started" }).click();
  await page.getByPlaceholder("My Team").fill(`Golden ${stamp}`);
  await page.getByPlaceholder("Default key").fill("golden agent");
  await page.getByRole("button", { name: "Save and create key" }).click();
  await expect(page.getByRole("heading", { name: "Save your API key" })).toBeVisible({ timeout: 15_000 });
  const apiKey = (await page.getByTestId("api-key-display").innerText()).trim();
  expect(apiKey).toMatch(/^\S{20,}$/);

  // 3. The agent sends two weeks of cost data with that key
  const records = Array.from({ length: DAYS }, (_, i) => ({
    date: isoDay(i + 1),
    provider: "aws",
    gpu_type: "a100",
    cost_usd: DAILY_COST,
  }));
  const ingest = await request.post(`${API_URL}/api/v1/ingest/cost`, {
    headers: { "X-API-Key": apiKey },
    data: { records },
  });
  expect(ingest.status(), await ingest.text()).toBe(200);
  expect((await ingest.json()).status).toBe("success");

  // The browser session is in place before the dashboard's first read
  const me = await page.request.get(`${BASE_URL}/api/v1/me`);
  expect(me.status(), await me.text()).toBe(200);

  // 4. The dashboard shows the team's spend (session-authenticated reads through the /api proxy)
  const kpis = page.waitForResponse((r) => r.url().includes("/api/v1/costs/kpis") && r.request().method() === "GET");
  await page.goto(`${BASE_URL}/`);
  const kpiResponse = await kpis;
  expect(kpiResponse.status()).toBe(200);
  // Exactly this team's data: all-time spend is every record sent above, no more, no less
  const allTime = ((await kpiResponse.json()) as { label: string; value: number }[]).find(
    (k) => k.label === "Total Spend (All Time)",
  );
  expect(allTime?.value).toBeCloseTo(DAYS * DAILY_COST, 2);
  await expect(page.getByRole("heading", { name: "Executive Overview" }).first()).toBeVisible({ timeout: 15_000 });

  // 5. The forecast is built from that history, not the "not enough data" empty state
  const forecast = page.waitForResponse(
    (r) =>
      r.request().method() === "GET" &&
      r.url().includes("/api/v1/forecast/spend") &&
      r.url().includes("horizon_days=") &&
      r.url().includes("allow_empty=true"),
  );
  await page.goto(`${BASE_URL}/forecast`);
  const forecastResponse = await forecast;
  expect(forecastResponse.status()).toBe(200);
  const body = await forecastResponse.json();
  expect(body.forecast_method).not.toBe("insufficient_data");
  expect(body.historical.length).toBeGreaterThanOrEqual(7);
  expect(body.forecast.length).toBeGreaterThan(0);
  await expect(page.getByRole("heading", { name: "Cost Forecasting" }).first()).toBeVisible();
});
