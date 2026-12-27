"use client";

import { useCallback, useEffect, useState } from "react";
import { useDashboardFilters } from "@/components/DashboardFiltersContext";
import { EnterpriseLayout } from "@/components/layout/EnterpriseLayout";
import { ReservationForm, type NewReservation } from "@/components/reservations/ReservationForm";
import { ReservationList } from "@/components/reservations/ReservationList";
import { KPI, KPIGrid } from "@/components/ui/KPI";
import { LoadError } from "@/components/ui/LoadError";
import { PageHeader } from "@/components/ui/PageHeader";
import { useToast } from "@/components/ui/Toast";
import { fetchJson } from "@/lib/api";
import { dayLabel, usd } from "@/lib/overview";
import { endsSoon, endText, SOON, type Reservation, type Reservations } from "@/lib/reservations";

const reasonOf = (err: unknown) => (err instanceof Error ? err.message : "Try again in a moment.");

function ReservationsContent() {
  const { startDate, endDate } = useDashboardFilters();
  const { showSuccess, showError } = useToast();
  const [found, setFound] = useState<Reservations | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [version, setVersion] = useState(0);
  const reload = useCallback(() => setVersion((v) => v + 1), []);

  useEffect(() => {
    let cancelled = false;
    fetchJson<Reservations>(`/api/v1/reservations?${new URLSearchParams({ start_date: startDate, end_date: endDate })}`)
      .then((result) => { if (!cancelled) { setFound(result); setError(null); } })
      .catch((err) => { if (!cancelled) setError(reasonOf(err)); });
    return () => { cancelled = true; };
  }, [startDate, endDate, version]);

  const act = async (work: () => Promise<unknown>, done: string) => {
    setBusy(true);
    try {
      await work();
      showSuccess(done);
      reload();
      return true;
    } catch (err) {
      showError("That didn't work", reasonOf(err));
      return false;
    } finally {
      setBusy(false);
    }
  };
  const add = (wanted: NewReservation) =>
    act(() => fetchJson("/api/v1/reservations", { method: "POST", body: JSON.stringify(wanted) }), `Added ${wanted.name}`);
  const remove = async (r: Reservation) => {
    await act(() => fetchJson(`/api/v1/reservations/${r.id}`, { method: "DELETE" }), `Removed ${r.name}`);
  };

  const all = found?.reservations ?? [];
  const soon = all.filter(endsSoon).sort((a, b) => (a.days_left ?? 0) - (b.days_left ?? 0));
  const loading = !found && !error;
  const period = found ? `${dayLabel(found.start_date)} to ${dayLabel(found.end_date)}` : undefined;
  const share = (part: number) => (found && found.paid_usd ? `${Math.round((part / found.paid_usd) * 100)}% of what you paid` : undefined);

  return (
    <div className="space-y-3">
      <PageHeader title="Reservations" description="GPUs you paid for in advance, and how much of them does any work." />
      {error && <LoadError what="Reservations" reason={error} onRetry={reload} />}
      {!error && (loading || all.length > 0) && (
        <KPIGrid columns={4}>
          <KPI label="Paid in advance" metric="reservedPaid" loading={loading} value={usd(found?.paid_usd ?? 0)} changeLabel={period} />
          <KPI label="Never used" metric="reservedUnused" loading={loading} value={usd(found?.unused_usd ?? 0)} changeLabel={share(found?.unused_usd ?? 0)} />
          <KPI label="On but idle" metric="reservedIdle" loading={loading} value={usd(found?.idle_usd ?? 0)} changeLabel={share(found?.idle_usd ?? 0)} />
          <KPI label="Ending soon" metric="reservedEnding" loading={loading} value={soon.length} changeLabel={soon[0] ? `${soon[0].name}: ${endText(soon[0]).toLowerCase()}` : `None in the next ${SOON} days`} />
        </KPIGrid>
      )}
      {all.length > 0 && <ReservationList reservations={all} canManage={found?.can_manage ?? false} busy={busy} onRemove={remove} />}
      {found && all.length === 0 && (
        <section className="panel border border-border bg-card p-5">
          <h2 className="text-base font-medium text-foreground">No reservations yet</h2>
          <p className="mt-1 max-w-3xl text-[13px] text-muted-foreground">Add the GPUs you prepaid, and Heliox shows how much of them is used, warns you when they sit unused, and reminds you before they end.</p>
        </section>
      )}
      {found?.can_manage && <ReservationForm saving={busy} onAdd={add} />}
    </div>
  );
}

export default function ReservationsPage() {
  return <EnterpriseLayout><ReservationsContent /></EnterpriseLayout>;
}
