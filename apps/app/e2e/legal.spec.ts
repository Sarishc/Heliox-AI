import { expect, test } from "@playwright/test";

test("terms and privacy can be read before signing up", async ({ page }) => {
  await page.goto("/signup");
  await expect(page.getByRole("link", { name: "privacy notice" })).toHaveAttribute("href", "/privacy");
  await expect(page.getByRole("link", { name: "terms" })).toHaveAttribute("href", "/terms");

  await page.goto("/terms");
  await expect(page.getByRole("heading", { level: 1, name: "Terms of service" })).toBeVisible();
  // This build names no operator, so the page must not look like it is in force
  await expect(page.getByRole("note")).toContainText("Draft, not in force");

  await page.getByRole("navigation", { name: "Legal" }).getByRole("link", { name: "Privacy" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Privacy notice" })).toBeVisible();
  await expect(page).toHaveURL(/\/privacy$/);
});
