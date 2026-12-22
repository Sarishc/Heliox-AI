"use client";

import { MetricHelp } from "@/components/ui/MetricHelp";
import { useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  CheckCircle,
  Download,
  Filter,
  Loader2,
  RefreshCcw,
  ShieldAlert,
  ThumbsDown,
  ThumbsUp,
  TrendingDown,
} from "lucide-react";
import { LoadError } from "@/components/ui/LoadError";
import { fetchJson } from "@/lib/api";
import { isDemoMode } from "@/lib/demo-mode";
import { EmptyState } from "@/components/ui/EmptyState";
import { useDashboardFilters } from "@/components/DashboardFiltersContext";

type Severity = "high" | "medium" | "low";

interface RecommendationEvidence {
  date_range?: { start_date: string; end_date: string };
  job_id?: string;
  job_runtime_hours?: number;
  job_start_time?: string;
  job_end_time?: string;
  total_cost_usd?: number;
  expected_usage_hours?: number;
  actual_usage_hours?: number;
  waste_percentage?: number;
  gpu_type?: string;
  provider?: string;
  team_name?: string;
  model_name?: string;
  metadata?: Record<string, unknown>;
}

interface Recommendation {
  id: string;
  type: string;
  title: string;
  description: string;
  severity: Severity;
  estimated_savings_usd: number;
  evidence: RecommendationEvidence;
  // HLX-088: how the number was reached and what to do
  window_days?: number;
  estimated_monthly_savings_usd?: number;
  confidence?: "high" | "medium" | "low";
  confidence_reason?: string;
  savings_basis?: string;
  action_steps?: string[];
  created_at?: string;
  action_status?: "applied" | "dismissed" | null;
}

interface RecommendationResponse {
  recommendations: Recommendation[];
  summary: {
    total?: number;
    by_severity?: Record<string, number>;
    by_type?: Record<string, number>;
    error?: string;
  };
  date_range: { start_date: string; end_date: string };
  total_estimated_savings_usd: number;
  total_estimated_monthly_savings_usd?: number;
}

const confidenceStyles: Record<"high" | "medium" | "low", string> = {
  high: "border-emerald-200 bg-emerald-50 text-emerald-700",
  medium: "border-amber-200 bg-amber-50 text-amber-700",
  low: "border-gray-200 bg-gray-50 text-gray-600",
};

const severityStyles: Record<
  Severity,
  { badge: string; pill: string; label: string; icon: string }
> = {
  high: {
    badge: "bg-red-100 text-red-800 border-red-200",
    pill: "bg-red-50 text-red-700 border-red-200",
    label: "High",
    icon: "🔴",
  },
  medium: {
    badge: "bg-amber-100 text-amber-800 border-amber-200",
    pill: "bg-amber-50 text-amber-700 border-amber-200",
    label: "Medium",
    icon: "🟡",
  },
  low: {
    badge: "bg-blue-100 text-blue-800 border-blue-200",
    pill: "bg-blue-50 text-blue-700 border-blue-200",
    label: "Low",
    icon: "🔵",
  },
};

/** Sample data for demo sites (see lib/demo-mode.ts). */
const DEMO_RECOMMENDATIONS: Recommendation[] = [
  { id: "demo-1", type: "idle_gpu", title: "Stop idle training-resnet-v2 job", description: "The job has used no GPU time for 2.4 hours on a V100.", severity: "high", estimated_savings_usd: 28800, evidence: { provider: "aws", gpu_type: "v100" }, confidence: "high" },
  { id: "demo-2", type: "oversized_gpu", title: "Move the inference cluster from A100 to A10G", description: "The workload uses under 40% of the A100's memory.", severity: "high", estimated_savings_usd: 41200, evidence: { provider: "aws", gpu_type: "a100" }, confidence: "high" },
  { id: "demo-3", type: "spot_capacity", title: "Run batch preprocessing on spot capacity", description: "data-preprocessing-001 and embeddings-generation can restart safely.", severity: "medium", estimated_savings_usd: 59400, evidence: { provider: "gcp", gpu_type: "a100" }, confidence: "medium" },
];

