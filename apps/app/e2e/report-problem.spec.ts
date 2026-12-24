import { test, expect } from "@playwright/test";

/** HLX-115. The API answers here are made up; tests/test_problem_reports.py covers the real ones. */
const BASE_URL = process.env.PLAYWRIGHT_BASE_URL || "http://localhost:3000";

test("a problem is reported with the page and the last failed request", async ({ page }) => {
  let sent: Record<string, string> = {};
  await page.route("**/api/v1/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/me")) return route.fulfill({ json: { team_id: "t1", role: "owner" } });
    if (path.endsWith("/problems")) {
      if (route.request().method() === "GET") return route.fulfill({ json: { available: true } });
      sent = route.request().postDataJSON();
      return route.fulfill({ status: 201, json: { reference: "ref-1" } });
    }
    if (path.endsWith("/analytics/roi")) {
      return route.fulfill({ status: 400, headers: { "X-Request-ID": "failed-1" }, json: { detail: "No" } });
    }
    return route.fulfill({ json: [] });
  });

  await page.goto(`${BASE_URL}/roi`);
  await expect(page.getByText("couldn't be loaded")).toBeVisible({ timeout: 60_000 });
  await page.getByRole("button", { name: "Report a problem" }).click();
  const dialog = page.getByRole("dialog", { name: "Report a problem" });
  await dialog.getByLabel("What happened, and what did you expect?").fill("The savings page is empty");
  await dialog.getByRole("button", { name: "Send" }).click();
  await expect(dialog.getByRole("status")).toContainText("ref-1");
  expect(sent).toEqual({ message: "The savings page is empty", page: "/roi", failed_request_id: "failed-1" });
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
});
