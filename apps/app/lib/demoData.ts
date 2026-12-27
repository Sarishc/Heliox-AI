import { daysBetween, lastDays } from "./overview";

/**
 * DEMO MODE DATA GENERATOR
 * 
 * Generates realistic enterprise-scale mock data for investor demos
 * and product showcases. All data appears production-grade.
 */

/**
 * Top projects by GPU cost
 */
export function generateTopProjects() {
  const names = ["ml-research", "support-llm", "computer-vision", "ranking", "search", "model-serving"];
  return names.map((project, i) => ({
    id: project,
    project,
    cost: Math.round(520000 / (i + 1)),
    gpuHours: Math.round(130000 / (i + 1)),
    jobs: 60 - i * 7,
  }));
}

/**
 * Demo forecast in API response shape (for ForecastCard)
 */
export function generateDemoForecastApiResponse(horizonDays: number = 7) {
  const historicalDays = 14;
  const historical: Array<{ date: string; value: number }> = [];
  const forecast: Array<{ date: string; value: number; lower_bound: number; upper_bound: number }> = [];
  const baseSpend = 82000;

  for (let i = -historicalDays; i < 0; i++) {
    const date = new Date();
    date.setDate(date.getDate() + i);
    const d = date.toISOString().split("T")[0];
    const dayOfWeek = date.getDay();
    const weekendFactor = dayOfWeek === 0 || dayOfWeek === 6 ? 0.6 : 1.0;
    historical.push({
      date: d,
      value: Math.floor(baseSpend * weekendFactor * (0.9 + Math.random() * 0.2)),
    });
  }

  for (let i = 0; i < horizonDays; i++) {
    const date = new Date();
    date.setDate(date.getDate() + i);
    const d = date.toISOString().split("T")[0];
    const dayOfWeek = date.getDay();
    const weekendFactor = dayOfWeek === 0 || dayOfWeek === 6 ? 0.65 : 1.0;
    const val = Math.floor(baseSpend * weekendFactor * (1 + (i / horizonDays) * 0.06));
    forecast.push({
      date: d,
      value: val,
      lower_bound: Math.floor(val * 0.88),
      upper_bound: Math.floor(val * 1.14),
    });
  }

  return {
    provider: null,
    gpu_type: null,
    horizon_days: horizonDays,
    forecast_method: "moving_average",
    historical,
    forecast,
    metadata: {
      historical_data_points: historical.length,
      forecast_generated_at: new Date().toISOString(),
    },
  };
}

/**
 * Demo cost by model for CostByModelChart (API shape: model_name, total_cost_usd, job_count, runtime_share)
 */
export function generateDemoCostByModel() {
  const models = [
    { name: "A100 80GB", cost: 124000 },
    { name: "H100 SXM", cost: 98000 },
    { name: "A100 40GB", cost: 72000 },
    { name: "V100 32GB", cost: 45000 },
    { name: "A10G", cost: 32000 },
    { name: "L4", cost: 18000 },
    { name: "T4", cost: 12000 },
  ];
  const total = models.reduce((s, m) => s + m.cost, 0);
  return models.map((m) => {
    const cost = m.cost + Math.floor(Math.random() * m.cost * 0.1);
    return {
      model_name: m.name,
      total_cost_usd: cost,
      job_count: Math.floor(20 + Math.random() * 80),
      runtime_share: cost / total,
      explain: undefined,
    };
  });
}

const DEMO_POOLS = [
  { provider: "aws", gpu_type: "h100", daily: 38000, utilization_percent: 81 },
  { provider: "aws", gpu_type: "a100", daily: 27000, utilization_percent: 72 },
  { provider: "gcp", gpu_type: "a100", daily: 11000, utilization_percent: 31 },
  { provider: "gcp", gpu_type: "l4", daily: 4000, utilization_percent: 68 },
];

/** The whole overview for demo sites. The same dates always give the same figures, and they add up. */
export function generateDemoOverview(startDate: string, endDate: string) {
  const today = lastDays(1).end;
  const spendOn = (date: string, daily: number, i: number) => {
    const day = Date.parse(`${date}T00:00:00Z`) / 86_400_000;
    const weekend = [2, 3].includes(day % 7); // 1970-01-01 was a Thursday
    return Math.round(daily * (weekend ? 0.65 : 1) * (1 + 0.06 * Math.sin(day * 1.7 + i)));
  };
  const spend = (start: string, end: string) =>
    daysBetween(start, end)
      .filter((date) => date < today)
      .flatMap((date) => DEMO_POOLS.map((pool, i) => ({ date, pool, cost_usd: spendOn(date, pool.daily, i) })));
  const sum = (rows: { cost_usd: number }[]) => rows.reduce((total, row) => total + row.cost_usd, 0);

  const period = spend(startDate, endDate);
  const resources = DEMO_POOLS.map((pool) => {
    const cost_usd = sum(period.filter((row) => row.pool === pool));
    return {
      id: `${pool.provider}-${pool.gpu_type}`,
      provider: pool.provider,
      gpu_type: pool.gpu_type,
      utilization_percent: pool.utilization_percent,
      cost_usd,
      idle_waste_usd: Math.round((cost_usd * (100 - pool.utilization_percent)) / 100),
    };
  });
  const total = sum(period);
  const idle = resources.reduce((waste, pool) => waste + pool.idle_waste_usd, 0);
  const history = generateDemoForecastApiResponse(30);
  const kpi = (label: string, value: number, format: "currency" | "number", changeLabel: string) => ({
    label,
    value,
    format,
    change: null,
    changeLabel,
    asOf: null,
  });
  return {
    figures: [
      kpi("GPU Spend (MTD)", sum(spend(`${today.slice(0, 7)}-01`, today)), "currency", "this month"),
      kpi("Active GPU Types", 3, "number", "with spend this month"),
      kpi("Total Spend (All Time)", sum(spend(lastDays(365).start, today)), "currency", "since the first import"),
    ],
    daily: period.map(({ date, pool, cost_usd }) => ({ date, gpu_type: pool.gpu_type, cost_usd })),
    resources: {
      summary: {
        total_cost_usd: total,
        idle_waste_usd: idle,
        utilization_percent: total > 0 ? Math.round((1 - idle / total) * 100) : null,
        change_percent: null,
      },
      resources,
    },
    projects: generateTopProjects(),
    forecast: {
      historical: daysBetween(lastDays(60).start, today)
        .filter((date) => date < today)
        .map((date) => ({ date, value: sum(spend(date, date)) })),
      forecast: history.forecast,
    },
    opportunities: [
      { id: "demo-3", title: "Run batch preprocessing on spot capacity", severity: "medium" as const, estimated_savings_usd: 59400 },
      { id: "demo-2", title: "Move the inference cluster from A100 to A10G", severity: "high" as const, estimated_savings_usd: 41200 },
      { id: "demo-1", title: "Stop idle training-resnet-v2 job", severity: "high" as const, estimated_savings_usd: 28800 },
    ],
  };
}

export { isDemoMode, isDemoModeAvailable, setDemoMode } from "./demo-mode";
