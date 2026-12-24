"use client";

/** "Report a problem": emails support, with the page and the last failed request (HLX-115). */

import { useEffect, useId, useState } from "react";
import { createPortal } from "react-dom";
import { LifeBuoy } from "lucide-react";
import { fetchJson } from "@/lib/api";
import { lastFailedRequest } from "@/lib/last-failure";
import { Button } from "@/components/ui/Button";
import { useDialog } from "@/components/ui/useDialog";

const URL = "/api/v1/problems";

export function ReportProblem() {
  const [available, setAvailable] = useState(false);
  const [open, setOpen] = useState(false);
  const [message, setMessage] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reference, setReference] = useState<string | null>(null);
  const [failure, setFailure] = useState("");
  const dialogRef = useDialog(open, () => setOpen(false));
  const id = useId();

  useEffect(() => {
    let cancelled = false;
    fetchJson<{ available: boolean }>(URL, { skipAuthRedirect: true })
      .then((answer) => !cancelled && setAvailable(answer.available))
      .catch(() => {
        // Without an answer there is nowhere to send a report
      });
    return () => {
      cancelled = true;
    };
  }, []);

  if (!available) return null;

  const start = () => {
    setFailure(lastFailedRequest());
    setReference(null);
    setError(null);
    setOpen(true);
  };

  const send = async (event: React.FormEvent) => {
    event.preventDefault();
    setSending(true);
    setError(null);
    try {
      const body = { message, page: window.location.pathname, failed_request_id: failure };
      const sent = await fetchJson<{ reference: string }>(URL, { method: "POST", body: JSON.stringify(body) });
      setReference(sent.reference);
      setMessage("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Please try again.");
    } finally {
      setSending(false);
    }
  };

  return (
    <>
      <button
        type="button"
        onClick={start}
        className="mb-2 flex w-full items-center gap-2 rounded-sm px-2.5 py-[6px] text-left text-[12px] font-medium text-muted-foreground hover:bg-muted hover:text-foreground"
      >
        <LifeBuoy className="h-[15px] w-[15px]" aria-hidden="true" />
        Report a problem
      </button>
      {open &&
        createPortal(
          <div className="fixed inset-0 z-[60] flex items-center justify-center bg-black/50 px-4">
            <div
              ref={dialogRef}
              role="dialog"
              aria-modal="true"
              aria-labelledby={`${id}-title`}
              tabIndex={-1}
              className="w-full max-w-lg rounded-lg border border-border bg-card p-5 text-sm text-foreground outline-none"
            >
              <h2 id={`${id}-title`} className="text-lg font-semibold">
                Report a problem
              </h2>
              {reference ? (
                <>
                  <p role="status" className="mt-3 break-words">
                    Thank you. Your report was sent, and we&apos;ll reply by email. Reference: {reference}
                  </p>
                  <div className="mt-4 flex justify-end">
                    <Button onClick={() => setOpen(false)}>Close</Button>
                  </div>
                </>
              ) : (
                <form onSubmit={send}>
                  <label htmlFor={`${id}-message`} className="mt-3 block font-medium">
                    What happened, and what did you expect?
                  </label>
                  <textarea
                    id={`${id}-message`}
                    data-autofocus
                    required
                    maxLength={5000}
                    rows={5}
                    value={message}
                    onChange={(event) => setMessage(event.target.value)}
                    className="mt-2 w-full rounded-md border border-border bg-background p-2"
                  />
                  <p className="mt-2 text-xs text-muted-foreground">
                    We also receive your email address, your team, the page you are on
                    {failure ? " and the id of the last request that failed" : ""}. Please leave out passwords and keys.
                  </p>
                  {error && (
                    <p role="alert" className="mt-2">
                      {error}
                    </p>
                  )}
                  <div className="mt-4 flex justify-end gap-2">
                    <Button type="button" variant="outline" onClick={() => setOpen(false)}>
                      Cancel
                    </Button>
                    <Button type="submit" loading={sending} disabled={sending || !message.trim()}>
                      Send
                    </Button>
                  </div>
                </form>
              )}
            </div>
          </div>,
          document.body
        )}
    </>
  );
}
