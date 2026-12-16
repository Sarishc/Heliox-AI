/**
 * The browser's side of a session. The server decides when one ends: after an hour without activity,
 * 12 hours after signing in, on sign-out, or when the password changes.
 */

const SIGNED_IN = "heliox_signed_in";
const RETURN_TO = "heliox_return_to";
let leaving = false;

/** This tab has shown signed-in pages, so losing the session is worth explaining. */
export function markSignedIn(): void {
  sessionStorage.setItem(SIGNED_IN, "1");
}

/** The person chose to sign out: no explanation is needed. */
export function markSignedOut(): void {
  sessionStorage.removeItem(SIGNED_IN);
}

/** Open the sign-in page. It returns here afterwards, and says why if this tab was signed in. */
export function goToLogin(): void {
  const { pathname, search } = window.location;
  // Several requests can be refused at once; only the first one knows why the person is leaving
  if (leaving || pathname === "/login" || pathname === "/signup") return;
  leaving = true;
  setTimeout(() => (leaving = false), 5_000); // the browser's Back button can bring this page back to life
  const query = new URLSearchParams({ redirect: pathname + search });
  if (sessionStorage.getItem(SIGNED_IN)) query.set("reason", "signed_out");
  markSignedOut();
  window.location.href = `/login?${query}`;
}

/** Google and SAML sign-in always come back to the dashboard, so the page to return to waits here. */
export function rememberReturnPath(path: string): void {
  if (path === "/") sessionStorage.removeItem(RETURN_TO);
  else sessionStorage.setItem(RETURN_TO, path);
}

export function takeReturnPath(): string | null {
  const path = sessionStorage.getItem(RETURN_TO);
  sessionStorage.removeItem(RETURN_TO);
  return path;
}
