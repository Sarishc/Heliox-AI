import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

test("a GPU cloud is tested, connected, and a FOCUS bill can be uploaded", async ({ page }) => {
  test.setTimeout(120_000);
  await page.goto("/signup");
  await page.getByLabel("Full name").fill("Cloud Person");
  await page.getByLabel("Work email").fill(`clouds-${Date.now()}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill("GpuClouds12345!");
  await page.getByLabel("Confirm password").fill("GpuClouds12345!");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/onboarding/, { timeout: 60_000 });

  let answer = { valid: false, message: "Enter your price per GPU-hour for H200." };
  const sent: Record<string, unknown>[] = [];
  await page.route("**/api/v1/integrations/test", (route) => route.fulfill({ json: answer }));
  await page.route("**/api/v1/integrations/connect", (route) => {
    sent.push(route.request().postDataJSON());
    return route.fulfill({ status: 201, json: {} });
  });

  await page.goto("/settings/integrations");
  await expect(page.getByRole("button", { name: "Connect Nebius" })).toBeVisible({ timeout: 45_000 });
  await page.getByRole("button", { name: "Connect CoreWeave" }).click();
  const dialog = page.getByRole("dialog");
  const test_ = dialog.getByRole("button", { name: "Test connection" });
  const connect = dialog.getByRole("button", { name: "Connect", exact: true });
  await expect(test_).toBeDisabled();
  await dialog.getByLabel("API access token").fill("token");
  await dialog.getByLabel("Your price per GPU-hour, in US dollars").fill("h100 4.25");
  await test_.click();
  await expect(dialog.getByRole("alert")).toContainText("H200");
  await expect(connect).toBeDisabled();
  await page.waitForTimeout(400); // the dialog has finished opening
  const found = await new AxeBuilder({ page }).include('[role="dialog"]').withTags(["wcag2a", "wcag2aa"]).analyze();
  expect(found.violations).toEqual([]);

  answer = { valid: true, message: "Connected." };
  await dialog.getByLabel("Your price per GPU-hour, in US dollars").fill("h100 4.25\nh200 6");
  await expect(connect).toBeDisabled(); // a change has to be tested again
  await test_.click();
  await connect.click();
  await expect(dialog).toHaveCount(0);
  expect(sent[0]).toMatchObject({ provider: "coreweave", config: { gpu_hour_prices: "h100 4.25\nh200 6" } });

  const day = new Date(Date.now() - 3 * 86_400_000).toISOString().slice(0, 10);
  await page.getByLabel("Cost CSV file").setInputFiles({
    name: "bill.csv",
    mimeType: "text/csv",
    buffer: Buffer.from(
      "ChargePeriodStart,ProviderName,ServiceCategory,ChargeCategory,SkuMeter,EffectiveCost,BillingCurrency\n" +
        `${day}T00:00:00Z,Crusoe,Compute,Usage,H100 SXM,20.5,USD\n${day}T01:00:00Z,Crusoe,Compute,Usage,H100 SXM,20.5,USD\n`
    ),
  });
  await page.getByRole("button", { name: "Upload", exact: true }).click();
  await expect(page.getByText("Imported 1 new rows")).toBeVisible();
});
