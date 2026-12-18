/**
 * The team the signed-in person is working in. A cookie, so that every request carries it: the proxy
 * (lib/api-proxy.ts) turns it into X-Team-Id, also for downloads and the event stream. It grants
 * nothing: the API refuses a team the person is not a member of. Without it, the API uses the team
 * they joined first.
 */
export const TEAM_COOKIE = "heliox_team";

const UUID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

/** The chosen team in a Cookie header (or document.cookie), if there is a valid one. */
export function teamFromCookies(cookies: string | null | undefined): string | null {
  const entry = cookies?.split(";").find((part) => part.trim().startsWith(`${TEAM_COOKIE}=`));
  const value = entry?.split("=")[1]?.trim() ?? "";
  return UUID.test(value) ? value : null;
}

export function chooseTeam(teamId: string) {
  const secure = window.location.protocol === "https:" ? "; Secure" : "";
  document.cookie = `${TEAM_COOKIE}=${teamId}; Path=/; Max-Age=31536000; SameSite=Lax${secure}`;
}

export function forgetTeam() {
  document.cookie = `${TEAM_COOKIE}=; Path=/; Max-Age=0; SameSite=Lax`;
}
