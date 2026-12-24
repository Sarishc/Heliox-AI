"use client";

/** Tells people who haven't confirmed their email what waits for it, and sends a new link (HLX-032). */

import { useEffect, useState } from "react";
import { fetchApi, fetchJson } from "@/lib/api";
import { Button } from "@/components/ui/Button";

export function ConfirmEmailNotice() {
  const [email, setEmail] = useState<string | null>(null);
  const [state, setState] = useState<"idle" | "sending" | "sent" | "failed">("idle");

  useEffect(() => {
    let cancelled = false;
    const check = () =>
      fetchJson<{ email?: string | null; must_confirm_email?: boolean }>("/api/v1/me", { skipAuthRedirect: true })
        .then((me) => !cancelled && setEmail((me.must_confirm_email && me.email) || null))
        .catch(() => {
          // The page's own requests report auth or network problems
        });
    void check();
    window.addEventListener("focus", check); // the link opens in another tab
    return () => {
      cancelled = true;
      window.removeEventListener("focus", check);
    };
  }, []);

  if (!email) return null;

  const resend = async () => {
    setState("sending");
    const response = await fetchApi("/api/v1/auth/resend-verification", {
      method: "POST",
      body: JSON.stringify({ email }),
    }).catch(() => null);
    setState(response?.ok ? "sent" : "failed");
  };

  return (
    <section
      aria-label="Confirm your email"
      className="mb-4 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border border-border bg-card px-4 py-2 text-sm text-foreground"
    >
      <span className="min-w-0 flex-1 basis-60 break-words">
        <strong>Confirm your email.</strong> Open the link we sent to {email}. Until then you can look around, but not
        invite people, create API keys or connect cloud accounts.
      </span>
      {state === "sent" ? (
        <span role="status">A new link is on its way.</span>
      ) : (
        <Button variant="outline" size="sm" loading={state === "sending"} disabled={state === "sending"} onClick={resend}>
          Send a new link
        </Button>
      )}
      {state === "failed" && (
        <p role="alert" className="w-full">
          The link couldn&apos;t be sent. Please try again in a few minutes.
        </p>
      )}
    </section>
  );
}
