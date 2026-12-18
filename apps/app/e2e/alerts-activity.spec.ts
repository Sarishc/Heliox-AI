import { expect, test } from "@playwright/test";

/** HLX-092 and HLX-098, in the app. Needs the real API. The test server can't send email, and says so. */
test("a test alert reports each channel, and the activity log names who set it up", async ({ page }) => {
  test.setTimeout(120_000);
  const email = `alerts-${Date.now()}@example.com`;
  await page.goto("/signup");
  await page.getByLabel("Full name").fill("Alerts");
  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill("AlertsTest123!");
  await page.getByLabel("Confirm password").fill("AlertsTest123!");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/onboarding/, { timeout: 60_000 });

  await page.goto("/alerts");
  const send = page.getByRole("button", { name: "Send test alert" });
  await send.click({ timeout: 45_000 });
  await expect(page.getByText("Set up Slack or email alerts first")).toBeVisible();

  await page.getByPlaceholder("alerts@example.com, finance@example.com").fill("ops@example.com");
  await page.getByRole("button", { name: "Save email alerts" }).click();
  await expect(page.getByText("Email alerts saved.")).toBeVisible();
  await send.click();
  await expect(page.getByText("Slack: not set up.")).toBeVisible();
  await expect(page.getByText(/^Email: (sent|not delivered)/)).toBeVisible();

  await page.goto("/settings");
  const log = page.getByRole("region", { name: "Activity log" });
  await expect(log.getByText("Sent a test alert")).toBeVisible({ timeout: 45_000 });
  await expect(log.getByText("Set up email alerts")).toBeVisible();
  await expect(log.getByText(email).first()).toBeVisible();
});
