import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

/**
 * HLX-114: no serious accessibility problem on any page, for a new account and with data on the page,
 * and no page that is wider than a phone.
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
  "/settings/ingestion-errors",
  "/settings/integrations",
  "/settings/members",
  "/whats-new",
];

test("no serious accessibility problems on any page", async ({ page }) => {
  test.setTimeout(600_000);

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

  const fitsPhone = async (label: string) => {
    const size = page.viewportSize()!;
    await page.setViewportSize({ width: 375, height: 800 });
    await page.waitForTimeout(500); // charts redraw
    const tooWide = await page.evaluate(() => {
      const root = document.documentElement;
      if (root.scrollWidth <= root.clientWidth) return [];
      return [...document.querySelectorAll("body *")]
        .filter((e) => e.getBoundingClientRect().right > root.clientWidth + 1)
        .slice(0, 6)
        .map((e) => e.outerHTML.slice(0, 160));
    });
    expect.soft(tooWide, `${label}, on a phone`).toEqual([]);
    await page.setViewportSize(size);
  };

  const check = (path: string, label = path) =>
    test.step(label, async () => {
      if (path) await page.goto(path);
      await page.waitForTimeout(3_000); // data, charts and entry animations
      await scan(label);
      await setLight(true);
      await page.waitForTimeout(500); // color transitions
      await scan(`${label}, light theme`);
      await setLight(false);
      await fitsPhone(label);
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

test("hovered buttons and messages stay readable", async ({ page }) => {
  await page.goto("/login", { waitUntil: "networkidle" }); // React must be done with the page before it is replaced
  for (const light of [false, true]) {
    await page.evaluate((on) => {
      document.documentElement.classList.toggle("light", on);
      document.body.innerHTML = `<main class="bg-card">${[
        "text-blue-600 hover:bg-blue-50",
        "text-blue-600 hover:text-blue-700",
        "text-red-700 hover:bg-red-50",
        "text-red-600 hover:text-red-700",
        "text-slate-700 hover:bg-slate-50",
        "text-gray-700 hover:bg-gray-50",
        "bg-gray-100 text-gray-700 hover:bg-gray-200",
      ]
        .map((c) => `<button class="${c}">Hover me</button>`)
        .join("")}${["success", "danger", "warning", "info"]
        .map((t) => `<p class="bg-${t}-50 dark:bg-${t}-500/10 text-${t}-900 dark:text-${t}-100">${t}</p>`)
        .join("")}</main>`;
    }, light);
    for (const button of await page.getByRole("button", { name: "Hover me" }).all()) {
      await button.hover();
      await page.waitForTimeout(300);
      const { violations } = await new AxeBuilder({ page }).withRules(["color-contrast"]).analyze();
      expect.soft(violations.flatMap((v) => v.nodes.map((n) => n.html)), `light: ${light}`).toEqual([]);
    }
  }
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
  await page.waitForTimeout(500); // the dialog fades in
  const { violations } = await new AxeBuilder({ page }).include("[role=dialog]").analyze();
  expect(violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);

  // Another dialog on top: the keyboard belongs to that one, and Escape closes it alone
  await page.keyboard.press("ControlOrMeta+k");
  const palette = page.getByRole("dialog", { name: "Jump to a page" });
  await expect(palette.getByRole("textbox")).toBeFocused();
  await page.keyboard.press("Tab");
  await page.keyboard.press("Tab");
  await expect(palette.getByRole("button").nth(1)).toBeFocused();
  await expect(palette.getByRole("button").nth(1)).toHaveAttribute("aria-current", "true"); // what Enter opens
  await page.keyboard.press("Escape");
  await expect(palette).toHaveCount(0);
  await expect(dialog).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(opener).toBeFocused();

  // The theme stays as chosen
  await page.getByRole("button", { name: "Use the light theme" }).click();
  await page.addInitScript(() =>
    addEventListener("DOMContentLoaded", () => {
      (window as Window & { startedLight?: boolean }).startedLight = document.documentElement.classList.contains("light");
    }),
  );
  await page.reload();
  expect(await page.evaluate(() => (window as Window & { startedLight?: boolean }).startedLight)).toBe(true); // no dark flash
  await expect(page.getByRole("button", { name: "Use the dark theme" })).toBeVisible();
});
