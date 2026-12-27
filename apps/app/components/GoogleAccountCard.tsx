"use client";

import { useCallback, useEffect, useState } from "react";
import { fetchApi, fetchJson } from "@/lib/api";
import { googleLinkMessage } from "@/lib/sso-errors";

interface LinkStatus {
  linked: boolean;
  google_email: string | null;
  can_link: boolean;
  reason: string | null;
}

const GENERIC_ERROR = "Something went wrong. Please try again.";

/** The ?google= code Google sent the person back with, if any. */
const googleReturnCode = () =>
  typeof window === "undefined" ? null : new URLSearchParams(window.location.search).get("google");
const googleReturnText = () => googleLinkMessage(googleReturnCode()) ?? GENERIC_ERROR;

/** Lets the signed-in user add or remove Google as a way to sign in. */
export function GoogleAccountCard() {
  const [status, setStatus] = useState<LinkStatus | null>(null);
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  // Google returns here with ?google=<code>; its text shows once (the code is dropped from the address below)
  const [notice, setNotice] = useState<string | null>(() => (googleReturnCode() === "linked" ? googleReturnText() : null));
  const [error, setError] = useState<string | null>(() => {
    const code = googleReturnCode();
    return code && code !== "linked" ? googleReturnText() : null;
  });

  const load = useCallback(
    () => fetchJson<LinkStatus>("/api/v1/auth/google/link").then(setStatus, () => setError("Couldn't load your sign-in methods.")),
    []
  );

  useEffect(() => {
    load();
    const url = new URL(window.location.href);
    if (!url.searchParams.has("google")) return;
    url.searchParams.delete("google");
    window.history.replaceState(null, "", url.pathname + url.search);
  }, [load]);

  const link = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const response = await fetchApi("/api/v1/auth/google/link/start", {
        method: "POST",
        body: JSON.stringify({ password }),
      });
      const body = await response.json().catch(() => ({}));
      if (response.ok && typeof body.auth_url === "string") {
        window.location.assign(body.auth_url);
        return; // stay busy until the browser leaves
      }
      // API errors carry their text in `message`, and a code when there is a fixed text for it here
      setError(googleLinkMessage(body.code) ?? (typeof body.message === "string" ? body.message : GENERIC_ERROR));
    } catch {
      setError(GENERIC_ERROR);
    }
    setPassword("");
    setBusy(false);
  };

  const unlink = async () => {
    if (!window.confirm("Unlink your Google account? You'll sign in with your password from now on.")) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const response = await fetchApi("/api/v1/auth/google/link", { method: "DELETE" });
      if (response.ok) setNotice("Your Google account is unlinked.");
      else setError(GENERIC_ERROR);
    } catch {
      setError(GENERIC_ERROR);
    }
    await load();
    setBusy(false);
  };

  return (
    <section data-testid="google-account" className="bg-white border border-slate-200 rounded-2xl p-6 shadow-sm">
      <h2 className="text-lg font-semibold text-gray-900">Your Google account</h2>
      <p className="text-sm text-gray-500 mt-1">Link it to sign in with Google as well as your password.</p>

      <div aria-live="polite" className="text-sm">
        {notice && <p className="mt-3 text-green-700">{notice}</p>}
        {error && (
          <p role="alert" className="mt-3 text-red-600">
            {error}
          </p>
        )}
      </div>

      {status?.linked && (
        <div className="mt-4 flex flex-wrap items-center justify-between gap-3 text-sm text-gray-700">
          <span>
            Linked to <strong>{status.google_email}</strong>
          </span>
          <button onClick={unlink} disabled={busy} className="text-red-600 hover:text-red-700 disabled:opacity-50">
            Unlink
          </button>
        </div>
      )}

      {status && !status.linked && !status.can_link && (
        <p className="mt-4 text-sm text-gray-700">{googleLinkMessage(status.reason) ?? GENERIC_ERROR}</p>
      )}

      {status?.can_link && (
        <form onSubmit={link} className="mt-4 flex flex-wrap items-end gap-2">
          <label className="text-sm text-gray-700">
            Confirm your Heliox password
            <input
              type="password"
              required
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="mt-1 block border border-gray-300 rounded-md px-3 py-2 text-sm"
            />
          </label>
          <button
            type="submit"
            disabled={busy}
            className="px-4 py-2 bg-brand-600 text-white rounded-md text-sm disabled:opacity-50"
          >
            Link Google account
          </button>
        </form>
      )}
    </section>
  );
}
