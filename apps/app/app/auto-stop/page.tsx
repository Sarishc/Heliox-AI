"use client";

import { useCallback, useEffect, useState } from "react";
import { AutoStopSettings } from "@/components/auto-stop/AutoStopSettings";
import { RequestList, type Decision } from "@/components/auto-stop/RequestList";
import { EnterpriseLayout } from "@/components/layout/EnterpriseLayout";
import { KPI, KPIGrid } from "@/components/ui/KPI";
import { LoadError } from "@/components/ui/LoadError";
import { PageHeader } from "@/components/ui/PageHeader";
import { useToast } from "@/components/ui/Toast";
import { fetchJson } from "@/lib/api";
import { isInProgress, isStopped, isWaiting, stoppedRate, type AutoStop, type StopRequest } from "@/lib/auto-stop";
import { usd } from "@/lib/overview";

const DONE: Record<Decision, string> = { approve: "Stopping", decline: "Kept running", start: "Starting" };
const reasonOf = (err: unknown) => (err instanceof Error ? err.message : "Try again in a moment.");

function AutoStopContent() {
  const { showSuccess, showError } = useToast();
  const [state, setState] = useState<AutoStop | null>(null);
  const [sample, setSample] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const reload = useCallback(() => setVersion((v) => v + 1), []);

  useEffect(() => {
    let cancelled = false;
    Promise.all([fetchJson<AutoStop>("/api/v1/auto-stop"), fetchJson<{ loaded: boolean }>("/api/v1/sample-data")])
      .then(([found, data]) => { if (!cancelled) { setState(found); setSample(data.loaded); setError(null); } })
      .catch((err) => { if (!cancelled) setError(reasonOf(err)); });
    return () => { cancelled = true; };
  }, [version]);

  const requests = state?.requests ?? [];
  const moving = requests.some(isInProgress);
  useEffect(() => {
    const timer = setInterval(() => { if (!document.hidden) reload(); }, moving ? 10_000 : 60_000);
    return () => clearInterval(timer);
  }, [moving, reload]);

  const act = async (id: string, work: () => Promise<string>) => {
    setBusy(id);
    try {
      showSuccess(await work());
    } catch (err) {
      showError("That didn't work", reasonOf(err));
    } finally {
      setBusy(null);
      reload();
    }
  };
  const decide = (request: StopRequest, decision: Decision) =>
    act(request.id, async () => {
      await fetchJson(`/api/v1/auto-stop/requests/${request.id}/${decision}`, { method: "POST" });
      return `${DONE[decision]}: ${request.name}`;
    });
  const save = (settings: { enabled: boolean; idle_minutes: number }) =>
    void act("settings", async () => {
      await fetchJson("/api/v1/auto-stop/settings", { method: "PUT", body: JSON.stringify(settings) });
      return settings.enabled ? "Auto-stop is on" : "Auto-stop is off";
    });

  const waiting = requests.filter(isWaiting);
  const stopped = requests.filter(isStopped);
  const past = requests.filter((r) => !isWaiting(r) && !isStopped(r));
  const loading = !state && !error;
  const rate = stoppedRate(requests);

  return (
    <div className="space-y-3">
      <PageHeader title="Auto-stop" description="Heliox finds GPU workloads that sit idle and stops them once you say so." />
      {error && <LoadError what="Auto-stop" reason={error} onRetry={reload} />}
      {!error && (
        <KPIGrid columns={3}>
          <KPI label="Saved" metric="autoStopSaved" loading={loading} value={usd(state?.saved_usd ?? 0)} changeLabel="Last 90 days" />
          <KPI label="Not being spent now" metric="autoStopRate" loading={loading} value={usd(rate, 2)} changeLabel="An hour" />
          <KPI label="Waiting for a decision" metric="autoStopWaiting" loading={loading} value={waiting.length} changeLabel={waiting.length ? `${usd(waiting.reduce((sum, r) => sum + (r.hourly_usd ?? 0), 0), 2)} an hour while idle` : "Nothing is idle for long enough"} />
        </KPIGrid>
      )}
      {state && <RequestList waiting={waiting} stopped={stopped} past={past} canManage={state.can_manage} busy={busy} onDecide={decide} />}
      {state && <AutoStopSettings key={`${state.enabled}-${state.idle_minutes}`} state={state} sample={sample} saving={busy === "settings"} onSave={save} />}
    </div>
  );
}

export default function AutoStopPage() {
  return (
    <EnterpriseLayout>
      <AutoStopContent />
    </EnterpriseLayout>
  );
}