export default function Opportunities() {
  const [recommendations, setRecommendations] = useState<Recommendation[]>([]);
  const [summary, setSummary] = useState<
    RecommendationResponse["summary"] | null
  >(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [teamId, setTeamId] = useState<string | null>(null);
  const [actioningId, setActioningId] = useState<string | null>(null);
  // HLX-089: what applied recommendations have actually saved, measured against their baseline
  const [realized, setRealized] = useState<{
    total_realized_usd: number;
    items: { status: string }[];
    method: string;
  } | null>(null);
  const { startDate, endDate, setStartDate, setEndDate } = useDashboardFilters();

  useEffect(() => {
    fetchJson<{ team_id: string }>("/api/v1/me")
      .then((me) => setTeamId(me.team_id || null))
      .catch(() => setTeamId(null));
  }, []);

  const [realizedVersion, setRealizedVersion] = useState(0);
  const refreshRealized = () => setRealizedVersion((v) => v + 1);

  useEffect(() => {
    if (!teamId) return;
    let cancelled = false; // a late answer for a previous team must not land here
    fetchJson<{ total_realized_usd: number; items: { status: string }[]; method: string }>(
      "/api/v1/recommendations/savings",
      { headers: { "X-Team-Id": teamId } }
    )
      .then((data) => {
        if (!cancelled) setRealized(data);
      })
      .catch(() => {
        // keep the last figure on a transient error; it simply stays hidden if it never loaded
      });
    return () => {
      cancelled = true;
    };
  }, [teamId, realizedVersion]);

  const hasMeasuredSavings = !!realized?.items.some((i) => i.status !== "no_baseline");

  // Filters
  const [selectedSeverity, setSelectedSeverity] = useState<Severity | "all">(
    "all"
  );
  const [selectedProvider, setSelectedProvider] = useState<string>("all");
  const [selectedType, setSelectedType] = useState<string>("all");
  const [searchQuery, setSearchQuery] = useState("");

  useEffect(() => {
    fetchRecommendations();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [startDate, endDate]);

  async function fetchRecommendations() {
    setLoading(true);
    setError(null);

    if (isDemoMode()) {
      setRecommendations(DEMO_RECOMMENDATIONS);
      setSummary({ total: DEMO_RECOMMENDATIONS.length, by_severity: { high: 2, medium: 1 } });
      setLoading(false);
      return;
    }

    try {
      const url = `/api/v1/recommendations?start_date=${startDate}&end_date=${endDate}`;
      const data = await fetchJson<RecommendationResponse>(url);
      setRecommendations(data.recommendations || []);
      setSummary(data.summary || null);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Unable to load recommendations. Please try again later."
      );
      setRecommendations([]);
      setSummary(null);
    } finally {
      setLoading(false);
    }
  }

  const providers = useMemo(
    () =>
      Array.from(
        new Set(
          recommendations
            .map((r) => r.evidence?.provider || "")
            .filter((provider) => provider)
        )
      ),
    [recommendations]
  );

  const types = useMemo(
    () =>
      Array.from(
        new Set(
          recommendations
            .map((r) => r.type)
            .filter((type) => typeof type === "string" && type.length > 0)
        )
      ),
    [recommendations]
  );

  const filteredRecommendations = useMemo(() => {
    const query = searchQuery.trim().toLowerCase();

    return recommendations.filter((rec) => {
      const matchesSeverity =
        selectedSeverity === "all" || rec.severity === selectedSeverity;
      const provider = rec.evidence?.provider;
      const matchesProvider =
        selectedProvider === "all" || provider === selectedProvider;
      const matchesType =
        selectedType === "all" ||
        rec.type?.toLowerCase() === selectedType.toLowerCase();

      const matchesSearch =
        query.length === 0 ||
        rec.title.toLowerCase().includes(query) ||
        rec.description.toLowerCase().includes(query) ||
        rec.evidence?.team_name?.toLowerCase().includes(query) ||
        rec.evidence?.gpu_type?.toLowerCase().includes(query) ||
        rec.evidence?.provider?.toLowerCase().includes(query);

      return matchesSeverity && matchesProvider && matchesType && matchesSearch;
    });
  }, [
    recommendations,
    searchQuery,
    selectedProvider,
    selectedSeverity,
    selectedType,
  ]);

  const totalSavings = filteredRecommendations.reduce(
    (sum, rec) => sum + rec.estimated_savings_usd,
    0
  );

  const filteredSeverityCounts = filteredRecommendations.reduce(
    (acc, rec) => {
      acc[rec.severity] = (acc[rec.severity] || 0) + 1;
      return acc;
    },
    {} as Record<Severity, number>
  );

  const exportToCSV = () => {
    if (filteredRecommendations.length === 0) return;

    const headers = [
      "Severity",
      "Title",
      "Type",
      "Description",
      "Estimated Savings (USD)",
      "Provider",
      "GPU Type",
      "Team",
    ];

    const rows = filteredRecommendations.map((rec) => [
      rec.severity,
      rec.title,
      rec.type,
      rec.description.replace(/"/g, '""'),
      rec.estimated_savings_usd.toFixed(2),
      rec.evidence?.provider || "N/A",
      rec.evidence?.gpu_type || "N/A",
      rec.evidence?.team_name || "N/A",
    ]);

    const csvContent = [
      headers.join(","),
      ...rows.map((row) => row.map((cell) => `"${cell}"`).join(",")),
    ].join("\n");

    const blob = new Blob([csvContent], { type: "text/csv" });
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `heliox-recommendations-${new Date()
      .toISOString()
      .split("T")[0]}.csv`;
    a.click();
    window.URL.revokeObjectURL(url);
  };

  const clearFilters = () => {
    setSelectedSeverity("all");
    setSelectedProvider("all");
    setSelectedType("all");
    setSearchQuery("");
  };

  const applyRecommendation = async (rec: Recommendation) => {
    if (!teamId) return;
    setActioningId(rec.id);
    try {
      await fetchJson("/api/v1/recommendations/apply", {
        method: "POST",
        body: JSON.stringify({ recommendation: rec }),
        headers: { "X-Team-Id": teamId },
      });
      setRecommendations((prev) =>
        prev.map((r) =>
          r.id === rec.id ? { ...r, action_status: "applied" as const } : r
        )
      );
      fetchRecommendations();
      refreshRealized();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to apply recommendation"
      );
    } finally {
      setActioningId(null);
    }
  };

  const dismissRecommendation = async (rec: Recommendation) => {
    if (!teamId) return;
    setActioningId(rec.id);
    try {
      await fetchJson("/api/v1/recommendations/dismiss", {
        method: "POST",
        body: JSON.stringify({ recommendation: rec }),
        headers: { "X-Team-Id": teamId },
      });
      setRecommendations((prev) =>
        prev.map((r) =>
          r.id === rec.id ? { ...r, action_status: "dismissed" as const } : r
        )
      );
      fetchRecommendations();
      refreshRealized();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to dismiss recommendation"
      );
    } finally {
      setActioningId(null);
    }
  };

  return (
    <div className="space-y-6">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <p className="text-xs uppercase tracking-wide text-slate-500">
              Optimization
            </p>
            <h1 className="text-2xl font-semibold text-foreground">Savings opportunities</h1>
            <p className="text-sm text-slate-500 mt-1">
              What to change to spend less on GPUs, with the evidence behind each number.
            </p>
          </div>
          <div className="flex flex-wrap gap-3">
            <button
              onClick={fetchRecommendations}
              className="flex items-center gap-2 px-3 py-2 rounded-lg border border-slate-200 text-slate-700 hover:bg-slate-50 transition-colors"
            >
              <RefreshCcw className="w-4 h-4" />
              Refresh
            </button>
            <button
              onClick={exportToCSV}
              disabled={filteredRecommendations.length === 0}
              className="flex items-center gap-2 px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700 disabled:bg-slate-200 disabled:text-slate-400 disabled:cursor-not-allowed transition-colors"
            >
              <Download className="w-4 h-4" />
              Export CSV
            </button>
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-4 gap-6">
          <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm col-span-1 md:col-span-2">
            <div className="flex items-center gap-3">
              <div className="p-2 bg-green-100 rounded-lg">
                <TrendingDown className="w-6 h-6 text-green-600" />
              </div>
              <div data-kpi="Potential Savings">
                <p className="text-sm text-gray-500">Potential Savings</p>
                <p className="text-2xl font-bold text-gray-900">
                  $
                  {totalSavings.toLocaleString(undefined, {
                    minimumFractionDigits: 2,
                  })}
                </p>
                <p className="text-xs text-gray-500">
                  Based on filtered recommendations
                </p>
                {realized && hasMeasuredSavings && (
                  <p
                    className="mt-2 text-sm font-medium text-emerald-700"
                    title={realized.method}
                    data-testid="saved-so-far"
                  >
                    Saved so far: $
                    {realized.total_realized_usd.toLocaleString(undefined, {
                      minimumFractionDigits: 2,
                      maximumFractionDigits: 2,
                    })}
                    {realized.items.some((i) => i.status === "measuring") && (
                      <span className="ml-1 text-xs font-normal text-gray-500">
                        (still measuring recently applied ones)
                      </span>
                    )}
                  </p>
                )}
                <MetricHelp metric="potentialSavings" label="Potential Savings" />
              </div>
            </div>
          </div>

          <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="flex items-center gap-3">
              <div className="p-2 bg-blue-100 rounded-lg">
                <ShieldAlert className="w-6 h-6 text-blue-600" />
              </div>
              <div data-kpi="Opportunities">
                <p className="text-sm text-gray-500">Opportunities</p>
                <p className="text-2xl font-bold text-gray-900">
                  {filteredRecommendations.length}
                </p>
                <p className="text-xs text-gray-500">
                  {summary?.total ?? 0} overall in range
                </p>
                <MetricHelp metric="opportunities" label="Opportunities" />
              </div>
            </div>
          </div>

          <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="flex items-center gap-3">
              <div className="p-2 bg-red-100 rounded-lg">
                <AlertCircle className="w-6 h-6 text-red-600" />
              </div>
              <div data-kpi="High Severity">
                <p className="text-sm text-gray-500">High Severity</p>
                <p className="text-2xl font-bold text-gray-900">
                  {filteredSeverityCounts.high || 0}
                </p>
                <p className="text-xs text-gray-500">
                  {summary?.by_severity?.high ?? 0} total high
                </p>
                <MetricHelp metric="highSeverity" label="High Severity" />
              </div>
            </div>
          </div>
        </div>

        <div className="bg-white rounded-lg shadow-sm border border-gray-200 p-6 mb-6">
          <div className="flex flex-col gap-4">
            <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
              <div className="flex items-center gap-2">
                <Filter className="w-5 h-5 text-gray-500" />
                <h2 className="text-lg font-semibold text-gray-900">
                  Filters
                </h2>
              </div>
              <div className="flex gap-2">
                <div className="text-xs text-gray-500 flex items-center gap-1">
                  <span className="font-medium">Date range:</span>
                  <span>
                    {startDate} → {endDate}
                  </span>
                </div>
                <button
                  onClick={clearFilters}
                  className="text-sm text-blue-600 hover:text-blue-700"
                >
                  Clear filters
                </button>
              </div>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
              <div>
                <label htmlFor="opportunities-start-date" className="block text-sm font-medium text-gray-700 mb-2">
                  Start date
                </label>
                <input id="opportunities-start-date"
                  type="date"
                  value={startDate}
                  onChange={(e) => setStartDate(e.target.value)}
                  className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent"
                />
              </div>
              <div>
                <label htmlFor="opportunities-end-date" className="block text-sm font-medium text-gray-700 mb-2">
                  End date
                </label>
                <input id="opportunities-end-date"
                  type="date"
                  value={endDate}
                  onChange={(e) => setEndDate(e.target.value)}
                  className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent"
                />
              </div>
              <div>
                <label htmlFor="opportunities-provider" className="block text-sm font-medium text-gray-700 mb-2">
                  Provider
                </label>
                <select id="opportunities-provider"
                  value={selectedProvider}
                  onChange={(e) => setSelectedProvider(e.target.value)}
                  className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent"
                >
                  <option value="all">All providers</option>
                  {providers.map((provider) => (
                    <option key={provider} value={provider}>
                      {provider.toUpperCase()}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label htmlFor="opportunities-type" className="block text-sm font-medium text-gray-700 mb-2">
                  Type
                </label>
                <select id="opportunities-type"
                  value={selectedType}
                  onChange={(e) => setSelectedType(e.target.value)}
                  className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent"
                >
                  <option value="all">All types</option>
                  {types.map((type) => (
                    <option key={type} value={type}>
                      {type.replace(/_/g, " ")}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
              <div className="flex flex-wrap gap-2">
                {(["all", "high", "medium", "low"] as const).map((level) => {
                  const isAll = level === "all";
                  const isActive = selectedSeverity === level;
                  const severity =
                    level === "all" ? ("low" as Severity) : (level as Severity);

                  return (
                    <button
                      key={level}
                      onClick={() =>
                        setSelectedSeverity(
                          isAll ? "all" : (level as Severity)
                        )
                      }
                      className={`px-3 py-1.5 rounded-full text-sm font-medium border transition-colors ${
                        isAll
                          ? isActive
                            ? "bg-gray-900 text-white border-gray-900"
                            : "bg-white text-gray-700 border-gray-300 hover:bg-gray-50"
                          : isActive
                          ? severityStyles[severity].pill
                          : "bg-white text-gray-700 border-gray-200 hover:bg-gray-50"
                      }`}
                    >
                      {isAll
                        ? "All severities"
                        : `${severityStyles[severity].icon} ${
                            severityStyles[severity].label
                          }`}
                    </button>
                  );
                })}
              </div>
              <div className="w-full md:w-72">
                <label htmlFor="opportunities-search" className="block text-sm font-medium text-gray-700 mb-2">
                  Search
                </label>
                <input id="opportunities-search"
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search by title, GPU, team..."
                  className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent"
                />
              </div>
            </div>
          </div>
        </div>

        {loading && (
          <div className="flex items-center justify-center py-12">
            <div className="flex items-center gap-3 text-gray-600">
              <Loader2 className="w-5 h-5 animate-spin" />
              <span>Loading recommendations...</span>
            </div>
          </div>
        )}

        {error && <LoadError what="Opportunities" reason={error} onRetry={fetchRecommendations} className="mb-6" />}

        {!loading && !error && (
          <div className="space-y-4">
            {recommendations.length === 0 ? (
              <div className="rounded-2xl border border-slate-200 bg-white">
                <EmptyState
                  title="No savings opportunities in this period"
                  description="Heliox looks for idle and oversized GPUs in your cost and usage data. Connect a source, or choose a longer period."
                  link={{ label: "Connect a data source", href: "/settings/integrations" }}
                />
              </div>
            ) : filteredRecommendations.length === 0 ? (
              <div className="bg-white rounded-lg shadow-sm border border-gray-200 p-12 text-center">
                <AlertCircle className="w-12 h-12 text-gray-400 mx-auto mb-4" />
                <h3 className="text-lg font-semibold text-gray-900 mb-2">
                  No recommendations match your filters
                </h3>
                <p className="text-gray-500 mb-4">
                  Reset the filters to see every opportunity in this period.
                </p>
                <button
                  onClick={clearFilters}
                  className="px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700 transition-colors"
                >
                  Reset filters
                </button>
              </div>
            ) : (
              filteredRecommendations.map((rec) => (
                <div
                  key={rec.id}
                  className="bg-white rounded-lg shadow-sm border border-gray-200 p-6 hover:shadow-md transition-shadow"
                >
                  <div className="flex flex-wrap items-start justify-between gap-4 sm:flex-nowrap">
                    <div className="flex min-w-0 flex-1 basis-full items-start gap-3 sm:basis-0">
                      <span className="text-2xl">
                        {severityStyles[rec.severity].icon}
                      </span>
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2 mb-2">
                          <h3 className="text-lg font-semibold text-gray-900">
                            {rec.title}
                          </h3>
                          <span
                            className={`px-2 py-1 rounded-full text-xs font-semibold border ${severityStyles[rec.severity].badge}`}
                          >
                            {severityStyles[rec.severity].label}
                          </span>
                          {rec.type && (
                            <span className="px-2 py-1 rounded-full text-xs font-medium border border-gray-200 bg-gray-50 text-gray-700">
                              {rec.type.replace(/_/g, " ")}
                            </span>
                          )}
                        </div>
                        <p className="text-gray-700 mb-3">{rec.description}</p>
                        {(rec.savings_basis || rec.action_steps?.length) && (
                          <details className="mb-3 rounded-lg border border-gray-200 bg-gray-50 px-3 py-2 text-sm text-gray-700">
                            <summary className="cursor-pointer font-medium text-gray-800">
                              How we got this number
                              {rec.confidence && (
                                <span
                                  className={`ml-2 rounded-full border px-2 py-0.5 text-xs font-semibold ${confidenceStyles[rec.confidence]}`}
                                  title={rec.confidence_reason}
                                >
                                  {rec.confidence} confidence
                                </span>
                              )}
                            </summary>
                            {rec.savings_basis && (
                              <p className="mt-2 font-mono text-xs" data-testid="savings-basis">
                                {rec.savings_basis}
                              </p>
                            )}
                            {rec.confidence_reason && (
                              <p className="mt-1 text-xs text-gray-500">Confidence: {rec.confidence_reason}</p>
                            )}
                            {rec.action_steps && rec.action_steps.length > 0 && (
                              <ol className="mt-2 list-decimal space-y-1 pl-5">
                                {rec.action_steps.map((step, i) => (
                                  <li key={`${i}-${step}`}>{step}</li>
                                ))}
                              </ol>
                            )}
                          </details>
                        )}
                        <div className="flex flex-wrap items-center gap-4 text-sm text-gray-600">
                          {rec.evidence?.provider && (
                            <span className="flex items-center gap-1">
                              <span className="font-medium">Provider:</span>
                              {rec.evidence.provider.toUpperCase()}
                            </span>
                          )}
                          {rec.evidence?.gpu_type && (
                            <span className="flex items-center gap-1">
                              <span className="font-medium">GPU:</span>
                              {rec.evidence.gpu_type.toUpperCase()}
                            </span>
                          )}
                          {rec.evidence?.team_name && (
                            <span className="flex items-center gap-1">
                              <span className="font-medium">Team:</span>
                              {rec.evidence.team_name}
                            </span>
                          )}
                          {rec.evidence?.job_runtime_hours && (
                            <span className="flex items-center gap-1">
                              <span className="font-medium">Runtime:</span>
                              {rec.evidence.job_runtime_hours.toFixed(1)}h
                            </span>
                          )}
                          {rec.evidence?.waste_percentage !== undefined && (
                            <span className="flex items-center gap-1">
                              <span className="font-medium">Waste:</span>
                              {rec.evidence.waste_percentage?.toFixed(1)}%
                            </span>
                          )}
                        </div>
                      </div>
                    </div>
                    <div className="min-w-[180px] flex-1 text-right sm:flex-none">
                      <p className="text-sm text-gray-500 mb-1">
                        Potential savings
                      </p>
                      <p className="text-2xl font-bold text-green-600">
                        $
                        {rec.estimated_savings_usd.toLocaleString(undefined, {
                          minimumFractionDigits: 2,
                        })}
                      </p>
                      <p className="text-xs text-gray-500 mt-1">
                        {rec.window_days
                          ? `Over ${rec.window_days} day${rec.window_days === 1 ? "" : "s"} of data`
                          : "Based on current usage"}
                      </p>
                      {rec.estimated_monthly_savings_usd ? (
                        <p className="text-sm font-medium text-green-700 mt-1">
                          ≈ $
                          {rec.estimated_monthly_savings_usd.toLocaleString(undefined, {
                            minimumFractionDigits: 2,
                            maximumFractionDigits: 2,
                          })}
                          /month
                        </p>
                      ) : null}
                      {rec.action_status === "applied" ? (
                        <div className="mt-3 flex items-center gap-1.5 text-emerald-600 text-sm font-medium">
                          <CheckCircle className="h-4 w-4" />
                          Applied
                        </div>
                      ) : rec.action_status === "dismissed" ? (
                        <div className="mt-3 flex items-center gap-1.5 text-slate-500 text-sm">
                          <ThumbsDown className="h-4 w-4" />
                          Dismissed
                        </div>
                      ) : teamId ? (
                        <div className="mt-3 flex gap-2 justify-end">
                          <button
                            onClick={() => dismissRecommendation(rec)}
                            disabled={actioningId === rec.id}
                            className="inline-flex items-center gap-2 rounded-lg border border-slate-200 px-3 py-1.5 text-xs text-slate-600 hover:bg-slate-50 disabled:opacity-50 disabled:cursor-not-allowed"
                          >
                            {actioningId === rec.id ? (
                              <Loader2 className="h-3 w-3 animate-spin" />
                            ) : (
                              <ThumbsDown className="h-3 w-3" />
                            )}
                            Dismiss
                          </button>
                          <button
                            onClick={() => applyRecommendation(rec)}
                            disabled={actioningId === rec.id}
                            className="inline-flex items-center gap-2 rounded-lg bg-blue-600 px-3 py-1.5 text-xs text-white hover:bg-blue-700 disabled:opacity-50 disabled:cursor-not-allowed"
                          >
                            {actioningId === rec.id ? (
                              <Loader2 className="h-3 w-3 animate-spin" />
                            ) : (
                              <ThumbsUp className="h-3 w-3" />
                            )}
                            Apply
                          </button>
                        </div>
                      ) : null}
                    </div>
                  </div>
                </div>
              ))
            )}
          </div>
        )}
    </div>
  );
}
