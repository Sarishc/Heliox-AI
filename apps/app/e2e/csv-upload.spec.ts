import { test, expect, type Page } from "@playwright/test";

/**
 * HLX-081: a team owner uploads a cost CSV on Settings > Integrations.
 * 98 of 100 rows are stored, the 2 bad ones are listed with their file line and reason,
 * and uploading the same file again stores nothing new.
 *
 * Runs against a real backend behind the app's /api proxy (multipart and CSRF included).
 */
const BASE_URL = process.env.PLAYWRIGHT_BASE_URL || "http://localhost:3000";

const ROWS = 100;
const DAILY_COST = 10.25;
const UPLOAD_TIMEOUT = { timeout: 30_000 };

function isoDay(daysAgo: number): string {
  const d = new Date();
  d.setUTCDate(d.getUTCDate() - daysAgo);
  return d.toISOString().slice(0, 10);
}

/** Header on line 1, so data row N is on file line N + 1. Lines 11 and 51 are bad. */
function costCsv(): Buffer {
  const lines = ["date,provider,gpu_type,cost_usd"];
  for (let i = 1; i <= ROWS; i++) {
    const date = i === 10 ? "not-a-date" : isoDay(i);
    const cost = i === 50 ? "-5" : String(DAILY_COST);
    lines.push(`${date},aws,a100,${cost}`);
  }
  return Buffer.from(lines.join("\n") + "\n");
}

async function signUp(page: Page): Promise<void> {
  const password = "CsvUpload123!";
  await page.goto(`${BASE_URL}/signup`);
  await page.getByLabel("Full name").fill("Csv Upload");
  await page.getByLabel("Work email").fill(`csv-${crypto.randomUUID()}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByLabel("Confirm password").fill(password);
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/onboarding/, { timeout: 20_000 });
}

test("CSV upload: good rows stored, bad rows explained, re-upload adds nothing", async ({ page }) => {
  test.setTimeout(90_000);
  await signUp(page);
  await page.goto(`${BASE_URL}/settings/integrations`);

  const card = page.getByTestId("csv-upload-card");
  await card.getByLabel("Cost CSV file").setInputFiles({ name: "costs.csv", mimeType: "text/csv", buffer: costCsv() });
  await card.getByRole("button", { name: "Upload" }).click();

  await expect(card.getByRole("status")).toHaveText("Imported 98 new rows, updated 0, rejected 2.", UPLOAD_TIMEOUT);
  const rejected = card.getByTestId("csv-rejected-rows").getByRole("listitem");
  await expect(rejected).toHaveCount(2);
  await expect(rejected.nth(0)).toContainText("Row 11:");
  await expect(rejected.nth(0)).toContainText(/date/i);
  await expect(rejected.nth(1)).toContainText("Row 51:");
  await expect(rejected.nth(1)).toContainText(/cost/i);

  // The same file again: every good row already exists, so nothing is added
  await card.getByRole("button", { name: "Upload" }).click();
  await expect(card.getByRole("status")).toHaveText("Imported 0 new rows, updated 98, rejected 2.", UPLOAD_TIMEOUT);

  // The team's total is each good row once
  const query = new URLSearchParams({ start_date: isoDay(ROWS), end_date: isoDay(0) });
  const total = await page.request.get(`${BASE_URL}/api/v1/costs/total?${query}`);
  expect(total.status(), await total.text()).toBe(200);
  expect(Number((await total.json()).total_cost_usd)).toBeCloseTo(98 * DAILY_COST, 2);
});

test("CSV upload: a file with no valid rows shows why and stores nothing", async ({ page }) => {
  test.setTimeout(90_000);
  await signUp(page);
  await page.goto(`${BASE_URL}/settings/integrations`);

  const card = page.getByTestId("csv-upload-card");
  const buffer = Buffer.from("date,provider,gpu_type,cost_usd\nnot-a-date,aws,a100,10\n");
  await card.getByLabel("Cost CSV file").setInputFiles({ name: "bad.csv", mimeType: "text/csv", buffer });
  await card.getByRole("button", { name: "Upload" }).click();

  await expect(card.getByRole("alert")).toHaveText("No valid rows in the CSV.", UPLOAD_TIMEOUT);
  await expect(card.getByTestId("csv-rejected-rows").getByRole("listitem")).toContainText("Row 2:");
  await expect(card.getByRole("status")).toHaveCount(0);
});
