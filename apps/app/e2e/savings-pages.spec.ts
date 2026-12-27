import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

/** Customer profit, auto-stop and reservations, from sample data to a team's own first entry. Needs the real API. */
async function accessible(page: Page) {
  const found = await new AxeBuilder({ page }).include("main").withTags(["wcag2a", "wcag2aa"]).analyze();
  expect(found.violations.map((v) => `${v.id}: ${v.nodes[0]?.html}`)).toEqual([]);
}

test("the savings pages work with sample data and with the team's own", async ({ page }) => {
  test.setTimeout(240_000);
  await page.goto("/signup");
  await page.getByLabel("Full name").fill("Savings Person");
  await page.getByLabel("Work email").fill(`savings-${Date.now()}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill("SavingsPages123!");
  await page.getByLabel("Confirm password").fill("SavingsPages123!");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/onboarding/, { timeout: 60_000 });
  await page.goto("/");
  await page.getByRole("button", { name: "Explore with sample data" }).click({ timeout: 45_000 });
  await expect(page.getByRole("region", { name: "Sample data" })).toBeVisible({ timeout: 45_000 });

  await page.goto("/customers");
  const loser = page.locator('[data-customer="brightline"]');
  await expect(loser).toContainText("Losing money", { timeout: 45_000 });
  await loser.getByRole("button").click();
  await expect(loser).toContainText("Your GPUs");
  await accessible(page);

  await page.goto("/auto-stop");
  await page.getByRole("button", { name: "Stop vision-notebook" }).click({ timeout: 45_000 });
  await page.getByRole("dialog").getByRole("button", { name: "Stop", exact: true }).click();
  await expect(page.getByRole("button", { name: "Stop vision-notebook" })).toHaveCount(0);
  await accessible(page);

  await page.goto("/reservations");
  const block = page.locator('[data-reservation="Training block"]');
  await expect(block).toContainText("of 12 GPUs never run", { timeout: 45_000 });
  await accessible(page);

  const form = page.getByRole("form", { name: "Add a reservation" });
  await form.getByLabel("Name").fill("My block");
  await form.getByLabel("Cloud").fill("aws");
  await form.getByLabel("GPU", { exact: true }).fill("H100");
  await form.getByLabel("Number of GPUs").fill("4");
  await form.getByLabel("Price per GPU-hour (USD)").fill("2.5");
  await form.getByLabel("First day").fill("2026-01-31");
  await form.getByLabel("Last day").fill("2026-01-01");
  await form.getByRole("button", { name: "Add reservation" }).click();
  await expect(form.getByRole("alert")).toContainText("before the first day");
  await form.getByLabel("First day").fill("2026-01-01");
  await form.getByLabel("Last day").fill("2099-01-01");
  await form.getByRole("button", { name: "Add reservation" }).click();
  await expect(page.locator('[data-reservation="My block"]')).toContainText("Nothing shows yet whether it is used");
  await expect(block).toHaveCount(0); // the team's own data replaces the sample
  await page.getByRole("button", { name: "Remove My block" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Remove" }).click();
  await expect(page.getByText("No reservations yet")).toBeVisible();
});
