"use client";

/**
 * ROI / Savings Dashboard
 * Shows business value and cost optimization impact for Heliox customers.
 * All savings are estimated potential—actual savings depend on implementation.
 */

import { useEffect, useState } from "react";
import Link from "next/link";
import { Loader2 } from "lucide-react";
import { BarList } from "@/components/ui/BarList";
import { KPI, KPIGrid } from "@/components/ui/KPI";
import type { Metric } from "@/lib/metric-help";
import { dayLabel, nameOf, usd } from "@/lib/overview";
import { LoadError } from "@/components/ui/LoadError";
import { EnterpriseLayout } from "@/components/layout/EnterpriseLayout";
import { PageHeader } from "@/components/ui/PageHeader";
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/Card";
import { Badge } from "@/components/ui/Badge";
import { useDashboardFilters } from "@/components/DashboardFiltersContext";
import { fetchJson } from "@/lib/api";
import { isDemoMode } from "@/lib/demoData";

const DEMO_ROI: ROIDashboardResponse = {
  start_date: "2026-02-20",
  end_date: "2026-03-22",
  total_spend_usd: 1_620_000,
  estimated_potential_savings_usd: 291_600,
  savings_percent_of_spend: 18.0,
  savings_by_category: [
    { type: "idle_gpu", label: "Idle GPU time", estimated_savings_usd: 142_800, count: 24 },
    { type: "rightsizing", label: "Instance rightsizing", estimated_savings_usd: 89_400, count: 11 },
    { type: "spot_migration", label: "Spot migration", estimated_savings_usd: 59_400, count: 7 },
  ],
  top_recommendations: [
    { title: "Terminate idle training-resnet-v2 job", type: "idle_gpu", estimated_savings_usd: 28_800, severity: "high" },
    { title: "Downsize inference cluster (A100→A10G)", type: "rightsizing", estimated_savings_usd: 41_200, severity: "medium" },
    { title: "Migrate batch workloads to spot", type: "spot_migration", estimated_savings_usd: 59_400, severity: "medium" },
  ],
  provider_breakdown: [
    { provider: "AWS", cost_usd: 832_000, share_percent: 51.4 },
    { provider: "GCP", cost_usd: 498_000, share_percent: 30.7 },
    { provider: "Azure", cost_usd: 290_000, share_percent: 17.9 },
  ],
  anomaly_count: 3,
  recommendation_count: 18,
  disclaimer: "Estimated savings based on 30-day usage patterns. Actual savings depend on workload characteristics and implementation.",
};

interface SavingsByCategory {
  type: string;
  label: string;
  estimated_savings_usd: number;
  count: number;
}

interface TopRecommendation {
  title: string;
  type: string;
  estimated_savings_usd: number;
  severity: string;
}

interface ProviderBreakdown {
  provider: string;
  cost_usd: number;
  share_percent: number;
}

interface ROIDashboardResponse {
  start_date: string;
  end_date: string;
  total_spend_usd: number;
  estimated_potential_savings_usd: number;
  savings_percent_of_spend: number;
  savings_by_category: SavingsByCategory[];
  top_recommendations: TopRecommendation[];
  provider_breakdown: ProviderBreakdown[];
  anomaly_count: number;
  recommendation_count: number;
  disclaimer: string;
}

