"use client";

import { useEffect, useState } from "react";
import { CalendarClock } from "lucide-react";
import { LoadError, reasonOf } from "@/components/ui/LoadError";
import { fetchJson } from "@/lib/api";
import { isDemoMode } from "@/lib/demoData";

interface MeResponse {
  team_id: string;
  role: string;
}

interface Schedule {
  team_id: string;
  enabled: boolean;
  weekday: number;
  hour_utc: number;
  next_send_at: string | null;
  channels_ready: boolean;
}

const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const HOURS = Array.from({ length: 24 }, (_, h) => h);

function hourLabel(h: number) {
  return `${String(h).padStart(2, "0")}:00 UTC`;
}

function whenLabel(iso: string) {
  return new Date(iso).toLocaleString(undefined, {
    weekday: "long",
    hour: "2-digit",
    minute: "2-digit",
    timeZoneName: "short",
  });
}

/** HLX-094: an owner or admin chooses the day and hour the weekly report is sent. */
export default function WeeklyReportScheduleCard() {
  const [schedule, setSchedule] = useState<Schedule | null>(null);
  const [draft, setDraft] = useState<{ enabled: boolean; weekday: number; hour_utc: number } | null>(null);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loadFailure, setLoadFailure] = useState<{ reason: string | null } | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const load = async () => {
      if (isDemoMode()) {
        setSchedule({
          team_id: "demo-team",
          enabled: true,
          weekday: 0,
          hour_utc: 9,
          next_send_at: null,
          channels_ready: true,
        });
        setDraft({ enabled: true, weekday: 0, hour_utc: 9 });
        return;
      }
      setLoadFailure(null);
      try {
        const me = await fetchJson<MeResponse>("/api/v1/me");
        if (!me.team_id) return;
        const res = await fetchJson<Schedule>(`/api/v1/alerts/weekly-report?team_id=${me.team_id}`);
        setSchedule(res);
        setDraft({ enabled: res.enabled, weekday: res.weekday, hour_utc: res.hour_utc });
      } catch (err) {
        setSchedule(null);
        setLoadFailure({ reason: reasonOf(err) });
      }
    };
    load();
  }, [attempt]);

  const save = async () => {
    if (!schedule || !draft || isDemoMode()) return;
    setSaving(true);
    setMessage(null);
    setError(null);
    try {
      const res = await fetchJson<Schedule>("/api/v1/alerts/weekly-report", {
        method: "PUT",
        body: JSON.stringify({ team_id: schedule.team_id, ...draft }),
      });
      setSchedule(res);
      setMessage(res.enabled ? "Schedule saved." : "Weekly report switched off.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to save the schedule.");
    } finally {
      setSaving(false);
    }
  };

  if (loadFailure) {
    return <LoadError what="Weekly report" reason={loadFailure.reason} onRetry={() => setAttempt((n) => n + 1)} />;
  }
  if (!schedule || !draft) return null;

  const changed =
    draft.enabled !== schedule.enabled || draft.weekday !== schedule.weekday || draft.hour_utc !== schedule.hour_utc;

  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
      <div className="flex items-center justify-between">
        <div>
          <p className="text-xs uppercase tracking-wide text-slate-500">Weekly report</p>
          <h3 className="mt-1 text-lg font-semibold text-slate-900">When it is sent</h3>
        </div>
        <div className="rounded-lg bg-slate-100 p-2 text-slate-600">
          <CalendarClock className="h-4 w-4" />
        </div>
      </div>

      <p className="mt-4 text-sm text-slate-500">
        A summary of last week&apos;s spend and savings, sent to your Slack channel and email recipients.
      </p>

      {!schedule.channels_ready && (
        <p className="mt-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
          Set up Slack or email alerts first: the report has nowhere to go yet.
        </p>
      )}

      <div className="mt-4 flex flex-col gap-3">
        <label className="flex items-center gap-2 text-sm text-slate-700">
          <input
            type="checkbox"
            checked={draft.enabled}
            onChange={(e) => setDraft({ ...draft, enabled: e.target.checked })}
          />
          Send the weekly report
        </label>
        <div className="flex flex-wrap gap-3">
          <label className="flex flex-col text-xs text-slate-500">
            Day
            <select
              value={draft.weekday}
              disabled={!draft.enabled}
              onChange={(e) => setDraft({ ...draft, weekday: Number(e.target.value) })}
              className="mt-1 rounded-lg border border-slate-200 px-3 py-2 text-sm text-slate-900"
            >
              {WEEKDAYS.map((d, i) => (
                <option key={d} value={i}>
                  {d}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col text-xs text-slate-500">
            Time
            <select
              value={draft.hour_utc}
              disabled={!draft.enabled}
              onChange={(e) => setDraft({ ...draft, hour_utc: Number(e.target.value) })}
              className="mt-1 rounded-lg border border-slate-200 px-3 py-2 text-sm text-slate-900"
            >
              {HOURS.map((h) => (
                <option key={h} value={h}>
                  {hourLabel(h)}
                </option>
              ))}
            </select>
          </label>
        </div>
        {schedule.enabled && schedule.next_send_at && !changed && (
          <p className="text-xs text-slate-500">Next report: {whenLabel(schedule.next_send_at)}</p>
        )}
        <div>
          <button
            onClick={save}
            disabled={!changed || saving}
            className="rounded-lg bg-blue-600 px-4 py-2 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-50"
          >
            {saving ? "Saving…" : "Save schedule"}
          </button>
        </div>
      </div>

      {message && <p className="mt-3 text-xs text-emerald-600">{message}</p>}
      {error && (
        <p role="alert" className="mt-3 text-xs text-rose-600">
          {error}
        </p>
      )}
    </div>
  );
}
