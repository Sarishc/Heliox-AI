import { test, expect } from "@playwright/test";

/** HLX-030: the integrations page says how a sync goes, and never that it is done when it was only asked for. */
test("a sync that nothing picks up says so, and the page follows it until it ends", async ({ page }) => {
  test.setTimeout(120_000);
  await page.goto("/signup");
  await page.getByLabel("Full name").fill("Sync Person");
  await page.getByLabel("Work email").fill(`sync-${Date.now()}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill("SyncState12345!");
  await page.getByLabel("Confirm password").fill("SyncState12345!");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/onboarding/, { timeout: 60_000 });

  const id = "8c0f3a5e-0000-4000-8000-0000000000c1";
  const now = new Date().toISOString();
  const connection = {
    id, team_id: id, provider: "azure", name: "Azure billing", description: null, config: {}, status: "active",
    last_error: null, last_sync_at: now, last_successful_sync_at: now, auto_sync_enabled: true,
    sync_interval_minutes: 60, created_at: now, updated_at: now,
  };
  let sync: string | null = null;
  let brokerDown = false;
  let healthDown = false;
  await page.route("**/api/v1/integrations", (route) => route.fulfill({ json: { connections: [connection], total: 1 } }));
  await page.route("**/api/v1/integrations/health-summary", (route) =>
    healthDown ? route.fulfill({ status: 500, json: { message: "down" } }) : route.fulfill({
      json: {
        connections: [
          { connection_id: id, health: "healthy", stale: false, stale_hours: null, last_successful_sync_at: now,
            rows_imported_last_sync: 3, error: null, sync, sync_since: sync && now },
        ],
      },
    })
  );
  await page.route(`**/api/v1/integrations/${id}/sync`, (route) => {
    if (brokerDown) {
      return route.fulfill({
        status: 503,
        json: { error: "http_error", message: "The sync couldn't be started. Try again in a few minutes." },
      });
    }
    sync = "waiting";
    return route.fulfill({ json: { id, status: "running" } });
  });

  await page.goto("/settings/integrations");
  const syncNow = page.getByRole("button", { name: "Sync Now" });
  await expect(syncNow).toBeVisible({ timeout: 45_000 });
  await expect(page.getByTestId("sync-state")).toHaveCount(0);

  await syncNow.click();
  await expect(page.getByText("Sync requested")).toBeVisible();
  await expect(page.getByText("Sync complete")).toHaveCount(0);
  await expect(page.getByTestId("sync-state")).toContainText("nothing has picked it up yet");

  healthDown = true; // a failed refresh changes nothing and doesn't end the refreshing
  await page.waitForResponse((r) => r.url().includes("health-summary") && r.status() === 500, { timeout: 20_000 });
  await expect(page.getByTestId("sync-state")).toContainText("nothing has picked it up yet");
  healthDown = false;

  sync = "running";
  await expect(page.getByTestId("sync-state")).toContainText("A sync is running.", { timeout: 20_000 });
  sync = null;
  await expect(page.getByTestId("sync-state")).toHaveCount(0, { timeout: 20_000 });

  brokerDown = true;
  await syncNow.click();
  await expect(page.getByText("The sync couldn't be started. Try again in a few minutes.")).toBeVisible();
});
