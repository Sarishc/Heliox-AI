import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

/**
 * HLX-114: no serious accessibility problem on any page, for a new account and with data on the page.
 * Needs the real API to sign up (see golden-path.spec.ts).
 */
const SIGNED_OUT = ["/login", "/signup", "/forgot-password", "/reset-password?token=x", "/invite/x", "/share/x"];
const SIGNED_IN = [
  "/",
  "/alerts",
  "/analytics",
  "/billing",
  "/billing/usage",
  "/budgets",
  "/forecast",
  "/optimization",
  "/reconciliation",
  "/reports",
  "/roi",
  "/settings",
  "/settings/authentication",
  "/settings/integrations",
];

test("no serious accessibility problems on any page", async ({ page }) => {
  test.setTimeout(400_000);

  const scan = async (label: string) => {
    const { violations } = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .exclude("nextjs-portal") // the development toolbar
      .analyze();
    const serious = violations
      .filter((v) => v.impact === "serious" || v.impact === "critical")
      .flatMap((v) =>
        v.nodes.map((n) => {
          const colors = n.any[0]?.data?.contrastRatio
            ? `${n.any[0].data.fgColor} on ${n.any[0].data.bgColor} is ${n.any[0].data.contrastRatio}:1, `
            : "";
          return `${v.id}: ${colors}${n.html.slice(0, 160)}`;
        }),
      );
    expect.soft(serious, label).toEqual([]);
  };
  const setLight = (on: boolean) =>
    page.evaluate((light) => document.documentElement.classList.toggle("light", light), on);

  const check = (path: string, label = path) =>
    test.step(label, async () => {
      if (path) await page.goto(path);
      await page.waitForTimeout(3_000); // data, charts and entry animations
      await scan(label);
      await setLight(true);
      await page.waitForTimeout(500); // color transitions
      await scan(`${label}, light theme`);
      await setLight(false);
    });

  for (const path of SIGNED_OUT) await check(path);

  await page.goto("/signup");
  await page.getByLabel("Full name").fill("Ada Reader");
  await page.getByLabel("Work email").fill(`a11y-${Date.now()}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill("Accessible123!");
  await page.getByLabel("Confirm password").fill("Accessible123!");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/onboarding/, { timeout: 60_000 });
  await check("", "/onboarding");

  for (const path of SIGNED_IN) await check(path);

  await page.evaluate(() => localStorage.setItem("heliox_demo_mode", "true"));
  for (const path of SIGNED_IN) await check(path, `${path} with sample data`);
});

test("dialogs and menus work from the keyboard", async ({ page }) => {
  test.setTimeout(120_000);
  await page.goto("/signup");
  await page.getByLabel("Full name").fill("Kim Keys");
  await page.getByLabel("Work email").fill(`keys-${Date.now()}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill("Accessible123!");
  await page.getByLabel("Confirm password").fill("Accessible123!");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/onboarding/, { timeout: 60_000 });

  await page.goto("/settings/integrations");
  await expect(page.getByRole("button", { name: "Account" })).toBeVisible();
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: "Skip to content" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.locator("main")).toBeFocused();

  // Jump to a page
  const jump = page.getByRole("banner").getByRole("button", { name: /Jump to a page/ });
  await jump.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("textbox", { name: "Jump to a page" })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(jump).toBeFocused();
  await expect(page.getByRole("dialog")).toHaveCount(0);

  // A form in a dialog: focus moves in, stays in, and returns
  const opener = page.getByRole("main").getByRole("button", { name: /^Connect AWS/ });
  await opener.focus();
  await page.keyboard.press("Enter");
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByLabel("AWS Access Key ID *")).toBeVisible();
  await page.keyboard.press("Tab");
  await expect(dialog.getByRole("button", { name: "Close" })).toBeFocused();
  await page.keyboard.press("Shift+Tab");
  expect(await dialog.evaluate((el) => el !== document.activeElement && el.contains(document.activeElement))).toBe(true);
  const { violations } = await new AxeBuilder({ page }).include("[role=dialog]").analyze();
  expect(violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(opener).toBeFocused();

  // The theme stays as chosen
  await page.getByRole("button", { name: "Use the light theme" }).click();
  await page.reload();
  await expect(page.locator("html")).toHaveClass(/light/);
  await expect(page.getByRole("button", { name: "Use the dark theme" })).toBeVisible();
});
