"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { Plug, RefreshCw } from "lucide-react";
import { EnterpriseLayout } from "@/components/layout/EnterpriseLayout";
import { useDashboardFilters } from "@/components/DashboardFiltersContext";
import { LoadSampleDataButton } from "@/components/SampleData";
import { Meter, Sparkline } from "@/components/overview/FigureVisuals";
import { PaidVsUsed, type Pool } from "@/components/overview/PaidVsUsed";
import { SpendCalendar } from "@/components/overview/SpendCalendar";
import { SpendTimeline } from "@/components/overview/SpendTimeline";
import { Badge } from "@/components/ui/Badge";
import { BarList, BarListSkeleton } from "@/components/ui/BarList";
import { Button } from "@/components/ui/Button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/Card";
import { KPI, KPIGrid } from "@/components/ui/KPI";
import { LoadError } from "@/components/ui/LoadError";
import { PageHeader } from "@/components/ui/PageHeader";
import { useLoad } from "@/hooks/useLoad";
import { fetchJson } from "@/lib/api";
import { formatAsOf } from "@/lib/as-of";
import { generateDemoOverview, isDemoMode } from "@/lib/demoData";
import { OVERVIEW_METRICS } from "@/lib/metric-help";
import {
  dayLabel,
  expectedThisMonth,
  type GpuDay,
  lastDays,
  seriesOf,
  type SpendForecast,
  timelineOf,
  usd,
} from "@/lib/overview";

interface HeadlineFigure {
  label: string;
  value: number;
  format: "currency" | "number";
  change: number | null;
  changeLabel: string;
  asOf: string | null;
}
interface Resources {
  summary: { total_cost_usd: number; idle_waste_usd: number | null; utilization_percent: number | null; change_percent: number | null };
  resources: Pool[];
}
interface Project {
  id: string;
  project: string | null; // null: jobs that name no project
  cost: number;
  gpuHours: number;
  jobs: number;
}
interface Opportunity {
  id: string;
  title: string;
  severity: "high" | "medium" | "low";
  estimated_savings_usd: number;
  action_status?: string | null;
}
export interface OverviewData {
  figures: HeadlineFigure[];
  daily: GpuDay[];
  resources: Resources;
  projects: Project[];
}
interface Advice {
  recommendations: Opportunity[];
  summary?: { error?: string };
}

const FORECAST_DAYS = 14;
const SEVERITY = { high: "danger", medium: "warning", low: "default" } as const;
const more = "text-xs font-medium text-brand-600 hover:underline";

