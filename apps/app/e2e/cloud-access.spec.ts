import { test, expect } from "@playwright/test";

/** HLX-080: the form says what access to set up, and a refused test says what is missing. */
test("connecting a cloud account shows the needed access and the missing permission", async ({ page }) => {
  test.setTimeout(120_000);
  await page.goto("/signup");
  await page.getByLabel("Full name").fill("Cloud Person");
  await page.getByLabel("Work email").fill(`cloud-${Date.now()}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill("CloudAccess12345!");
  await page.getByLabel("Confirm password").fill("CloudAccess12345!");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/onboarding/, { timeout: 60_000 });

  const arn = "arn:aws:iam::123456789012:user/heliox-with-a-rather-long-name-to-see-it-wrap-on-a-phone";
  const message = `AWS accepted the key, but ${arn} needs the permission ce:GetCostAndUsage.`;
  await page.route("**/api/v1/integrations/aws/test", (route) =>
    route.fulfill({ json: { valid: false, message, details: { missing_permission: "ce:GetCostAndUsage" } } })
  );

  await page.setViewportSize({ width: 375, height: 800 });
  await page.goto("/settings/integrations");
  await page.getByRole("button", { name: /^Connect/ }).first().click({ timeout: 45_000 });
  await page.getByText("What access does Heliox need?").click();
  await expect(page.getByText("ce:GetCostAndUsage")).toBeVisible();

  await page.getByPlaceholder("AWS Production").fill("AWS");
  await page.locator('input[placeholder^="AKIA"]').fill("AKIAXXXXXXXXXXXXXXXX");
  await page.locator('input[type="password"]').first().fill("s".repeat(40));
  await page.getByRole("button", { name: /Test/ }).click();
  await expect(page.getByText(message)).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  await expect(page.getByText("SSO_OKTA")).toHaveCount(0); // not a name for customers
  const box = (await page.getByText(message).boundingBox())!;
  expect(box.x + box.width).toBeLessThanOrEqual(375); // the long name wraps
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/cloud-access.png`, fullPage: true });
});
