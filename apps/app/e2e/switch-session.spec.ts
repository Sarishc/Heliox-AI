import { expect, test, type Page } from "@playwright/test";

/**
 * HLX-122: signed in through one team's identity provider, a person switches to another of their teams.
 * Needs the real API to sign up. The one-team session is mocked, as CI has no identity provider.
 */
const other = { id: "8c0f3a5e-0000-4000-8000-000000000002", name: "Research", needs_own_sign_in: false };
const sso = { id: "8c0f3a5e-0000-4000-8000-000000000003", name: "Security", needs_own_sign_in: true };

async function open(page: Page, answer: { status: number; json: object }) {
  await page.goto("/signup");
  await page.getByLabel("Full name").fill("Switcher");
  await page.getByLabel("Work email").fill(`switch-session-${crypto.randomUUID()}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill("SwitchSession123!");
  await page.getByLabel("Confirm password").fill("SwitchSession123!");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/onboarding/, { timeout: 60_000 });

  const asked: unknown[] = [];
  await page.route("**/api/v1/auth/switchable-teams", (route) => route.fulfill({ json: [other, sso] }));
  // The other teams' names arrive first: the menu must not show one of them as the current team
  await page.route("**/api/v1/teams/", async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 1500));
    await route.continue();
  });
  await page.route("**/api/v1/auth/switch-team", (route) => {
    asked.push(route.request().postDataJSON());
    return route.fulfill(answer);
  });
  await page.goto("/reports");
  const team = page.getByRole("combobox", { name: "Team" });
  await expect(team).toBeVisible({ timeout: 45_000 });
  await expect(team).not.toHaveValue(other.id, { timeout: 1 });
  return { team, asked };
}

const chosenTeam = async (page: Page) =>
  (await page.context().cookies()).find((cookie) => cookie.name === "heliox_team")?.value;

test("switching asks for a new session, then opens the other team", async ({ page }) => {
  test.setTimeout(120_000);
  const { team, asked } = await open(page, { status: 200, json: { team_id: other.id } });
  await expect(team.getByRole("option", { name: "Security (needs its own sign-in)" })).toBeDisabled();

  const reloaded = page.waitForEvent("load");
  await team.selectOption(other.id);
  await reloaded;
  expect(asked).toEqual([{ team_id: other.id }]);
});

test("a refused switch says why and stays in the same team", async ({ page }) => {
  test.setTimeout(120_000);
  const reason = "You are not a member of this team";
  const { team } = await open(page, { status: 403, json: { message: reason, detail: reason } });
  const before = await team.inputValue();
  await team.selectOption(other.id);
  await expect(page.getByRole("alert").filter({ hasText: reason })).toBeVisible();
  await expect(team).toHaveValue(before);
  expect(await chosenTeam(page)).toBeUndefined();
});