function DashboardContent() {
  const { startDate, endDate } = useDashboardFilters();
  const isDemo = isDemoMode();
  const today = lastDays(1).end;
  const range = `start_date=${startDate}&end_date=${endDate}`;
  const demo = () => generateDemoOverview(startDate, endDate);

  const overview = useLoad<OverviewData>(range, async () => {
    if (isDemo) return demo();
    const [figures, daily, resources, projects] = await Promise.all([
      fetchJson<HeadlineFigure[]>("/api/v1/costs/kpis"),
      fetchJson<GpuDay[]>(`/api/v1/costs/daily-by-gpu?${range}`),
      fetchJson<Resources>(`/api/v1/costs/resources?${range}`),
      fetchJson<Project[]>(`/api/v1/costs/top-projects?${range}`),
    ]);
    return { figures, daily, resources, projects };
  });
  const forecast = useLoad<SpendForecast>("forecast", async () =>
    isDemo ? demo().forecast : fetchJson<SpendForecast>("/api/v1/forecast/spend?horizon_days=30&allow_empty=true"),
  );
  const advice = useLoad<Opportunity[]>(range, async () => {
    if (isDemo) return demo().opportunities;
    const answer = await fetchJson<Advice>(`/api/v1/recommendations?${range}`);
    if (answer.summary?.error) throw new Error("The savings check didn't finish.");
    return answer.recommendations;
  });

  const reload = () => {
    overview.reload();
    forecast.reload();
    advice.reload();
  };

  const { data } = overview;
  const series = useMemo(() => seriesOf(data?.daily ?? []), [data]);
  const days = useMemo(
    () =>
      timelineOf(
        data?.daily ?? [],
        series,
        startDate,
        endDate,
        endDate >= today ? (forecast.data?.forecast ?? []).slice(0, FORECAST_DAYS) : [], // none for ranges that end in the past
      ),
    [data, series, startDate, endDate, today, forecast.data],
  );
  const [pointedAt, setPointedAt] = useState<string | null>(null);
  const day = days.find((d) => d.date === pointedAt) ?? days.filter((d) => d.forecast === null).at(-1) ?? null;
  // Days on which no recorded job ran on a GPU leave its cost with no project
  const unlinked = data
    ? data.resources.summary.total_cost_usd - data.projects.reduce((sum, project) => sum + project.cost, 0)
    : 0;
  const asOf = formatAsOf(data?.figures[0]?.asOf);
  const header = (
    <PageHeader
      title="Executive Overview"
      description={`GPU spend and use, ${dayLabel(startDate)} to ${dayLabel(endDate)}${asOf ? `. ${asOf}.` : "."}`}
      actions={
        <Button variant="outline" size="sm" icon={<RefreshCw className="h-3.5 w-3.5" />} onClick={reload}>
          Refresh
        </Button>
      }
    />
  );

  if (overview.error)
    return (
      <>
        {header}
        <LoadError what="Your cost overview" reason={overview.error} onRetry={reload} />
      </>
    );

  if (data && data.figures.length === 0)
    return (
      <>
        {header}
        <div className="rounded-md border border-border bg-card px-4 py-16 text-center">
          <Plug aria-hidden="true" className="mx-auto mb-4 h-8 w-8 text-muted-foreground" />
          <h2 className="text-base font-semibold text-foreground">No cost data yet</h2>
          <p className="mx-auto mb-5 mt-1 max-w-sm text-sm text-muted-foreground">
            Connect a cloud provider to see what your GPUs cost and how much of that time they sit idle.
          </p>
          <Link
            href="/settings/integrations"
            className="inline-flex rounded-full bg-brand-600 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700"
          >
            Connect cloud provider
          </Link>
          <LoadSampleDataButton />
        </div>
      </>
    );

  const loading = !data;
  const figure = (label: string) => data?.figures.find((f) => f.label === label);
  const shown = (label: string) => {
    const found = figure(label);
    return {
      label,
      metric: isDemo ? ("demo" as const) : OVERVIEW_METRICS[label],
      value: found ? (found.format === "currency" ? usd(found.value) : found.value.toLocaleString("en-US")) : "Unknown",
      change: found?.change,
      changeLabel: found?.changeLabel,
      loading,
    };
  };
  const summary = data?.resources.summary;
  const monthEnd = expectedThisMonth(forecast.data, today);
  const billed = days.filter((d) => d.forecast === null);
  const spentThisMonth = billed.filter((d) => d.date.slice(0, 7) === today.slice(0, 7)).map((d) => d.total);
  const allTime = figure("Total Spend (All Time)")?.value ?? 0;
  const monthToDate = figure("GPU Spend (MTD)")?.value ?? 0;
  const inPeriod = billed.reduce((sum, d) => sum + d.total, 0);
  // Only meaningful when the period runs up to now
  const runningTotal =
    endDate >= today && allTime >= inPeriod
      ? billed.reduce<number[]>((sums, d) => [...sums, (sums.at(-1) ?? allTime - inPeriod) + d.total], [])
      : [];
  const open = (advice.data ?? [])
    .filter((item) => !item.action_status)
    .sort((a, b) => b.estimated_savings_usd - a.estimated_savings_usd);
  const metric = (name: "expectedMonth" | "idleSpend" | "utilization") => (isDemo ? "demo" : name);

  return (
    <div className="space-y-3">
      {header}

      <KPIGrid columns={6}>
        <KPI {...shown("GPU Spend (MTD)")} visual={<Sparkline values={spentThisMonth} />} />
        <KPI
          label="Expected this month"
          metric={metric("expectedMonth")}
          value={monthEnd === null ? "Unknown" : usd(monthEnd)}
          changeLabel={
            monthEnd !== null ? "spend so far plus forecast" : forecast.error ? "the forecast couldn't be loaded" : "needs 7 days of spend"
          }
          visual={monthEnd ? <Meter percent={(monthToDate / monthEnd) * 100} /> : undefined}
          loading={loading || forecast.loading}
        />
        <KPI
          label="Paid for idle time"
          metric={metric("idleSpend")}
          value={summary?.idle_waste_usd == null ? "Unknown" : usd(summary.idle_waste_usd)}
          changeLabel={
            summary?.idle_waste_usd == null
              ? "needs the Heliox agent"
              : `${summary.total_cost_usd > 0 ? Math.round((summary.idle_waste_usd / summary.total_cost_usd) * 100) : 0}% of the period's spend`
          }
          visual={
            summary?.idle_waste_usd != null && summary.total_cost_usd > 0 ? (
              <Meter idle percent={(summary.idle_waste_usd / summary.total_cost_usd) * 100} />
            ) : undefined
          }
          loading={loading}
        />
        <KPI
          label="GPU utilization"
          metric={metric("utilization")}
          value={summary?.utilization_percent == null ? "Unknown" : `${summary.utilization_percent}%`}
          changeLabel={summary?.utilization_percent == null ? "needs the Heliox agent" : "of paid hours were busy"}
          visual={summary?.utilization_percent != null ? <Meter percent={summary.utilization_percent} /> : undefined}
          loading={loading}
        />
        <KPI
          {...shown("Active GPU Types")}
          visual={
            <div className="flex h-7 items-end gap-1 overflow-hidden">
              {series.slice(0, 3).map((s) => (
                <span key={s.key} className="truncate rounded-full bg-muted px-2 py-0.5 text-[11px] text-muted-foreground">
                  {s.label}
                </span>
              ))}
            </div>
          }
        />
        <KPI {...shown("Total Spend (All Time)")} visual={<Sparkline values={runningTotal} />} />
      </KPIGrid>

      <div className="grid grid-cols-1 gap-3 xl:grid-cols-3">
        <Card className="xl:col-span-2">
          <CardHeader>
            <CardTitle>Daily spend</CardTitle>
            <div className="mt-2 flex flex-wrap items-baseline gap-x-3 gap-y-1">
              {summary ? (
                <>
                  <span className="text-[34px] leading-10 tracking-[-0.03em] tabular-nums text-foreground">
                    {usd(summary.total_cost_usd)}
                  </span>
                  <span className="text-xs text-muted-foreground">
                    in this period
                    {summary.change_percent !== null &&
                      `, ${Math.abs(summary.change_percent)}% ${summary.change_percent < 0 ? "less" : "more"} than the period before`}
                  </span>
                </>
              ) : (
                <span aria-hidden="true" className="h-10 w-40 animate-pulse rounded-md bg-muted" />
              )}
            </div>
          </CardHeader>
          <CardContent>
            {!data ? (
              <div aria-hidden="true" className="h-[340px] animate-pulse rounded-md bg-muted" />
            ) : series.length === 0 ? (
              <p className="py-24 text-center text-sm text-muted-foreground">
                No spend between {dayLabel(startDate)} and {dayLabel(endDate)}. Choose a longer period.
              </p>
            ) : (
              <SpendTimeline days={days} series={series} day={day} onDay={setPointedAt} />
            )}
          </CardContent>
        </Card>

        <Card>
          <CardContent>
            {!data ? (
              <div aria-hidden="true" className="h-[420px] animate-pulse rounded-md bg-muted" />
            ) : days.length === 0 ? (
              <p className="py-24 text-center text-sm text-muted-foreground">Days with spend appear here.</p>
            ) : (
              <SpendCalendar days={days} day={day} onDay={setPointedAt} />
            )}
          </CardContent>
        </Card>
      </div>

      <div className="grid grid-cols-1 gap-3 lg:grid-cols-2 xl:grid-cols-3">
        <Card>
          <CardHeader>
            <CardTitle>Paid for and used</CardTitle>
            <CardDescription>Height is spend. The striped part went on idle GPUs.</CardDescription>
          </CardHeader>
          <CardContent>{data ? <PaidVsUsed pools={data.resources.resources.slice(0, 6)} /> : <BarListSkeleton />}</CardContent>
        </Card>
        <Card>
          <CardHeader>
            <div className="flex items-start justify-between gap-3">
              <div>
                <CardTitle>Where you can save</CardTitle>
                <CardDescription>Largest estimated savings</CardDescription>
              </div>
              <Link href="/optimization" className={`shrink-0 ${more}`}>
                {open.length > 5 ? `See all ${open.length}` : "See all"}
              </Link>
            </div>
          </CardHeader>
          <CardContent>
            {advice.loading ? (
              <BarListSkeleton rows={3} />
            ) : advice.error ? (
              <LoadError what="Savings opportunities" reason={advice.error} onRetry={advice.reload} />
            ) : open.length === 0 ? (
              <p className="py-10 text-center text-sm text-muted-foreground">
                {advice.data?.length ? "You have dealt with every opportunity in this period." : "Nothing to save was found in this period."}
              </p>
            ) : (
              <ul className="space-y-1">
                {open.slice(0, 5).map((item) => (
                  <li key={item.id} className="data-row flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <p className="text-[13px] font-medium text-foreground">{item.title}</p>
                      <Badge size="sm" variant={SEVERITY[item.severity]} className="mt-1.5">
                        {item.severity[0].toUpperCase() + item.severity.slice(1)}
                      </Badge>
                    </div>
                    <span className="shrink-0 rounded-md bg-muted px-2.5 py-1.5 text-sm tabular-nums text-foreground">
                      {usd(item.estimated_savings_usd)}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Top projects</CardTitle>
            <CardDescription>Spend shared between jobs by hours and GPU count</CardDescription>
          </CardHeader>
          <CardContent>
            {!data ? (
              <BarListSkeleton />
            ) : data.projects.length === 0 ? (
              <p className="py-10 text-center text-sm text-muted-foreground">
                No jobs in this period. Send jobs with a project name to see what each project costs.
              </p>
            ) : (
              <BarList
                format={(value) => usd(value)}
                items={data.projects.slice(0, 6).map((p) => ({
                  id: p.id,
                  name: p.project ?? "No project",
                  value: p.cost,
                  detail: `${p.jobs} ${p.jobs === 1 ? "job" : "jobs"}`,
                }))}
              />
            )}
            {data && data.projects.length > 0 && !isDemo && unlinked > data.resources.summary.total_cost_usd / 100 && (
              <p className="mt-4 text-xs text-muted-foreground">
                <span className="tabular-nums">{usd(unlinked)}</span> more belongs to no listed project, mostly days when no
                recorded job used the GPU.
              </p>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

export default function DashboardPage() {
  return (
    <EnterpriseLayout>
      <DashboardContent />
    </EnterpriseLayout>
  );
}
