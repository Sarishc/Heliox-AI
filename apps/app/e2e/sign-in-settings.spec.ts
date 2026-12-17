import { test, expect, type Page } from "@playwright/test";

/** HLX-127: Google sign-in, allowed domains and SAML are saved apart. Needs the real API to sign up. */
const saved = {
  team_id: "8c0f3a5e-0000-4000-8000-000000000001",
  sso_enabled: true,
  sso_enforce_domain: false,
  allowed_email_domains: null as string[] | null,
  google_oauth_configured: true,
  saml_configured: true,
};
const saml = { team_id: saved.team_id, idp_entity_id: "https://idp.example.com", idp_sso_url: "https://idp.example.com/sso", enabled: false, default_role: "viewer" };

async function openAs(page: Page, role: string) {
  await page.goto("/signup");
  await page.getByLabel("Full name").fill("Sign-in Person");
  await page.getByLabel("Work email").fill(`sign-in-${role}-${Date.now()}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill("SignInSettings123!");
  await page.getByLabel("Confirm password").fill("SignInSettings123!");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/onboarding/, { timeout: 60_000 });

  const sent: Record<string, unknown>[] = [];
  let samlAsked = 0;
  await page.route("**/api/v1/me", (route) => route.fulfill({ json: { team_id: saved.team_id, role, feature_flags: {} } }));
  await page.route("**/api/v1/teams/sso/saml", (route) => {
    samlAsked += 1;
    return route.fulfill({ json: saml });
  });
  await page.route("**/api/v1/teams/sso/settings", (route) => {
    if (route.request().method() === "GET") return route.fulfill({ json: saved });
    const body = route.request().postDataJSON();
    sent.push(body);
    return route.fulfill({ json: { ...saved, ...body } });
  });
  await page.goto("/settings/authentication");
  await expect(page.getByRole("heading", { name: "Allowed email domains" })).toBeVisible({ timeout: 45_000 });
  return { sent, samlAsked: () => samlAsked };
}

test("saving the domains leaves an unsaved Google change alone", async ({ page }) => {
  const { sent } = await openAs(page, "owner");
  await page.getByRole("checkbox", { name: /Let people sign in with Google/ }).uncheck();
  await page.getByRole("checkbox", { name: "Only these email domains may sign in" }).check();
  await expect(page.getByRole("button", { name: "Save domains" })).toBeDisabled();
  await expect(page.getByText("List at least one domain.")).toBeVisible();

  await page.getByLabel("Domains, separated by commas").fill("@Example.com, example.com acme.io");
  await expect(page.getByText("Only people whose email ends in @example.com or @acme.io may sign in.")).toBeVisible();
  await page.getByRole("button", { name: "Save domains" }).click();
  await expect(page.getByRole("status").filter({ hasText: "The allowed domains are saved." })).toBeVisible();
  expect(sent).toEqual([
    { sso_enabled: true, sso_enforce_domain: true, allowed_email_domains: ["example.com", "acme.io"] },
  ]);
});

test("a switched-off SAML setup is shown, and only an owner can change it", async ({ page }) => {
  await openAs(page, "admin");
  await expect(page.getByText("SAML is configured, but switched off.")).toBeVisible();
  await expect(page.getByLabel("IdP Entity ID")).toHaveValue(saml.idp_entity_id);
  await expect(page.getByLabel("IdP Entity ID")).toBeDisabled();
  await expect(page.getByRole("button", { name: "Save domains" })).toBeEnabled();
});

test("a viewer reads the settings but can't change them", async ({ page }) => {
  const { samlAsked } = await openAs(page, "viewer");
  await expect(page.getByText("Only owners and admins can change these settings.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Save domains" })).toBeDisabled();
  expect(samlAsked()).toBe(0); // the API refuses it
});