function ROIContent() {
  const { startDate, endDate } = useDashboardFilters();
  const [data, setData] = useState<ROIDashboardResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const load = async () => {
      setLoading(true);
      setError(null);
      if (isDemoMode()) {
        setData(DEMO_ROI);
        setLoading(false);
        return;
      }
      try {
        const res = await fetchJson<ROIDashboardResponse>(
          `/api/v1/analytics/roi?start=${startDate}&end=${endDate}&include_anomalies=true`
        );
        setData(res);
      } catch (e) {
        setError(e instanceof Error ? e.message : "Failed to load ROI data");
        setData(null);
      } finally {
        setLoading(false);
      }
    };
    load();
  }, [startDate, endDate, attempt]);

  if (loading) {
    return (
      <div className="flex items-center justify-center py-24">
        <Loader2 className="h-8 w-8 animate-spin text-heliox-primary" />
      </div>
    );
  }

  if (error || !data) {
    return <LoadError what="ROI and savings" reason={error} onRetry={() => setAttempt((n) => n + 1)} />;
  }

  const hasSavings = data.estimated_potential_savings_usd > 0;
  const hasSpend = data.total_spend_usd > 0;
  const metric = (name: Metric): Metric => (isDemoMode() ? "demo" : name);

  return (
    <>
      <PageHeader
        title="ROI and savings"
        description="What you spent, and how much of it Heliox estimates you could save"
      />

      <KPIGrid columns={4} className="mb-2">
        <KPI
          label="Total Spend"
          metric={metric("roiSpend")}
          value={usd(data.total_spend_usd)}
          changeLabel={`${dayLabel(data.start_date)} to ${dayLabel(data.end_date)}`}
        />
        <KPI
          label="Potential Savings"
          metric={metric("potentialSavings")}
          value={hasSavings ? usd(data.estimated_potential_savings_usd) : "None found"}
          changeLabel={`${data.recommendation_count} ${data.recommendation_count === 1 ? "opportunity" : "opportunities"}`}
        />
        <KPI
          label="Savings Rate"
          metric={metric("savingsRate")}
          value={hasSpend ? `${data.savings_percent_of_spend.toFixed(1)}%` : "Unknown"}
          changeLabel="of total spend"
        />
        <KPI
          label="Anomalies"
          metric={metric("anomalies")}
          value={data.anomaly_count}
          changeLabel="unusual rises on the latest day"
        />
      </KPIGrid>
      <p className="mb-4 text-xs text-muted-foreground">{data.disclaimer}</p>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        {/* Top waste categories */}
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              Savings by category
            </CardTitle>
            <CardDescription>Estimated potential savings by opportunity type</CardDescription>
          </CardHeader>
          <CardContent>
            {data.savings_by_category.length === 0 ? (
              <p className="py-8 text-center text-sm text-heliox-text-muted">
                No categorized savings yet. Ingest cost and usage data to generate recommendations.
              </p>
            ) : (
              <div className="space-y-3">
                {data.savings_by_category.map((cat) => (
                  <div
                    key={cat.type}
                    className="flex items-center justify-between border-b border-border-muted pb-3"
                  >
                    <div>
                      <p className="font-medium text-heliox-text">{cat.label}</p>
                      <p className="text-xs text-heliox-text-muted">
                        {cat.count} {cat.count === 1 ? "opportunity" : "opportunities"}
                      </p>
                    </div>
                    <span className="font-semibold tabular-nums text-foreground">
                      {usd(cat.estimated_savings_usd)}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>

        {/* Top recommendations */}
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              Top opportunities
            </CardTitle>
            <CardDescription>Highest-value recommendations</CardDescription>
          </CardHeader>
          <CardContent>
            {data.top_recommendations.length === 0 ? (
              <p className="py-8 text-center text-sm text-heliox-text-muted">
                No recommendations yet. Review the Opportunities page once data is available.
              </p>
            ) : (
              <div className="space-y-3">
                {data.top_recommendations.map((rec, i) => (
                  <div
                    key={i}
                    className="flex items-center justify-between border-b border-border-muted pb-3"
                  >
                    <div className="min-w-0 flex-1">
                      <p className="truncate font-medium text-heliox-text">{rec.title}</p>
                      <div className="mt-1 flex items-center gap-2">
                        <Badge variant="info" size="sm">
                          {rec.type.replace(/_/g, " ")}
                        </Badge>
                        <Badge
                          variant={rec.severity === "high" ? "danger" : rec.severity === "medium" ? "warning" : "default"}
                          size="sm"
                        >
                          {rec.severity}
                        </Badge>
                      </div>
                    </div>
                    <span className="ml-4 font-semibold tabular-nums text-foreground">
                      {usd(rec.estimated_savings_usd)}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>

        {/* Provider breakdown - full width or half */}
        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>Cost by provider</CardTitle>
            <CardDescription>Share of the period&apos;s spend</CardDescription>
          </CardHeader>
          <CardContent>
            {data.provider_breakdown.length === 0 ? (
              <p className="py-8 text-center text-sm text-heliox-text-muted">
                No provider data yet.{" "}
                <Link href="/settings/integrations" className="font-semibold text-brand-600 hover:underline">
                  Connect a data source
                </Link>{" "}
                to see spend by provider.
              </p>
            ) : (
              <BarList
                format={(value) => usd(value)}
                items={data.provider_breakdown.map((p) => ({
                  id: p.provider,
                  name: nameOf(p.provider),
                  value: p.cost_usd,
                  detail: `${p.share_percent.toFixed(1)}%`,
                }))}
              />
            )}
          </CardContent>
        </Card>
      </div>
    </>
  );
}

export default function ROIPage() {
  return (
    <EnterpriseLayout>
      <ROIContent />
    </EnterpriseLayout>
  );
}
