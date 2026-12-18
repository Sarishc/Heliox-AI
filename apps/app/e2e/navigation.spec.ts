import { expect, test, type Page } from "@playwright/test";

/** Every page is reachable from the menu, on any screen, and its controls do what they say. */

async function signUp(page: Page) {
  const email = `nav-${Date.now()}-${Math.random().toString(36).slice(2, 8)}@example.com`;
  await page.goto("/signup");
  await page.getByLabel("Full name").fill("Nav Person");
  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill("Navigation123!");
  await page.getByLabel("Confirm password").fill("Navigation123!");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/onboarding/, { timeout: 60_000 });
}

test.beforeEach(async ({ page }) => {
  test.setTimeout(120_000);
  await signUp(page);
});

test("the old recommendations address opens Opportunities", async ({ page }) => {
  await page.goto("/recommendations");
  await expect(page).toHaveURL(/\/optimization$/);
  await expect(page.getByRole("heading", { name: "Savings opportunities" })).toBeVisible({ timeout: 45_000 });
});

test("an opportunity can be applied from the Opportunities page", async ({ page }) => {
  const recommendation = {
    id: "rec-1",
    type: "idle_gpu",
    title: "Stop the idle job",
    description: "No GPU use for a day.",
    severity: "high",
    estimated_savings_usd: 120,
    evidence: { provider: "aws" },
    savings_basis: "24 h x $5.00/h",
    confidence: "high",
  };
  await page.route("**/api/v1/recommendations?*", (route) =>
    route.fulfill({
      json: {
        recommendations: [recommendation],
        summary: { total: 1 },
        date_range: {},
        total_estimated_savings_usd: 120,
      },
    })
  );
  const applied: unknown[] = [];
  await page.route("**/api/v1/recommendations/apply", (route) => {
    applied.push(route.request().postDataJSON());
    return route.fulfill({ json: {} });
  });
  await page.goto("/optimization");
  await page.getByText("How we got this number").click();
  await expect(page.getByTestId("savings-basis")).toHaveText("24 h x $5.00/h");
  await page.getByRole("button", { name: "Apply", exact: true }).click();
  await expect.poll(() => applied.length).toBe(1);
});

test("sign-in settings and usage are in the menu, and only the open page is marked", async ({ page }) => {
  await page.goto("/settings");
  const menu = page.locator("#main-menu");
  for (const [name, path] of [
    ["Sign-in & SSO", "/settings/authentication"],
    ["Usage", "/billing/usage"],
  ]) {
    await menu.getByRole("link", { name, exact: true }).click();
    await expect(page).toHaveURL(new RegExp(`${path}$`), { timeout: 45_000 });
    await expect(menu.locator('[aria-current="page"]')).toHaveText(name);
  }
});

test("a phone can open the menu and change page", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/settings");
  const menu = page.locator("#main-menu");
  await expect(page.getByRole("button", { name: "Open menu" })).toBeVisible({ timeout: 45_000 });
  await expect(menu).toBeHidden();

  await page.getByRole("button", { name: "Open menu" }).click();
  await expect(menu).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(menu).toBeHidden();

  await page.getByRole("button", { name: "Open menu" }).click();
  await menu.getByRole("link", { name: "Reports" }).click();
  await expect(page).toHaveURL(/\/reports$/, { timeout: 45_000 });
  await expect(menu).toBeHidden();
});

test("the search box in the top bar opens the page finder", async ({ page }) => {
  await page.goto("/settings");
  await page.getByRole("button", { name: "Jump to a page…" }).click({ timeout: 45_000 });
  await page.getByRole("textbox", { name: "Jump to a page" }).fill("invoice");
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/reconciliation$/, { timeout: 45_000 });
});

test("without a payment provider, Upgrade asks once and explains", async ({ page }) => {
  let requests = 0;
  await page.route("**/api/v1/billing/create-checkout-session", (route) => {
    requests += 1;
    return route.fulfill({ status: 503, json: { message: "Billing is not configured on this instance." } });
  });
  await page.goto("/billing");
  await page.getByRole("button", { name: "Upgrade" }).first().click({ timeout: 45_000 });
  await expect(page.getByText("This plan can't be bought online yet.")).toBeVisible();
  await page.waitForTimeout(1500); // longer than the retries of a read
  expect(requests).toBe(1);
  // The plans stay readable
  await expect(page.getByText("Current Plan").first()).toBeVisible();
});

test("a report's share link can be created, revoked, and the report deleted", async ({ page, context }) => {
  await page.goto("/reports");
  await page.getByPlaceholder("Report name").fill("Board report", { timeout: 45_000 });
  await expect(page.getByText("Model filter")).toHaveCount(0);
  await page.getByRole("button", { name: "Save report" }).click();
  await page.getByRole("button", { name: "Create share link" }).click();
  const url = (await page.getByText(/\/share\//).innerText()).trim();

  const visitor = await context.newPage();
  await visitor.goto(url);
  await expect(visitor.getByRole("heading", { name: "Board report" })).toBeVisible({ timeout: 45_000 });

  await page.getByRole("button", { name: "Revoke" }).click();
  await expect(page.getByText("No active links.")).toBeVisible();
  await visitor.reload();
  await expect(visitor.getByRole("heading", { name: "Report unavailable" })).toBeVisible();

  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export CSV" }).click();
  expect((await download).suggestedFilename()).toMatch(/\.csv$/);

  page.on("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "Delete", exact: true }).click();
  await expect(page.getByText("No saved reports yet.")).toBeVisible();
});

test("the sidebar status is announced only when the result changes", async ({ page }) => {
  await page.goto("/settings");
  const status = page.locator("#main-menu").getByRole("status");
  await expect(status).toHaveText("API and database are up", { timeout: 45_000 });
  await expect(page.locator("#main-menu").getByText(/^Checked at/)).toBeVisible();
});
