import { test, expect, type Browser, type Page } from "@playwright/test";

/** HLX-109: an admin makes a key and is removed; the owner is told and sees which key to rotate. Needs the real API. */
const BASE_URL = process.env.PLAYWRIGHT_BASE_URL || "http://localhost:3000";

async function signUp(browser: Browser, name: string): Promise<{ page: Page; email: string }> {
  const page = await (await browser.newContext()).newPage();
  const email = `${name.toLowerCase()}-${Date.now()}@example.com`;
  await page.goto(`${BASE_URL}/signup`);
  await page.getByLabel("Full name").fill(name);
  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill("ApiKeys123!");
  await page.getByLabel("Confirm password").fill("ApiKeys123!");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/onboarding/, { timeout: 60_000 });
  return { page, email };
}

test("a removed member's key is flagged until it is rotated", async ({ browser }) => {
  test.setTimeout(240_000);
  const owner = await signUp(browser, "Owner");
  const admin = await signUp(browser, "Admin");

  await owner.page.goto(`${BASE_URL}/settings/members`);
  await owner.page.getByLabel(/email/i).first().fill(admin.email, { timeout: 45_000 });
  await owner.page.getByLabel(/role/i).first().selectOption("admin");
  const invited = owner.page.waitForResponse((r) => r.url().includes("/invites") && r.request().method() === "POST");
  await owner.page.getByRole("button", { name: /invite/i }).first().click();
  const { invite_link: link } = await (await invited).json();

  await admin.page.goto(`${BASE_URL}${new URL(link, BASE_URL).pathname}${new URL(link, BASE_URL).search}`);
  await admin.page.getByRole("button", { name: /accept|join/i }).click({ timeout: 45_000 });
  const me = await owner.page.request.get(`${BASE_URL}/api/v1/me`);
  const { team_id: teamId } = await me.json();
  await expect
    .poll(async () => (await admin.page.request.get(`${BASE_URL}/api/v1/teams/${teamId}`)).status(), { timeout: 30_000 })
    .toBe(200);
  await admin.page.context().addCookies([{ name: "heliox_team", value: teamId, url: BASE_URL }]);
  await admin.page.goto(`${BASE_URL}/settings`);
  await admin.page.getByLabel("Key name").fill("Nightly export", { timeout: 45_000 });
  await admin.page.getByLabel("Key expiry").selectOption("90");
  await admin.page.getByRole("button", { name: "Create key" }).click();
  await expect(admin.page.getByText("New API key (save now)")).toBeVisible({ timeout: 30_000 });

  await owner.page.reload();
  await owner.page.getByRole("button", { name: new RegExp(`remove.*${admin.email}`, "i") }).click({ timeout: 45_000 });
  await owner.page.getByRole("button", { name: "Remove from team" }).click();
  await expect(owner.page.getByText("An API key they created still works")).toBeVisible({ timeout: 30_000 });

  await owner.page.goto(`${BASE_URL}/settings`);
  await expect(owner.page.getByText(`${admin.email} created this key`)).toBeVisible({ timeout: 45_000 });
  await owner.page.getByRole("button", { name: "Rotate Nightly export" }).click();
  await expect(owner.page.getByText(`${admin.email} created this key`)).toHaveCount(0, { timeout: 30_000 });
});
