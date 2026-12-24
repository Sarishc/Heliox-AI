"use client";

/**
 * Forecast page: every figure comes from the forecast API (or demo data in Demo Mode).
 */

import { useState } from "react";
import { Calendar, DollarSign, Download, TrendingUp } from "lucide-react";
import { EnterpriseLayout } from "@/components/layout/EnterpriseLayout";
import { PageHeader } from "@/components/ui/PageHeader";
import { KPI, KPIGrid } from "@/components/ui/KPI";
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import ForecastCard, { type ForecastData } from "@/components/ForecastCard";
import CapacityRiskCard from "@/components/CapacityRiskCard";

const usd = (value: number) => `$${value.toLocaleString(undefined, { maximumFractionDigits: 0 })}`;

// Forecast dates are calendar days: format them in UTC, or they show a day early west of Greenwich.
const day = (value: string) =>
  new Date(value).toLocaleDateString("en-US", {
    weekday: "short",
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });

function ForecastContent() {
  const [data, setData] = useState<ForecastData | null>(null);
  const points = data?.forecast ?? [];
  const total = points.reduce((sum, point) => sum + point.value, 0);
  const peak = points.reduce<(typeof points)[number] | null>(
    (highest, point) => (highest === null || point.value > highest.value ? point : highest),
    null
  );

  const handleExport = () => {
    const rows = points.map((p) => [p.date.slice(0, 10), p.value, p.lower_bound, p.upper_bound].join(","));
    const csv = ["date,predicted_cost_usd,lower_bound_usd,upper_bound_usd", ...rows].join("\n");
    const url = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = `heliox-forecast-${points.length}-days.csv`;
    link.click();
    URL.revokeObjectURL(url);
  };

  return (
    <>
      <PageHeader
        title="Cost Forecasting"
        description="Predicted GPU spend and capacity, from your own cost and usage history"
        breadcrumbs={[{ label: "Home", href: "/" }, { label: "Forecasting" }]}
        actions={
          <Button
            variant="primary"
            size="sm"
            icon={<Download className="w-4 h-4" />}
            onClick={handleExport}
            disabled={points.length === 0}
          >
            Export CSV
          </Button>
        }
      />

      {peak && (
        <KPIGrid columns={3} className="mb-8">
          <KPI
            label={`Next ${points.length} days`}
            metric="forecastTotal"
            value={usd(total)}
            icon={<TrendingUp className="w-5 h-5" />}
          />
          <KPI
            label="Average per day"
            metric="forecastAverage"
            value={usd(total / points.length)}
            icon={<DollarSign className="w-5 h-5" />}
          />
          <KPI
            label="Highest day"
            metric="forecastPeak"
            value={usd(peak.value)}
            changeLabel={day(peak.date)}
            icon={<Calendar className="w-5 h-5" />}
          />
        </KPIGrid>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6 mb-8">
        <div className="lg:col-span-2">
          <ForecastCard onData={setData} />
        </div>
        <div>
          <CapacityRiskCard />
        </div>
      </div>

      {points.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle>Forecast Timeline</CardTitle>
            <CardDescription>Day by day for the next {points.length} days</CardDescription>
          </CardHeader>
          <CardContent>
            <div className="overflow-x-auto">
              <table className="w-full">
                <thead className="border-b border-border">
                  <tr>
                    <th className="text-left py-3 px-4 text-sm font-semibold text-foreground">Day</th>
                    <th className="text-right py-3 px-4 text-sm font-semibold text-foreground">Predicted cost</th>
                    <th className="text-right py-3 px-4 text-sm font-semibold text-foreground">95% range</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {points.map((point) => (
                    <tr key={point.date} className="hover:bg-muted/50">
                      <td className="py-3 px-4 text-sm text-foreground">{day(point.date)}</td>
                      <td className="text-right py-3 px-4 text-sm font-semibold text-foreground">
                        {usd(point.value)}
                      </td>
                      <td className="text-right py-3 px-4 text-sm text-muted-foreground">
                        {usd(point.lower_bound)} to {usd(point.upper_bound)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </CardContent>
        </Card>
      )}
    </>
  );
}

export default function ForecastPage() {
  return (
    <EnterpriseLayout>
      <ForecastContent />
    </EnterpriseLayout>
  );
}
