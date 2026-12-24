"use client";

import { useEffect, useMemo, useState } from "react";
import { LoadError } from "@/components/ui/LoadError";
import { EnterpriseLayout } from "@/components/layout/EnterpriseLayout";
import { fetchJson } from "@/lib/api";
import { isDemoMode } from "@/lib/demoData";

const DEMO_POLICIES: BudgetPolicy[] = [
  { id: "bp-1", environment: "prod", project: "heliox-training", monthly_budget_usd: 800_000, alert_thresholds: [0.7, 0.85, 1.0], is_enabled: true },
  { id: "bp-2", environment: "prod", project: null, monthly_budget_usd: 1_620_000, alert_thresholds: [0.7, 0.85, 1.0], is_enabled: true },
  { id: "bp-3", environment: "staging", project: null, monthly_budget_usd: 120_000, alert_thresholds: [0.8, 1.0], is_enabled: true },
  { id: "bp-4", environment: "dev", project: null, monthly_budget_usd: 30_000, alert_thresholds: [1.0], is_enabled: false },
];

const DEMO_STATUS: BudgetStatus[] = [
  { policy: DEMO_POLICIES[0], mtd_spend_usd: 612_000, percent_used: 0.765, forecasted_eom_spend_usd: 840_000, predicted_breach_date: "2026-03-29" },
  { policy: DEMO_POLICIES[1], mtd_spend_usd: 1_377_000, percent_used: 0.85, forecasted_eom_spend_usd: 1_840_000, predicted_breach_date: "2026-03-28" },
  { policy: DEMO_POLICIES[2], mtd_spend_usd: 68_000, percent_used: 0.567, forecasted_eom_spend_usd: 90_000, predicted_breach_date: null },
  { policy: DEMO_POLICIES[3], mtd_spend_usd: 4_200, percent_used: 0.14, forecasted_eom_spend_usd: 5_600, predicted_breach_date: null },
];

interface BudgetPolicy {
  id: string;
  environment: "prod" | "staging" | "dev";
  project?: string | null;
  monthly_budget_usd: number;
  alert_thresholds: number[];
  is_enabled: boolean;
}

interface BudgetStatus {
  policy: BudgetPolicy;
  mtd_spend_usd: number;
  percent_used: number;
  forecasted_eom_spend_usd: number;
  predicted_breach_date?: string | null;
}

