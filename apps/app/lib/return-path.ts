/** The page to open after sign-in: `path` if it is a page on this site, otherwise the dashboard. */
export function safeReturnPath(path: string | null | undefined, origin: string): string {
  if (!path?.startsWith("/")) return "/";
  try {
    const url = new URL(path, origin);
    if (url.origin !== origin) return "/";
    // "/.//host" resolves to the path "//host", which the browser would read as another site
    return url.pathname.replace(/^\/+/, "/") + url.search + url.hash;
  } catch {
    return "/";
  }
}
