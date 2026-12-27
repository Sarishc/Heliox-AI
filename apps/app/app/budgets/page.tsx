"use client";

import { PageHeader } from "@/components/ui/PageHeader";
import { type FormEvent, useEffect, useMemo, useState } from "react";
import { Button } from "@/components/ui/Button";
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

const ENVIRONMENTS = { prod: "Production", staging: "Staging", dev: "Development" };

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
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [thresholds, setThresholds] = useState("70, 85, 100");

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

  const handleCreate = async (event: FormEvent) => {
    event.preventDefault();
    const limit = Number(monthlyBudget.replace(/[$,\s]/g, ""));
    const percents = thresholds.split(",").map((item) => Number(item.replace("%", "").trim()));
    if (!(limit > 0)) {
      setFormError("Enter a monthly budget above $0.");
      return;
    }
    if (percents.some((percent) => !(percent > 0))) {
      setFormError("Enter the warning levels as percentages, such as 70, 85, 100.");
      return;
    }
    setSaving(true);
    setFormError(null);
    try {
      await fetchJson("/api/v1/budgets", {
        method: "POST",
        body: JSON.stringify({
          environment,
          project: project.trim() || null,
          monthly_budget_usd: limit,
          alert_thresholds: percents.map((percent) => percent / 100),
          is_enabled: true,
        }),
      });
      setProject("");
      setMonthlyBudget("");
      await loadAll();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "The budget wasn't saved. Try again.");
    } finally {
      setSaving(false);
    }
  };

  const handleToggle = async (policy: BudgetPolicy) => {
    setFormError(null);
    try {
      await fetchJson(`/api/v1/budgets/${policy.id}`, {
        method: "PUT",
        body: JSON.stringify({ is_enabled: !policy.is_enabled }),
      });
      await loadAll();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "The budget wasn't changed. Try again.");
    }
  };

  const statusByPolicy = useMemo(() => {
    const map = new Map<string, BudgetStatus>();
    status.forEach((item) => map.set(item.policy.id, item));
    return map;
  }, [status]);

  return (
    <div className="space-y-6">
      <PageHeader title="Budgets" description="Set a monthly limit for an environment or project and get a warning before spend passes it." />

      <form onSubmit={handleCreate} noValidate className="rounded-md border border-border bg-card p-4">
        <h2 className="text-sm font-semibold text-foreground">New budget</h2>
        <div className="mt-3 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <div>
            <label htmlFor="budget-environment" className="mb-1.5 block text-xs font-medium text-muted-foreground">Environment</label>
            <select
              id="budget-environment"
              value={environment}
              onChange={(event) => setEnvironment(event.target.value as BudgetPolicy["environment"])}
              className="w-full rounded-md border border-border bg-background px-3 py-2 text-sm text-foreground"
            >
              <option value="prod">Production</option>
              <option value="staging">Staging</option>
              <option value="dev">Development</option>
            </select>
          </div>
          <div>
            <label htmlFor="budget-project" className="mb-1.5 block text-xs font-medium text-muted-foreground">Project (optional)</label>
            <input id="budget-project" value={project} onChange={(event) => setProject(event.target.value)} placeholder="All projects" className="w-full rounded-md border border-border bg-background px-3 py-2 text-sm text-foreground" />
          </div>
          <div>
            <label htmlFor="budget-amount" className="mb-1.5 block text-xs font-medium text-muted-foreground">Monthly budget (USD)</label>
            <input id="budget-amount" value={monthlyBudget} onChange={(event) => setMonthlyBudget(event.target.value)} placeholder="25,000" inputMode="decimal" className="w-full rounded-md border border-border bg-background px-3 py-2 text-sm text-foreground" />
          </div>
          <div>
            <label htmlFor="budget-thresholds" className="mb-1.5 block text-xs font-medium text-muted-foreground">Warn at (% of budget)</label>
            <input id="budget-thresholds" value={thresholds} onChange={(event) => setThresholds(event.target.value)} placeholder="70, 85, 100" className="w-full rounded-md border border-border bg-background px-3 py-2 text-sm text-foreground" />
          </div>
        </div>
        {formError && (
          <p role="alert" className="mt-3 text-[13px]" style={{ color: "var(--danger-text)" }}>
            {formError}
          </p>
        )}
        <Button type="submit" loading={saving} className="mt-4">
          Create budget
        </Button>
      </form>

      <div className="space-y-4">
        {loading ? (
          <div className="rounded-2xl border border-slate-200 bg-white p-5 text-sm text-slate-500">
            Loading budget policies...
          </div>
        ) : error ? (
          <LoadError what="Your budgets" reason={error} onRetry={loadAll} />
        ) : policies.length === 0 ? (
          <div className="rounded-2xl border border-slate-200 bg-white p-5 text-sm text-slate-500">
            No budgets configured yet. Create your first with the form above to get a warning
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
                      {ENVIRONMENTS[policy.environment]}{policy.project ? `, ${policy.project}` : ""}
                    </h3>
                    <p className="text-sm text-slate-500">
                      ${policy.monthly_budget_usd.toLocaleString("en-US")} a month. Warns at{" "}
                      {policy.alert_thresholds.map((level) => `${Math.round(level * 100)}%`).join(", ")}.
                    </p>
                  </div>
                  <button
                    type="button"
                    aria-pressed={policy.is_enabled}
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
                      <p className="text-xs text-slate-400">Spent this month</p>
                      <p className="text-base font-semibold text-slate-900">
                        ${policyStatus.mtd_spend_usd.toLocaleString("en-US", { maximumFractionDigits: 0 })}
                      </p>
                    </div>
                    <div>
                      <p className="text-xs text-slate-400">Used</p>
                      <p className="text-base font-semibold text-slate-900">
                        {(policyStatus.percent_used * 100).toFixed(0)}%
                      </p>
                    </div>
                    <div>
                      <p className="text-xs text-slate-400">Expected to pass the limit</p>
                      <p className="text-base font-semibold text-slate-900">
                        {policyStatus.predicted_breach_date ?? "Not expected"}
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
