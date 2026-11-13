"use client";

/**
 * Enterprise Analytics Page
 * Detailed cost breakdowns and insights
 */

import { useEffect, useMemo, useState } from "react";
import {
  Download,
  Filter,
  TrendingUp,
  DollarSign,
  Zap,
  Clock,
  Calendar,
} from "lucide-react";
import { EnterpriseLayout } from "@/components/layout/EnterpriseLayout";
import { PageHeader } from "@/components/ui/PageHeader";
import { KPI, KPIGrid } from "@/components/ui/KPI";
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Dropdown, DropdownItem, DropdownDivider, DropdownLabel } from "@/components/ui/Dropdown";
import { DataTable, Column } from "@/components/ui/DataTable";
import { useDashboardFilters } from "@/components/DashboardFiltersContext";
import { useToast } from "@/components/ui/Toast";
import { fetchJson } from "@/lib/api";

// Existing chart components
import CostByModelChart from "@/components/CostByModelChart";
import CostByTeamChart from "@/components/CostByTeamChart";
import UtilizationHeatmap from "@/components/UtilizationHeatmap";

/** One (provider, GPU type) row from GET /api/v1/costs/resources. */
interface ResourceRow {
  id: string;
  provider: string;
  gpu_type: string;
  cost_usd: number;
  previous_cost_usd: number;
  change_percent: number | null;
  allocated_gpu_hours: number | null;
  busy_gpu_hours: number | null;
  utilization_percent: number | null;
  idle_waste_usd: number;
  days_with_spend: number;
  days_with_agent_data: number;
}

interface ResourceBreakdown {
  start_date: string;
  end_date: string;
  summary: {
    total_cost_usd: number;
    previous_total_cost_usd: number;
    change_percent: number | null;
    cost_per_allocated_gpu_hour_usd: number | null;
    allocated_gpu_hours: number | null;
    resource_count: number;
  };
  resources: ResourceRow[];
}

type SortKey = "spend" | "usage" | "trend";

const usd = (value: number, digits = 0) =>
  value.toLocaleString("en-US", {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });

const NOT_MEASURED = "Not measured";

function toCsv(rows: ResourceRow[]): string {
  const header = [
    "provider",
    "gpu_type",
    "cost_usd",
    "previous_cost_usd",
    "change_percent",
    "allocated_gpu_hours",
    "busy_gpu_hours",
    "utilization_percent",
    "idle_waste_usd",
  ];
  const lines = rows.map((r) =>
    [
      r.provider,
      r.gpu_type,
      r.cost_usd,
      r.previous_cost_usd,
      r.change_percent ?? "",
      r.allocated_gpu_hours ?? "",
      r.busy_gpu_hours ?? "",
      r.utilization_percent ?? "",
      r.idle_waste_usd,
    ].join(",")
  );
  return [header.join(","), ...lines].join("\n");
}

