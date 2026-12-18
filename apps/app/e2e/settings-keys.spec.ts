import { test, expect } from "@playwright/test";

/** A new key is shown once: nothing else done on the page may hide it, or make a second one by accident. */
test("a new API key stays visible until that key is revoked", async ({ page }) => {
  await page.goto("/signup");
  await page.getByLabel("Full name").fill("Key Person");
  await page.getByLabel("Work email").fill(`keys-${Date.now()}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill("SettingsKeys123!");
  await page.getByLabel("Confirm password").fill("SettingsKeys123!");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/onboarding/, { timeout: 60_000 });

  const now = new Date().toISOString();
  const keys = [{ id: "old-key-1", team_id: "t", key_name: "Old key", is_active: true, scope: "ingest", created_at: now }];
  let created = 0;
  await page.route("**/api/v1/teams/*/api-keys", async (route) => {
    if (route.request().method() === "GET") return route.fulfill({ json: keys });
    created += 1;
    await new Promise((done) => setTimeout(done, 500));
    const key = { ...keys[0], id: "new-key-1", key_name: "Agent key" };
    keys.push(key);
    return route.fulfill({ status: 201, json: { ...key, api_key: "heliox_shown_once" } });
  });
  await page.route("**/api/v1/teams/*/api-keys/*", (route) => {
    const key = keys.find((k) => route.request().url().endsWith(k.id));
    if (key) key.is_active = false;
    return route.fulfill({ status: 204 });
  });
  page.on("dialog", (dialog) => dialog.accept());

  await page.goto("/settings");
  await page.getByRole("button", { name: "Create key" }).dblclick({ timeout: 45_000 });
  await expect(page.getByText("heliox_shown_once")).toBeVisible();
  expect(created).toBe(1);

  await page.getByRole("button", { name: "Revoke Old key" }).click();
  await expect(page.getByText("Old key is revoked.")).toBeVisible();
  await expect(page.getByText("heliox_shown_once")).toBeVisible();

  await page.getByRole("button", { name: "Revoke Agent key" }).click();
  await expect(page.getByText("Agent key is revoked.")).toBeVisible();
  await expect(page.getByText("heliox_shown_once")).toHaveCount(0);
});
