/** Address of a team's SAML metadata: on the API's own URL if one is set, otherwise on this site, which proxies /api. */
export function samlMetadataUrl(teamId: string, siteOrigin: string, apiBaseUrl?: string): string {
  const base = (apiBaseUrl || siteOrigin).replace(/\/+$/, "");
  return `${base}/api/v1/auth/saml/metadata?team_id=${encodeURIComponent(teamId)}`;
}
