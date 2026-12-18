"use client";

import { useEffect, useState } from "react";
import { fetchJson } from "@/lib/api";
import { isDemoMode } from "@/lib/demoData";

type Delivery = "sent" | "failed" | "not_set_up";

const RESULT: Record<Delivery, string> = {
  sent: "sent. Check that it arrived.",
  failed: "not delivered. Check the setup, then try again.",
  not_set_up: "not set up.",
};

/** Sends one message to each channel the team has set up. Hidden from people who can't manage alerts. */
export default function TestAlertCard() {
  const [teamId, setTeamId] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [result, setResult] = useState<{ slack: Delivery; email: Delivery } | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (isDemoMode()) return;
    fetchJson<{ team_id: string; role: string }>("/api/v1/me")
      .then((me) => setTeamId(["owner", "admin"].includes(me.role) ? me.team_id : null))
      .catch(() => setTeamId(null));
  }, []);

  if (!teamId) return null;

  const send = async () => {
    setSending(true);
    setResult(null);
    setError(null);
    try {
      setResult(
        await fetchJson("/api/v1/alerts/test", { method: "POST", body: JSON.stringify({ team_id: teamId }) })
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "The test alert couldn't be sent.");
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
      <h3 className="text-lg font-semibold text-slate-900">Check that alerts arrive</h3>
      <p className="mt-2 text-sm text-slate-500">Sends one test message to each channel you set up: to your Slack channel, and by email to you.</p>
      <button
        onClick={send}
        disabled={sending}
        className="mt-4 rounded-lg border border-slate-200 px-4 py-2 text-xs font-medium text-slate-600 hover:bg-slate-50 disabled:opacity-60"
      >
        {sending ? "Sending…" : "Send test alert"}
      </button>
      <div role="status" className="mt-3 text-sm text-slate-600">
        {result && (
          <>
            <p>Slack: {RESULT[result.slack]}</p>
            <p>Email: {RESULT[result.email]}</p>
          </>
        )}
      </div>
      {error && (
        <p role="alert" className="mt-3 text-sm text-rose-600">
          {error}
        </p>
      )}
    </div>
  );
}