function BudgetsContent() {
  const [policies, setPolicies] = useState<BudgetPolicy[]>([]);
  const [status, setStatus] = useState<BudgetStatus[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [environment, setEnvironment] = useState<BudgetPolicy["environment"]>("prod");
  const [project, setProject] = useState("");
  const [monthlyBudget, setMonthlyBudget] = useState("");
  const [thresholds, setThresholds] = useState("0.7,0.85,1.0");

  /** Fetch policies and their status (sample data in demo mode) and show them, or the error. */
  const showBudgets = () => {
    const fetched: Promise<[BudgetPolicy[], BudgetStatus[]]> = isDemoMode()
      ? Promise.resolve([DEMO_POLICIES, DEMO_STATUS])
      : Promise.all([
          fetchJson<BudgetPolicy[]>("/api/v1/budgets"),
          fetchJson<BudgetStatus[]>("/api/v1/budgets/status"),
        ]);
    return fetched
      .then(
        ([policiesResponse, statusResponse]) => {
          setPolicies(policiesResponse);
          setStatus(statusResponse);
        },
        (err) => setError(err instanceof Error ? err.message : "Unable to load budgets.")
      )
      .finally(() => setLoading(false));
  };

  const loadAll = async () => {
    setLoading(true);
    setError(null);
    await showBudgets();
  };

  useEffect(() => {
    void showBudgets(); // loading already starts true
  }, []);

  const handleCreate = async () => {
    const payload = {
      environment,
      project: project.trim() || null,
      monthly_budget_usd: Number(monthlyBudget),
      alert_thresholds: thresholds.split(",").map((item) => Number(item.trim())),
      is_enabled: true,
    };
    await fetchJson("/api/v1/budgets", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    setProject("");
    setMonthlyBudget("");
    await loadAll();
  };

  const handleToggle = async (policy: BudgetPolicy) => {
    await fetchJson(`/api/v1/budgets/${policy.id}`, {
      method: "PUT",
      body: JSON.stringify({ is_enabled: !policy.is_enabled }),
    });
    await loadAll();
  };

  const statusByPolicy = useMemo(() => {
    const map = new Map<string, BudgetStatus>();
    status.forEach((item) => map.set(item.policy.id, item));
    return map;
  }, [status]);

  return (
    <div className="space-y-6">
      <div>
        <p className="text-xs uppercase tracking-wide text-slate-500">Budgets</p>
        <h1 className="text-2xl font-semibold text-slate-900">
          Budget guardrails
        </h1>
        <p className="mt-2 text-sm text-slate-500">
          Define team budgets by environment or project and receive breach warnings.
        </p>
      </div>

      <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <h2 className="text-lg font-semibold text-slate-900">Create policy</h2>
        <div className="mt-4 grid gap-4 md:grid-cols-4">
          <select
            aria-label="Environment"
            value={environment}
            onChange={(event) => setEnvironment(event.target.value as BudgetPolicy["environment"])}
            className="rounded-lg border border-slate-200 px-3 py-2 text-sm"
          >
            <option value="prod">Production</option>
            <option value="staging">Staging</option>
            <option value="dev">Development</option>
          </select>
          <input
            value={project}
            onChange={(event) => setProject(event.target.value)}
            aria-label="Project (optional)"
            placeholder="Project (optional)"
            className="rounded-lg border border-slate-200 px-3 py-2 text-sm"
          />
          <input
            value={monthlyBudget}
            onChange={(event) => setMonthlyBudget(event.target.value)}
            aria-label="Monthly budget (USD)"
            placeholder="Monthly budget (USD)"
            className="rounded-lg border border-slate-200 px-3 py-2 text-sm"
          />
          <input
            value={thresholds}
            onChange={(event) => setThresholds(event.target.value)}
            aria-label="Alert thresholds"
            placeholder="Thresholds (0.7,0.85,1.0)"
            className="rounded-lg border border-slate-200 px-3 py-2 text-sm"
          />
        </div>
        <button
          onClick={handleCreate}
          className="mt-4 rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
        >
          Create policy
        </button>
      </div>

      <div className="space-y-4">
        {loading ? (
          <div className="rounded-2xl border border-slate-200 bg-white p-5 text-sm text-slate-500">
            Loading budget policies...
          </div>
        ) : error ? (
          <LoadError what="Your budgets" reason={error} onRetry={loadAll} />
        ) : policies.length === 0 ? (
          <div className="rounded-2xl border border-slate-200 bg-white p-5 text-sm text-slate-500">
            No budgets configured yet. Create your first policy with the form on this page to get a warning
            before spend passes its limit.
          </div>
        ) : (
          policies.map((policy) => {
            const policyStatus = statusByPolicy.get(policy.id);
            return (
              <div
                key={policy.id}
                className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"
              >
                <div className="flex flex-wrap items-center justify-between gap-4">
                  <div>
                    <h3 className="text-lg font-semibold text-slate-900">
                      {policy.environment.toUpperCase()} {policy.project ? `• ${policy.project}` : ""}
                    </h3>
                    <p className="text-sm text-slate-500">
                      Budget: ${policy.monthly_budget_usd.toLocaleString()} • Thresholds:{" "}
                      {policy.alert_thresholds.join(", ")}
                    </p>
                  </div>
                  <button
                    onClick={() => handleToggle(policy)}
                    className={`rounded-lg px-3 py-1.5 text-xs font-medium ${
                      policy.is_enabled
                        ? "bg-emerald-100 text-emerald-700"
                        : "bg-slate-100 text-slate-600"
                    }`}
                  >
                    {policy.is_enabled ? "Enabled" : "Disabled"}
                  </button>
                </div>
                {policyStatus && (
                  <div className="mt-4 grid gap-4 md:grid-cols-3 text-sm text-slate-600">
                    <div>
                      <p className="text-xs uppercase text-slate-400">MTD spend</p>
                      <p className="text-base font-semibold text-slate-900">
                        ${policyStatus.mtd_spend_usd.toLocaleString()}
                      </p>
                    </div>
                    <div>
                      <p className="text-xs uppercase text-slate-400">Used</p>
                      <p className="text-base font-semibold text-slate-900">
                        {(policyStatus.percent_used * 100).toFixed(0)}%
                      </p>
                    </div>
                    <div>
                      <p className="text-xs uppercase text-slate-400">Predicted breach</p>
                      <p className="text-base font-semibold text-slate-900">
                        {policyStatus.predicted_breach_date ?? "None"}
                      </p>
                    </div>
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}

export default function BudgetsPage() {
  return (
    <EnterpriseLayout>
      <BudgetsContent />
    </EnterpriseLayout>
  );
}
