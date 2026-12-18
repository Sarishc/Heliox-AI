import { expect, test, type Page } from "@playwright/test";

/** HLX-095: invite, join, change role, remove, through the pages people use. Needs the real API. */
const BASE_URL = process.env.PLAYWRIGHT_BASE_URL || "http://localhost:3000";
const run = Date.now();
const owner = `members-owner-${run}@example.com`;
const guest = `members-guest-${run}@example.com`;

const row = (page: Page, email: string) => page.getByTestId("member").filter({ hasText: email });

test("an owner invites, the invitee joins, the owner changes their role and removes them", async ({ page, browser }) => {
  test.setTimeout(180_000);
  await page.goto(`${BASE_URL}/signup`);
  await page.getByLabel("Full name").fill("Olive Owner");
  await page.getByLabel("Work email").fill(owner);
  await page.getByLabel("Password", { exact: true }).fill("MembersTest123!");
  await page.getByLabel("Confirm password").fill("MembersTest123!");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/onboarding/, { timeout: 60_000 });

  // Invite
  await page.goto(`${BASE_URL}/settings/members`);
  await expect(row(page, owner)).toContainText("(you)", { timeout: 45_000 });
  await expect(page.getByLabel(`Role of ${owner}`)).toBeDisabled();
  await expect(page.getByLabel(`Remove ${owner}`)).toHaveCount(0);
  await page.getByLabel("Email to invite").fill(guest);
  await page.getByRole("button", { name: "Create invite" }).click();
  const inviteUrl = await page.getByTestId("invite-link").innerText();
  await expect(page.getByLabel(`Revoke the invite for ${guest}`)).toBeVisible();

  // Join, as someone else
  const guestContext = await browser.newContext();
  const guestPage = await guestContext.newPage();
  await guestPage.goto(`${BASE_URL}${new URL(inviteUrl).pathname}`);
  await guestPage.getByPlaceholder(/Min 8 characters/).fill("MembersTest123!");
  await guestPage.getByRole("button", { name: "Accept invite" }).click();
  await expect(guestPage).not.toHaveURL(/\/invite\//, { timeout: 45_000 });

  // A viewer is told who can manage members, and sees none of it
  await guestPage.goto(`${BASE_URL}/settings/members`);
  await expect(guestPage.getByText("Only owners and admins can see and manage members.")).toBeVisible({ timeout: 45_000 });
  await expect(guestPage.getByTestId("member")).toHaveCount(0);

  // Change role: the new admin can manage members, but not the owner
  await page.reload();
  await page.getByLabel(`Role of ${guest}`).selectOption("admin", { timeout: 45_000 });
  await expect(page.getByText(`${guest} is now an admin.`)).toBeVisible();
  await expect(page.getByText("No one is waiting to join.")).toBeVisible();
  await guestPage.reload();
  await expect(row(guestPage, owner)).toBeVisible({ timeout: 45_000 });
  await expect(guestPage.getByLabel(`Role of ${owner}`)).toBeDisabled();
  await expect(guestPage.getByLabel(`Remove ${owner}`)).toHaveCount(0);
  await expect(guestPage.getByLabel("Role for the invite").getByRole("option", { name: "Owner" })).toHaveCount(0);

  // Remove
  await page.getByLabel(`Remove ${guest}`).click();
  await page.getByRole("button", { name: "Remove from team" }).click();
  await expect(page.getByText(`${guest} was removed from the team.`)).toBeVisible();
  await expect(row(page, guest)).toHaveCount(0);
  // That was the guest's only team, so the app now sends them to set one up
  await guestPage.goto(`${BASE_URL}/settings/members`);
  await expect(guestPage).toHaveURL(/\/onboarding/, { timeout: 45_000 });
  await guestContext.close();
});
