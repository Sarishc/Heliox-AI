import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

/** HLX-096: a person in two teams chooses one, and everything they see belongs to it. Needs the real API. */
const PASSWORD = "TeamSwitch123!";

async function signUp(page: Page, name: string) {
  const email = `${name.toLowerCase()}-${Date.now()}@example.com`;
  await page.goto("/signup");
  await page.getByLabel("Full name").fill(name);
  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByLabel("Confirm password").fill(PASSWORD);
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/onboarding/, { timeout: 60_000 });
  return email;
}

async function csrf(page: Page) {
  const token = (await page.context().cookies()).find((cookie) => cookie.name.includes("csrf"));
  return token ? { "X-CSRF-Token": decodeURIComponent(token.value) } : undefined;
}

const me = async (request: APIRequestContext) => (await request.get("/api/v1/me")).json();

async function saveReport(page: Page, name: string) {
  const response = await page.request.post("/api/v1/reports", {
    headers: await csrf(page),
    data: { name, config: { start_date: "2026-01-01", end_date: "2026-01-02", sections: ["daily_spend"] } },
  });
  expect(response.status()).toBe(201);
}

test("an invited person joins with their account and switches between teams", async ({ browser }) => {
  test.setTimeout(180_000);
  const guest = await (await browser.newContext()).newPage();
  const guestEmail = await signUp(guest, "Guest");
  const own = await me(guest.request);
  await saveReport(guest, "Guest's own report");

  const host = await (await browser.newContext()).newPage();
  await signUp(host, "Host");
  const hosted = await me(host.request);
  await saveReport(host, "Host's report");
  const invite = await host.request.post(`/api/v1/teams/${hosted.team_id}/invites`, {
    headers: await csrf(host),
    data: { email: guestEmail, role: "viewer" },
  });
  expect(invite.ok()).toBeTruthy();
  const invitePath = new URL((await invite.json()).invite_link).pathname;

  // Signed out, with an account: told to log in, and brought back
  const visitor = await (await browser.newContext()).newPage();
  await visitor.goto(invitePath);
  await visitor.getByRole("button", { name: "Accept invite" }).click({ timeout: 45_000 });
  await expect(visitor.getByText("This email already has an account.")).toBeVisible();
  await visitor.getByRole("link", { name: "Log in" }).click();
  await visitor.getByLabel("Email").fill(guestEmail);
  await visitor.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await visitor.getByRole("button", { name: /^(Sign|Log) in$/ }).click();
  await expect(visitor).toHaveURL(new RegExp(invitePath), { timeout: 45_000 });
  await visitor.getByRole("button", { name: "Accept invite" }).click();
  await expect(visitor).toHaveURL(/:\d+\/$/, { timeout: 45_000 });

  // Accepting opens the new team
  const team = visitor.getByRole("combobox", { name: "Team" });
  await expect(team).toHaveValue(hosted.team_id, { timeout: 45_000 });
  await visitor.goto("/reports");
  await expect(visitor.getByText("Host's report")).toBeVisible({ timeout: 45_000 });
  await expect(visitor.getByText("Guest's own report")).toHaveCount(0);

  const otherTab = await visitor.context().newPage();
  await otherTab.goto("/reports");
  await expect(otherTab.getByText("Host's report")).toBeVisible({ timeout: 45_000 });

  await team.selectOption(own.team_id);
  await expect(visitor.getByText("Guest's own report")).toBeVisible({ timeout: 45_000 });
  await expect(visitor.getByText("Host's report")).toHaveCount(0);

  // The other tab follows when the person returns to it
  await otherTab.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(otherTab.getByText("Guest's own report")).toBeVisible({ timeout: 45_000 });

  // A team they are no longer in doesn't lock them out
  await visitor.context().addCookies([
    { name: "heliox_team", value: "0f8fad5b-d9cb-469f-a165-70867728950e", url: visitor.url() },
  ]);
  await visitor.goto("/reports");
  await expect(visitor.getByText("Guest's own report")).toBeVisible({ timeout: 45_000 });
});

test("a team choice left on the browser doesn't block the next person's sign-up", async ({ page }) => {
  test.setTimeout(120_000);
  await page.goto("/signup");
  await page.context().addCookies([
    { name: "heliox_team", value: "0f8fad5b-d9cb-469f-a165-70867728950e", url: page.url() },
  ]);
  await signUp(page, "Next");
  expect((await page.request.get("/api/v1/onboarding/status")).status()).toBe(200);
});
