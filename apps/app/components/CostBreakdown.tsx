"use client";

/** Where the selected period's spend went: by the models that ran, or by project. */

import { BarList, BarListSkeleton, type BarListItem } from "@/components/ui/BarList";
import { EmptyState } from "@/components/ui/EmptyState";
import { LoadError } from "@/components/ui/LoadError";
import { useLoad } from "@/hooks/useLoad";
import { fetchJson } from "@/lib/api";
import { generateDemoCostByModel, generateTopProjects, isDemoMode } from "@/lib/demoData";
import { projectDetail, usd } from "@/lib/overview";

interface ModelCost {
  model_name: string;
  total_cost_usd: number;
  job_count: number;
}
interface ProjectCost {
  id: string;
  project: string | null;
  cost: number;
  gpuHours: number;
  jobs: number;
}

const jobs = (count: number) => `${count} ${count === 1 ? "job" : "jobs"}`;

const SOURCES = {
  model: {
    what: "Model costs",
    empty: "No model costs in this period",
    load: async (start: string, end: string): Promise<BarListItem[]> => {
      const items: ModelCost[] = isDemoMode()
        ? generateDemoCostByModel()
        : await fetchJson<ModelCost[]>(`/api/v1/analytics/cost/by-model?start=${start}&end=${end}`);
      return items.map((m) => ({ id: m.model_name, name: m.model_name, value: m.total_cost_usd, detail: jobs(m.job_count) }));
    },
  },
  project: {
    what: "Project costs",
    empty: "No project costs in this period",
    load: async (start: string, end: string): Promise<BarListItem[]> => {
      const items = isDemoMode()
        ? generateTopProjects()
        : await fetchJson<ProjectCost[]>(`/api/v1/costs/top-projects?start_date=${start}&end_date=${end}`);
      return items.map((p) => ({ id: p.id, name: p.project ?? "No project", value: p.cost, detail: projectDetail(p) }));
    },
  },
};

export function CostBreakdown({ by, startDate, endDate }: { by: keyof typeof SOURCES; startDate: string; endDate: string }) {
  const source = SOURCES[by];
  const { loading, data, error, reload } = useLoad(`${by}|${startDate}|${endDate}`, () => source.load(startDate, endDate));
  if (loading) return <BarListSkeleton />;
  if (error) return <LoadError what={source.what} reason={error} onRetry={reload} />;
  const items = (data ?? []).filter((item) => item.value > 0).sort((a, b) => b.value - a.value);
  if (items.length === 0)
    return (
      <EmptyState
        title={source.empty}
        description="Send your jobs to Heliox, or choose a longer period, to see which ones the money went to."
        link={{ label: "Connect a data source", href: "/settings/integrations" }}
      />
    );
  return <BarList items={items.slice(0, 8)} format={(value) => usd(value)} />;
}
