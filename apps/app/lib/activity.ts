/** Words for the activity log (backend: every `action=` given to record_audit_event / record_change). */
const ACTIONS: Record<string, string> = {
  team_created: "Created the team",
  team_deleted: "Deleted the team",
  team_restored: "Restored the team",
  team_exported: "Downloaded all team data",
  team_onboarded: "Finished setting up the team",
  team_budget_changed: "Changed the team budget",
  sample_data_loaded: "Loaded sample data",
  sample_data_removed: "Removed the sample data",
  member_added: "Added a member",
  member_role_changed: "Changed a member's role",
  member_removed: "Removed a member",
  account_disabled: "Heliox disabled a member's account",
  account_enabled: "Heliox enabled a member's account again",
  invite_created: "Invited someone",
  invite_accepted: "Accepted an invite",
  invite_revoked: "Withdrew an invite",
  api_key_created: "Created an API key",
  api_key_rotated: "Replaced an API key",
  api_key_revoked: "Revoked an API key",
  google_account_linked: "Linked a Google account",
  google_account_unlinked: "Unlinked a Google account",
  sso_settings_changed: "Changed sign-in settings",
  saml_settings_changed: "Changed SAML settings",
  saml_settings_removed: "Removed SAML settings",
  integration_added: "Connected a cost source",
  integration_removed: "Removed a cost source",
  integration_stale_alerted: "Alerted the team about a cost source that stopped updating",
  budget_created: "Created a budget",
  budget_changed: "Changed a budget",
  budget_disabled: "Turned off a budget",
  invoice_total_set: "Entered an invoice total",
  invoice_total_removed: "Removed an invoice total",
  slack_alerts_set: "Set up Slack alerts",
  slack_alerts_removed: "Removed Slack alerts",
  email_alerts_set: "Set up email alerts",
  email_alerts_disabled: "Turned off email alerts",
  alert_test_sent: "Sent a test alert",
};

const asWords = (name: string) => name.replace(/[._]/g, " ").replace(/\busd\b/, "(USD)");

/** Our own values, such as not_set_up, become words; what someone typed (a name, an address) stays as it is. */
const asValue = (value: string) => (/^[a-z]+(_[a-z]+)+$/.test(value) ? asWords(value) : value);

export function activityTitle(action: string): string {
  const words = asWords(action);
  return ACTIONS[action] ?? words.charAt(0).toUpperCase() + words.slice(1);
}

/** The recorded details a person can read: ids are left out. */
export function activityDetails(metadata: Record<string, unknown>): string {
  return Object.entries(metadata)
    .filter(([name, value]) => !/(^|_)(id|episode)$/.test(name) && value !== null && value !== "")
    .filter(([, value]) => !(Array.isArray(value) && value.length === 0))
    .map(([name, value]) => `${asWords(name)}: ${Array.isArray(value) ? value.map((v) => asValue(String(v))).join(", ") : asValue(String(value))}`)
    .join(" · ");
}
