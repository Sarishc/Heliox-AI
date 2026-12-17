import { test, expect } from "@playwright/test";

/**
 * HLX-113: every page while the API answers 500. A page names each part that failed once, with a way to
 * try again; it doesn't ask again and again, and it never looks like an empty account. Needs the real API to
 * sign up (see golden-path.spec.ts).
 */
const PAGES = [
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
/** What the page frame asks for itself. Without these a page never gets to its own requests. */
const FRAME = ["/api/v1/me", "/api/v1/onboarding/status"];
const MAX_PER_ADDRESS = 6; // three attempts, twice in development where React runs effects twice

test("every page says once that loading failed, and stops asking", async ({ page }) => {
  test.setTimeout(400_000);
  await page.goto("/signup");
  await page.getByLabel("Full name").fill("Unlucky Person");
  await page.getByLabel("Work email").fill(`failing-${Date.now()}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill("FailingApi123!");
  await page.getByLabel("Confirm password").fill("FailingApi123!");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/onboarding/, { timeout: 60_000 });

  let asked: string[] = [];
  await page.route("**/api/v1/**", async (route) => {
    const { pathname } = new URL(route.request().url());
    if (FRAME.includes(pathname) || pathname.startsWith("/api/v1/auth/")) return route.continue();
    asked.push(`${pathname}`);
    await route.fulfill({
      status: 500,
      contentType: "application/json",
      body: JSON.stringify({ error: "internal_error", message: "Something went wrong", request_id: "req-1" }),
    });
  });
  const crashes: string[] = [];
  page.on("pageerror", (e) => crashes.push(e.message));

  for (const path of PAGES) {
    await test.step(path, async () => {
      asked = [];
      await page.goto(path);
      const problems: string[] = [];
      const alert = page.getByRole("main").getByRole("alert");
      await alert.first().waitFor({ timeout: 20_000 }).catch(() => problems.push("no error shown"));
      await page.waitForTimeout(3_000);
      const before = asked.length;
      await page.waitForTimeout(5_000);
      if (asked.length !== before) problems.push(`still asking: ${asked.slice(before).join(", ")}`);
      const counts = new Map<string, number>();
      for (const address of asked) counts.set(address, (counts.get(address) ?? 0) + 1);
      for (const [address, times] of counts) if (times > MAX_PER_ADDRESS) problems.push(`${times} × ${address}`);
      const errors = await alert.allInnerTexts();
      if (new Set(errors).size !== errors.length) problems.push(`the same error twice: ${errors.join(" / ")}`);
      for (const error of errors) {
        if (!/couldn.t be loaded/.test(error) || !error.includes("Try again")) problems.push(`unclear: ${error}`);
      }
      const text = await page.getByRole("main").innerText().catch(() => "");
      if (/no cost data yet|no .* yet\b|no pending|not set\b|coming soon|undefined|NaN|\[object/i.test(text)) problems.push("looks like an empty account");
      if (/\bloading/i.test(text)) problems.push("still loading");
      if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/fail${path.replace(/\//g, "_")}.png` });
      if (path === "/settings/authentication" && (await page.getByRole("main").getByRole("textbox").count()))
        problems.push("a blank form that could be saved over the real settings");
      if (crashes.length) problems.push(`crashed: ${crashes.splice(0).join("; ")}`);
      expect.soft(problems, path).toEqual([]);
    });
  }

  await test.step("trying again works once the API is back", async () => {
    await page.goto("/budgets");
    const alert = page.getByRole("main").getByRole("alert");
    await expect(alert).toBeVisible({ timeout: 20_000 });
    await page.unroute("**/api/v1/**");
    await alert.getByRole("button", { name: "Try again" }).click();
    await expect(page.getByText("No budgets configured yet")).toBeVisible({ timeout: 20_000 });
    await expect(alert).toHaveCount(0);
  });
});
