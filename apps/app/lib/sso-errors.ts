/**
 * Fixed messages for the ?error= codes Google sign-in returns to /login.
 * Never echoes its input. No Next.js imports: runs under plain Node for tests.
 */
const SSO_ERROR_MESSAGES = new Map<string, string>([
  ["oauth_failed", "Google sign-in failed. Please try again."],
  ["oauth_cancelled", "Google sign-in was cancelled. You can try again, or sign in with your password."],
  ["domain_not_allowed", "Your email domain is not permitted for this organization."],
  ["email_not_verified", "Your Google account's email isn't verified. Verify it with Google, then try again."],
  [
    "sso_account_not_linked",
    "This Google account isn't linked to a Heliox user for this team. Sign in with your password, or ask your administrator for access.",
  ],
  ["sso_team_access_denied", "This Google account doesn't have access to this team. Ask your administrator for access."],
  [
    "sso_multi_team_unsupported",
    "Google sign-in isn't available yet for accounts in more than one team. Sign in with your password instead.",
  ],
  ["sso_identity_conflict", "We couldn't confirm this Google account. Contact your administrator."],
  ["account_disabled", "This account is disabled. Contact your administrator."],
]);

export const GOOGLE_START_FAILED_MESSAGE = "We couldn't start Google sign-in. Check your Team ID and try again.";

/** A fixed message for a known Google sign-in code, or null. */
export function ssoErrorMessage(code: string | null): string | null {
  return code ? (SSO_ERROR_MESSAGES.get(code) ?? null) : null;
}

/**
 * Fixed messages for linking a Google account from settings: the ?google= codes the callback
 * returns to /settings, and the reasons the link status gives.
 */
const GOOGLE_LINK_MESSAGES = new Map<string, string>([
  ["linked", "Your Google account is linked. You can use it the next time you sign in."],
  ["already_linked", "You already have a linked Google account. Unlink it first to use another one."],
  ["oauth_failed", "We couldn't link your Google account. Please try again."],
  ["oauth_cancelled", "Linking was cancelled. Nothing changed."],
  ["domain_not_allowed", "Your team doesn't allow Google accounts from that email domain."],
  ["email_not_verified", "That Google account's email isn't verified. Verify it with Google, then try again."],
  ["sso_identity_conflict", "That Google account is already linked to another Heliox user."],
  ["sso_not_enabled", "Your team hasn't turned on Google sign-in. A team owner or admin can do that under Authentication."],
  ["sso_team_access_denied", "Your team membership changed or is missing. Reload the page and try again."],
  ["sso_multi_team_unsupported", "Google sign-in isn't available yet for people in more than one team."],
  ["account_disabled", "This account is disabled. Contact your administrator."],
  ["session_changed", "You were signed out, or someone else signed in, before linking finished. Nothing changed."],
  ["not_configured", "Google sign-in isn't set up on this Heliox server."],
]);

/** A fixed message for a known linking code, or null. */
export function googleLinkMessage(code: string | null): string | null {
  return code ? (GOOGLE_LINK_MESSAGES.get(code) ?? null) : null;
}
