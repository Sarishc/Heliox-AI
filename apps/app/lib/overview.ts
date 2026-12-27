/** The arithmetic and names behind the overview, apart from the page so they can be tested. */

export interface GpuDay {
  date: string;
  gpu_type: string;
  cost_usd: number;
}
export interface ForecastPoint {
  date: string;
  value: number;
  lower_bound: number;
  upper_bound: number;
}
export interface SpendForecast {
  historical: { date: string; value: number }[];
  forecast: ForecastPoint[];
}
export interface Series {
  key: string;
  label: string;
  color: string;
  total: number;
}
export interface TimelineDay {
  date: string;
  total: number;
  costs: Record<string, number>;
  forecast: number | null;
  range: [number, number] | null;
}

export const OTHER = "other";
const MAX_SERIES = 4;

/** A GPU keeps its colour whatever else is on the chart. Others take the first free one. */
const HOME_SLOT: Record<string, number> = { h100: 1, a100: 2, l4: 3, h200: 4, t4: 5 };

const NAMES: Record<string, string> = {
  aws: "AWS",
  gcp: "Google Cloud",
  azure: "Azure",
  nebius: "Nebius",
  coreweave: "CoreWeave",
  compute: "Other compute",
  ec2: "Other EC2",
  sagemaker: "Other SageMaker",
  "compute-engine": "Other Compute Engine",
  "vertex-ai": "Other Vertex AI",
  gke: "Other GKE",
  azure_vm: "Other Azure VMs",
  azure_ml: "Other Azure ML",
  azure_aks: "Other AKS",
  azure_batch: "Other Azure Batch",
  azure_other: "Other Azure",
  [OTHER]: "Everything else",
};
export const nameOf = (id: string) => NAMES[id.toLowerCase()] ?? id.toUpperCase();

export const usd = (value: number, digits = 0) =>
  value.toLocaleString("en-US", {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });

/** For axes: $1.5k rather than two ticks that both read $2k. */
export const usdShort = (value: number) =>
  `$${value.toLocaleString("en-US", { notation: "compact", maximumFractionDigits: 1 }).toLowerCase().replace("m", "M")}`;

/** Calendar days, read in UTC: a bill's day must not move with the reader's time zone. */
export const dayLabel = (date: string, weekday = false) =>
  new Date(`${date.slice(0, 10)}T00:00:00Z`).toLocaleDateString("en-US", {
    ...(weekday ? { weekday: "short" as const } : {}),
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });

const DAY_MS = 86_400_000;
export function daysBetween(start: string, end: string): string[] {
  const days: string[] = [];
  for (let at = Date.parse(`${start}T00:00:00Z`); at <= Date.parse(`${end}T00:00:00Z`); at += DAY_MS)
    days.push(new Date(at).toISOString().slice(0, 10));
  return days;
}

const middleOf = (values: number[]) => [...values].sort((a, b) => a - b)[Math.floor(values.length / 2)] ?? 0;

/** Days that cost at least half as much again as the middle day: the ones worth asking about. */
export function unusualDays(days: TimelineDay[]): Set<string> {
  const billed = days.filter((day) => day.forecast === null && day.total > 0);
  if (billed.length < 7) return new Set();
  const usual = middleOf(billed.map((day) => day.total));
  return new Set(billed.filter((day) => day.total >= usual * 1.5).map((day) => day.date));
}

/** The weeks of a month, Monday first; null pads the days that belong to its neighbours. */
export function weeksOf(month: string): (string | null)[][] {
  const [year, number] = month.split("-").map(Number);
  const last = new Date(Date.UTC(year, number, 0)).getUTCDate();
  const before = (new Date(Date.UTC(year, number - 1, 1)).getUTCDay() + 6) % 7;
  const cells = [
    ...Array<null>(before).fill(null),
    ...Array.from({ length: last }, (_, i) => `${month}-${String(i + 1).padStart(2, "0")}`),
  ];
  while (cells.length % 7) cells.push(null);
  return Array.from({ length: cells.length / 7 }, (_, i) => cells.slice(i * 7, i * 7 + 7));
}

