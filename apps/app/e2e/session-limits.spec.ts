import { test, expect, request, type Page } from "@playwright/test";

const BASE_URL = process.env.PLAYWRIGHT_BASE_URL || "http://localhost:3000";
const PASSWORD = "TestPassword123!";
const NOTICE = "You were signed out.";
const HERE = "/budgets?from=session-test";

test.describe.configure({ timeout: 120_000 });

async function signUp(page: Page): Promise<string> {
  const email = `session-${Date.now()}-${Math.random().toString(36).slice(2)}@example.com`;
  await page.goto(`${BASE_URL}/signup`);
  await page.getByLabel("Full name").fill(email);
  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByLabel("Confirm password").fill(PASSWORD);
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/(onboarding|\?|$)/, { timeout: 15_000 });
  return email;
}

async function signIn(page: Page, email: string) {
  const submit = page.getByRole("button", { name: "Sign in", exact: true });
  await expect(async () => {
    // Text typed before the page is interactive is not seen by the form, so type it again
    await page.getByLabel("Work email").fill("");
    await page.getByLabel("Work email").fill(email);
    await page.getByLabel("Password", { exact: true }).fill("");
    await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
    await expect(submit).toBeEnabled({ timeout: 1_000 });
  }).toPass({ timeout: 20_000 });
  await submit.click();
}

/** End the session on the server only: this browser keeps its cookie, as when a session goes idle. */
async function endSession(page: Page) {
  const cookies = (await page.context().cookies()).map((c) => `${c.name}=${c.value}`).join("; ");
  const elsewhere = await request.newContext({ extraHTTPHeaders: { Cookie: cookies } });
  expect((await elsewhere.post(`${BASE_URL}/api/v1/auth/logout`)).status()).toBe(200);
  await elsewhere.dispose();
}

async function openPage(page: Page) {
  await page.goto(BASE_URL + HERE);
  await expect(page.getByRole("button", { name: /^Notifications/ })).toBeVisible({ timeout: 30_000 });
}

test("only input reports activity; an ended session says so and returns to the same page", async ({ page }) => {
  const email = await signUp(page);
  let reports = 0;
  page.on("request", (r) => (reports += Number(r.url().endsWith("/api/v1/auth/activity"))));
  await openPage(page);
  await page.waitForTimeout(3_000);
  expect(reports).toBe(0);

  const reported = page.waitForResponse((r) => r.url().endsWith("/api/v1/auth/activity"));
  await page.mouse.click(5, 5);
  expect((await reported).status()).toBe(204);
  await page.mouse.click(5, 5);
  await page.waitForTimeout(1_000);
  expect(reports).toBe(1);

  await openPage(page);
  await endSession(page);
  await page.mouse.click(5, 5);
  await expect(page).toHaveURL(/\/login\?/, { timeout: 15_000 });
  await expect(page.getByText(NOTICE)).toBeVisible();
  await signIn(page, email);
  await expect(page).toHaveURL(BASE_URL + HERE, { timeout: 15_000 });
});

test("an unattended tab leaves by itself when its session ends", async ({ page }) => {
  await signUp(page);
  await openPage(page);
  await page.waitForTimeout(2_000);
  await endSession(page);
  // The stream notices at its next ping (30 s); the browser's reconnect is then refused
  await expect(page).toHaveURL(/\/login\?.*reason=signed_out/, { timeout: 60_000 });
  await expect(page.getByText(NOTICE)).toBeVisible();
});

test("signing out, or never having signed in, shows no notice", async ({ page }) => {
  await signUp(page);
  await openPage(page);
  await page.context().clearCookies();
  await page.evaluate(() => sessionStorage.clear());
  await page.goto(BASE_URL + HERE);
  await expect(page).toHaveURL(/\/login\?redirect=/, { timeout: 15_000 });
  await expect(page.getByRole("heading", { name: "Welcome back" })).toBeVisible();
  await expect(page.getByText(NOTICE)).toHaveCount(0);
});

test("an outage offers a retry instead of the sign-in page", async ({ page }) => {
  await signUp(page);
  await page.route("**/api/v1/me", (route) => route.fulfill({ status: 503, body: "{}" }));
  await page.goto(BASE_URL + HERE);
  const retry = page.getByRole("button", { name: "Try again" });
  await expect(retry).toBeVisible({ timeout: 20_000 });
  await page.unroute("**/api/v1/me");
  await retry.click();
  await expect(page.getByRole("button", { name: /^Notifications/ })).toBeVisible({ timeout: 30_000 });
});

test("sign-in opens pages on this site only", async ({ page }) => {
  const email = await signUp(page);
  await page.context().clearCookies();
  await page.goto(`${BASE_URL}/login?redirect=${encodeURIComponent("//other.example/budgets")}`);
  await signIn(page, email);
  await expect(page).toHaveURL(`${BASE_URL}/`, { timeout: 15_000 });
});
