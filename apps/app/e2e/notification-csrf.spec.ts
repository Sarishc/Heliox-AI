import { expect, test } from "@playwright/test";

/** Marking notifications as read carries the CSRF token, or a server that checks it refuses. Needs the real API to sign up. */
const event = (id: string, severity: string) => ({
  event_id: id,
  event_type: "budget.breach",
  team_id: "8c0f3a5e-0000-4000-8000-000000000001",
  timestamp: "2026-12-24T09:00:00Z",
  payload: { severity },
  read: false,
});

test("marking all notifications as read sends the CSRF token", async ({ page }) => {
  test.setTimeout(120_000);
  await page.goto("/signup");
  await page.getByLabel("Full name").fill("Bell");
  await page.getByLabel("Work email").fill(`bell-${crypto.randomUUID()}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill("BellPassword123!");
  await page.getByLabel("Confirm password").fill("BellPassword123!");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/onboarding/, { timeout: 60_000 });

  // The server's own cookie where it checks the token; otherwise one to look for
  const existing = (await page.context().cookies()).find((cookie) => cookie.name === "heliox_csrf");
  const token = existing?.value ?? "token-for-this-test";
  if (!existing) await page.context().addCookies([{ name: "heliox_csrf", value: token, url: page.url() }]);

  const sent: (string | undefined)[] = [];
  await page.route("**/api/v1/events/recent", (route) =>
    route.fulfill({ json: { events: [event("e1", "high"), event("e2", "high")], unread_count: 2 } })
  );
  await page.route("**/api/v1/events/*/read", (route) => {
    sent.push(route.request().headers()["x-csrf-token"]);
    return route.fulfill({ json: { ok: true } });
  });
  await page.goto("/reports");
  await page.getByRole("button", { name: "Notifications (2 unread)" }).click({ timeout: 45_000 });
  await page.getByRole("button", { name: "Mark all read" }).click();
  await expect(page.getByRole("button", { name: "Notifications", exact: true })).toBeVisible();
  expect(sent).toEqual([token, token]);
});