function AnalyticsContent() {
  const { startDate, endDate } = useDashboardFilters();
  const { showSuccess, showError } = useToast();
  const [sortBy, setSortBy] = useState<SortKey>("spend");
  const [filterProvider, setFilterProvider] = useState("all");
  const [breakdown, setBreakdown] = useState<ResourceBreakdown | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setLoadError(null);
    fetchJson<ResourceBreakdown>(
      `/api/v1/costs/resources?start_date=${startDate}&end_date=${endDate}`
    )
      .then((data) => {
        if (!cancelled) setBreakdown(data);
      })
      .catch((err) => {
        if (cancelled) return;
        setBreakdown(null);
        setLoadError(err instanceof Error ? err.message : "Could not load analytics");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [startDate, endDate]);

  const providers = useMemo(
    () => Array.from(new Set((breakdown?.resources ?? []).map((r) => r.provider))).sort(),
    [breakdown]
  );

  const rows = useMemo(() => {
    const all = breakdown?.resources ?? [];
    const filtered = filterProvider === "all" ? all : all.filter((r) => r.provider === filterProvider);
    const value = (r: ResourceRow) =>
      sortBy === "spend"
        ? r.cost_usd
        : sortBy === "usage"
          ? (r.allocated_gpu_hours ?? -1)
          : (r.change_percent ?? -Infinity);
    return [...filtered].sort((a, b) => value(b) - value(a));
  }, [breakdown, filterProvider, sortBy]);

  const tableColumns: Column<ResourceRow>[] = [
    {
      key: "gpu_type",
      label: "GPU type",
      render: (item) => <span className="font-medium">{item.gpu_type.toUpperCase()}</span>,
    },
    {
      key: "provider",
      label: "Provider",
      render: (item) => (
        <Badge variant="default" size="sm">
          {item.provider.toUpperCase()}
        </Badge>
      ),
    },
    {
      key: "cost_usd",
      label: "Cost",
      render: (item) => <span className="font-semibold">{usd(item.cost_usd)}</span>,
    },
    {
      key: "allocated_gpu_hours",
      label: "Allocated GPU-hours",
      render: (item) =>
        item.allocated_gpu_hours === null ? (
          <span className="text-muted-foreground">{NOT_MEASURED}</span>
        ) : (
          item.allocated_gpu_hours.toLocaleString()
        ),
    },
    {
      key: "utilization_percent",
      label: "Utilization",
      render: (item) =>
        item.utilization_percent === null ? (
          <span className="text-muted-foreground">{NOT_MEASURED}</span>
        ) : (
          `${item.utilization_percent}%`
        ),
    },
    {
      key: "change_percent",
      label: "vs previous period",
      render: (item) =>
        item.change_percent === null ? (
          <span className="text-muted-foreground">New</span>
        ) : (
          <Badge variant={item.change_percent > 0 ? "danger" : "success"} size="sm">
            {item.change_percent > 0 ? "+" : ""}
            {item.change_percent}%
          </Badge>
        ),
    },
  ];

  const handleExport = () => {
    if (rows.length === 0) {
      showError("Nothing to export", "There is no cost data in the selected period.");
      return;
    }
    const url = URL.createObjectURL(new Blob([toCsv(rows)], { type: "text/csv" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = `heliox-resources-${startDate}-to-${endDate}.csv`;
    link.click();
    URL.revokeObjectURL(url);
    showSuccess("Export downloaded", `${rows.length} resources, ${startDate} to ${endDate}`);
  };

  const summary = breakdown?.summary;
  const hasData = (summary?.resource_count ?? 0) > 0;

  return (
    <>
      {/* Page Header */}
      <PageHeader
        title="Cost Analytics"
        description="Detailed breakdowns, trends, and insights across your GPU infrastructure"
        breadcrumbs={[
          { label: "Home", href: "/" },
          { label: "Analytics" },
        ]}
        actions={
          <>
            <Dropdown
              trigger={
                <Button variant="outline" size="sm" icon={<Filter className="w-4 h-4" />}>
                  Filters
                </Button>
              }
            >
              <DropdownLabel>Sort By</DropdownLabel>
              <DropdownItem onClick={() => setSortBy("spend")}>Highest Spend</DropdownItem>
              <DropdownItem onClick={() => setSortBy("usage")}>Most GPU-hours</DropdownItem>
              <DropdownItem onClick={() => setSortBy("trend")}>Largest Increase</DropdownItem>
              <DropdownDivider />
              <DropdownLabel>Provider</DropdownLabel>
              <DropdownItem onClick={() => setFilterProvider("all")}>All Providers</DropdownItem>
              {providers.map((provider) => (
                <DropdownItem key={provider} onClick={() => setFilterProvider(provider)}>
                  {provider.toUpperCase()}
                </DropdownItem>
              ))}
            </Dropdown>
            <Button
              variant="primary"
              size="sm"
              icon={<Download className="w-4 h-4" />}
              onClick={handleExport}
              disabled={!hasData}
            >
              Export CSV
            </Button>
          </>
        }
      />

      {loadError && (
        <div
          role="alert"
          className="mb-6 rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300"
        >
          Could not load analytics: {loadError}
        </div>
      )}

      {/* KPIs */}
      <KPIGrid columns={4} className="mb-8">
        <KPI
          label="Total Spend"
          value={summary ? usd(summary.total_cost_usd) : "—"}
          change={summary?.change_percent ?? undefined}
          changeLabel="vs previous period"
          loading={loading}
          icon={<DollarSign className="w-5 h-5" />}
        />
        <KPI
          label="Cost per GPU-hour"
          value={
            summary?.cost_per_allocated_gpu_hour_usd != null
              ? usd(summary.cost_per_allocated_gpu_hour_usd, 2)
              : "—"
          }
          changeLabel={
            summary?.cost_per_allocated_gpu_hour_usd != null
              ? "measured spend / allocated hours"
              : "needs agent usage data"
          }
          loading={loading}
          icon={<Zap className="w-5 h-5" />}
        />
        <KPI
          label="Allocated GPU-hours"
          value={summary?.allocated_gpu_hours != null ? summary.allocated_gpu_hours.toLocaleString() : "—"}
          changeLabel={summary?.allocated_gpu_hours != null ? "reported by the agent" : "needs agent usage data"}
          loading={loading}
          icon={<Clock className="w-5 h-5" />}
        />
        <KPI
          label="GPU Types"
          value={summary ? String(summary.resource_count) : "—"}
          changeLabel="provider and GPU type pairs with spend"
          loading={loading}
          icon={<TrendingUp className="w-5 h-5" />}
        />
      </KPIGrid>

      {/* Charts Grid */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6 mb-8">
        <Card>
          <CardHeader>
            <CardTitle>Cost by Model</CardTitle>
            <CardDescription>GPU model spend distribution</CardDescription>
          </CardHeader>
          <CardContent>
            <CostByModelChart startDate={startDate} endDate={endDate} />
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Cost by Team</CardTitle>
            <CardDescription>Team-level cost allocation</CardDescription>
          </CardHeader>
          <CardContent>
            <CostByTeamChart startDate={startDate} endDate={endDate} />
          </CardContent>
        </Card>
      </div>

      {/* Utilization Heatmap */}
      <Card className="mb-8">
        <CardHeader>
          <CardTitle>Utilization Heatmap</CardTitle>
          <CardDescription>Hour-by-hour GPU utilization patterns</CardDescription>
        </CardHeader>
        <CardContent>
          <UtilizationHeatmap />
        </CardContent>
      </Card>

      {/* Detailed Breakdown Table */}
      <Card>
        <CardHeader>
          <div className="flex items-start justify-between">
            <div>
              <CardTitle>Resource Breakdown</CardTitle>
              <CardDescription>Detailed cost analysis by resource</CardDescription>
            </div>
            <Badge variant="info" size="sm">
              <Calendar className="w-3 h-3 mr-1" />
              {startDate} to {endDate}
            </Badge>
          </div>
        </CardHeader>
        <CardContent>
          <DataTable
            data={rows}
            columns={tableColumns}
            searchPlaceholder="Search resources..."
            pageSize={10}
            emptyMessage={
              loading
                ? "Loading…"
                : "No cost data in this period. Connect a cloud provider or send cost data to see resources here."
            }
          />
        </CardContent>
      </Card>
    </>
  );
}

export default function AnalyticsPage() {
  return (
    <EnterpriseLayout>
      <AnalyticsContent />
    </EnterpriseLayout>
  );
}
