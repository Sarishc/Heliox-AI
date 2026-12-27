"use client";

import { useCallback, useEffect, useState } from "react";
import { EnterpriseLayout } from "@/components/layout/EnterpriseLayout";
import { useDashboardFilters } from "@/components/DashboardFiltersContext";
import { CustomerList } from "@/components/margins/CustomerList";
import { MarginInputs } from "@/components/margins/MarginInputs";
import { KPI, KPIGrid } from "@/components/ui/KPI";
import { LoadError } from "@/components/ui/LoadError";
import { PageHeader } from "@/components/ui/PageHeader";
import { fetchJson } from "@/lib/api";
import type { MarginReport } from "@/lib/margins";
import { dayLabel, usd } from "@/lib/overview";

const EXAMPLE = `curl -X POST "$HELIOX_URL/api/v1/inference/spans" \\
  -H "X-API-Key: $HELIOX_API_KEY" -H "Content-Type: application/json" \\
  -d '{"spans": [{"customer_id": "acme", "model_name": "my-model", "request_id": "r-1",
       "cluster_name": "aws", "gpu_type": "a100", "duration_ms": 420,
       "input_tokens": 900, "output_tokens": 150, "started_at": "2026-12-26T12:00:00Z"}]}'`;

function HowToStart() {
  return (
    <section className="panel border border-border bg-card p-5">
      <h2 className="text-base font-medium text-foreground">Tell Heliox who each request is for</h2>
      <p className="mt-1 max-w-3xl text-[13px] text-muted-foreground">Send your AI requests with a customer_id, one by one or added up per customer and minute with request_count. Heliox shares out each day&apos;s GPU bill between them. OpenTelemetry works too: set the attribute heliox.customer_id.</p>
      <pre tabIndex={0} className="mt-4 overflow-x-auto rounded-lg border border-border bg-background p-4 text-xs leading-relaxed text-foreground"><code>{EXAMPLE}</code></pre>
    </section>
  );
}

function CustomersContent() {
  const { startDate, endDate } = useDashboardFilters();
  const [report, setReport] = useState<MarginReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const reload = useCallback(() => setVersion((v) => v + 1), []);

  useEffect(() => {
    let cancelled = false;
    fetchJson<MarginReport>(`/api/v1/margins?${new URLSearchParams({ start_date: startDate, end_date: endDate })}`)
      .then((found) => { if (!cancelled) { setReport(found); setError(null); } })
      .catch((err) => { if (!cancelled) setError(err instanceof Error ? err.message : "Try again in a moment."); });
    return () => { cancelled = true; };
  }, [startDate, endDate, version]);

  const losing = report?.customers.filter((c) => c.status === "loss") ?? [];
  const missing = report?.customers.filter((c) => c.status === "no_revenue").length ?? 0;
  const loading = !report && !error;
  const period = report ? `${dayLabel(report.start_date)} to ${dayLabel(report.end_date)}` : undefined;
  const empty = report && report.customers.length === 0 && report.untagged.requests === 0;

  return (
    <div className="space-y-3">
      <PageHeader title="Customer profit" description="What each of your customers pays, less the GPUs and AI models it takes to serve them." />
      {error && <LoadError what="Customer profit" reason={error} onRetry={reload} />}
      {!error && !empty && (
        <KPIGrid columns={4}>
          <KPI label="Revenue" metric="customerRevenue" loading={loading} value={usd(report?.revenue_usd ?? 0)} changeLabel={period} />
          <KPI label="Cost to serve" metric="costToServe" loading={loading} value={usd(report?.cost_usd ?? 0)} changeLabel={period} />
          <KPI label="Profit" metric="customerProfit" loading={loading} value={usd(report?.margin_usd ?? 0)} changeLabel={report?.margin_pct == null ? undefined : `${report.margin_pct}% of revenue`} />
          <KPI label="Losing money" metric="customersAtLoss" loading={loading} value={losing.length} changeLabel={losing.length ? `${usd(losing.reduce((sum, c) => sum - (c.margin_usd ?? 0), 0))} lost on them` : "No customer costs more than they pay"} />
        </KPIGrid>
      )}
      {report && report.customers.length > 0 && <CustomerList customers={report.customers} />}
      {report && !empty && (
        <ul className="space-y-1 px-1 text-xs text-muted-foreground">
          {missing > 0 && <li>{missing === 1 ? "1 customer has" : `${missing} customers have`} no revenue for this period. Their cost is in the total; enter what they pay below to see their profit.</li>}
          {report.untagged.requests > 0 && <li>{report.untagged.requests.toLocaleString("en-US")} requests name no customer. They cost {usd(report.untagged.cost_usd)}, which is part of the cost to serve.</li>}
          {report.other_gpu_spend_usd > 0 && <li>{usd(report.other_gpu_spend_usd)} of GPU spend served no request, such as training. It is not in these figures.</li>}
          {report.days_without_cost > 0 && <li>The GPU bill for {report.days_without_cost === 1 ? "1 day" : `${report.days_without_cost} days`} has not arrived yet, so costs will rise.</li>}
        </ul>
      )}
      {empty && <HowToStart />}
      {report && <MarginInputs onSaved={reload} />}
    </div>
  );
}

export default function CustomersPage() {
  return <EnterpriseLayout><CustomersContent /></EnterpriseLayout>;
}