export function seriesOf(rows: GpuDay[]): Series[] {
  const totals = new Map<string, number>();
  for (const row of rows) totals.set(row.gpu_type, (totals.get(row.gpu_type) ?? 0) + row.cost_usd);
  const ranked = [...totals].filter(([, total]) => total > 0).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  // One more than the limit is still shown by name: "everything else" would hide a single GPU
  const named = ranked.length > MAX_SERIES + 1 ? ranked.slice(0, MAX_SERIES) : ranked;
  const taken = new Set(named.map(([key]) => HOME_SLOT[key]).filter(Boolean));
  const free = [1, 2, 3, 4, 5].filter((slot) => !taken.has(slot));
  const series = named.map(([key, total]) => ({
    key,
    label: nameOf(key),
    color: `var(--series-${HOME_SLOT[key] ?? free.shift()})`,
    total,
  }));
  const rest = ranked.slice(named.length).reduce((sum, [, total]) => sum + total, 0);
  return rest > 0 ? [...series, { key: OTHER, label: nameOf(OTHER), color: "var(--series-other)", total: rest }] : series;
}

/**
 * Every day of the range, then the forecast. Days after the last bill are left out rather than drawn as $0,
 * and a day that is still being billed shows its forecast, not the part that has arrived.
 */
export function timelineOf(
  rows: GpuDay[],
  series: Series[],
  start: string,
  end: string,
  forecast: ForecastPoint[] = [],
): TimelineDay[] {
  const named = new Set(series.map((s) => s.key));
  const firstForecast = forecast[0]?.date.slice(0, 10);
  const billed = rows.filter((row) => row.cost_usd !== 0 && (!firstForecast || row.date < firstForecast));
  const last = billed.reduce((latest, row) => (row.date > latest ? row.date : latest), "");
  const byDay = new Map<string, TimelineDay>();
  if (last)
    for (const date of daysBetween(start, last < end ? last : end))
      byDay.set(date, { date, total: 0, costs: {}, forecast: null, range: null });
  for (const row of billed) {
    const day = byDay.get(row.date);
    if (!day) continue;
    const key = named.has(row.gpu_type) ? row.gpu_type : OTHER;
    day.costs[key] = (day.costs[key] ?? 0) + row.cost_usd;
    day.total += row.cost_usd;
  }
  const ahead = forecast.map((point) => ({
    date: point.date.slice(0, 10),
    total: 0,
    costs: {},
    forecast: point.value,
    range: [point.lower_bound, point.upper_bound] as [number, number],
  }));
  return [...byDay.values(), ...ahead];
}

/** This month's finished days plus the forecast for the rest; null when the forecast stops short of month end. */
export function expectedThisMonth(data: SpendForecast | null, today: string): number | null {
  if (!data?.forecast.length) return null;
  const month = today.slice(0, 7);
  const lastDay = new Date(Date.UTC(Number(month.slice(0, 4)), Number(month.slice(5)), 0)).toISOString().slice(0, 10);
  if (data.forecast[data.forecast.length - 1].date.slice(0, 10) < lastDay) return null;
  const inMonth = (point: { date: string }) => point.date.slice(0, 7) === month;
  const first = data.forecast[0].date.slice(0, 10);
  const spent = data.historical.filter((p) => inMonth(p) && p.date.slice(0, 10) < first);
  return [...spent, ...data.forecast.filter(inMonth)].reduce((sum, point) => sum + point.value, 0);
}

/** The presets of the time range menu. Bills count days in UTC, so "today" is today in UTC. */
export function lastDays(count: number, now = new Date()): { start: string; end: string } {
  const iso = (at: number) => new Date(at).toISOString().slice(0, 10);
  return { start: iso(now.getTime() - (count - 1) * DAY_MS), end: iso(now.getTime()) };
}

/** What a project's cost rests on: its jobs, or the GPU-hours the agent measured. */
export function projectDetail({ jobs, gpuHours }: { jobs: number; gpuHours: number }): string {
  if (jobs > 0) return `${jobs} ${jobs === 1 ? "job" : "jobs"}`;
  return `${gpuHours.toLocaleString("en-US", { maximumFractionDigits: 1 })} GPU-hours`;
}
