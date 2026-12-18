"use client";

import { useEffect, useState } from "react";
import { LoadError } from "@/components/ui/LoadError";
import { EnterpriseLayout } from "@/components/layout/EnterpriseLayout";
import { fetchApi, fetchJson } from "@/lib/api";

// HLX-084: Heliox's monthly totals against the provider invoice, per provider per month.

interface ReconciliationRow {
  provider: string;
  month: string; // YYYY-MM-01
  heliox_total_usd: number;
  invoice_total_usd: number | null;
  difference_usd: number | null;
  difference_pct: number | null;
  flagged: boolean;
  status: "matched" | "mismatch" | "no_invoice";
  note: string | null;
}

interface ReconciliationResponse {
  tolerance_pct: number;
  flagged_count: number;
  rows: ReconciliationRow[];
}

const usd = (n: number) => n.toLocaleString(undefined, { style: "currency", currency: "USD" });
const monthLabel = (iso: string) =>
  new Date(`${iso}T00:00:00Z`).toLocaleDateString(undefined, { month: "short", year: "numeric", timeZone: "UTC" });

function ReconciliationContent() {
  const [data, setData] = useState<ReconciliationResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [provider, setProvider] = useState("aws");
  const [month, setMonth] = useState(() => new Date().toISOString().slice(0, 7));
  const [amount, setAmount] = useState("");
  const [note, setNote] = useState("");

  const [version, setVersion] = useState(0);
  const reload = () => setVersion((v) => v + 1);

  useEffect(() => {
    let cancelled = false;
    fetchJson<ReconciliationResponse>("/api/v1/reconciliation?months=12")
      .then((res) => {
        if (cancelled) return;
        setData(res);
        setError(null);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Unable to load reconciliation.");
      });
    return () => {
      cancelled = true;
    };
  }, [version]);

  const save = async () => {
    setFormError(null);
    setSaving(true);
    try {
      await fetchJson("/api/v1/reconciliation/invoices", {
        method: "PUT",
        body: JSON.stringify({ provider, month, amount_usd: amount.trim(), note: note.trim() || null }),
      });
      setAmount("");
      setNote("");
      reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "Could not save the invoice total.");
    } finally {
      setSaving(false);
    }
  };

  const remove = async (row: ReconciliationRow) => {
    const params = new URLSearchParams({ provider: row.provider, month: row.month.slice(0, 7) });
    const res = await fetchApi(`/api/v1/reconciliation/invoices?${params}`, { method: "DELETE" });
    if (!res.ok) setFormError("Could not remove the invoice total.");
    reload();
  };

  // Dollars and up to 2 cents only: Number() would also accept "1e3" and "0x10"
  const amountValid = /^\d+(\.\d{1,2})?$/.test(amount.trim());

  return (
    <div className="space-y-6">
      <div>
        <p className="text-xs uppercase tracking-wide text-slate-500">Bill reconciliation</p>
        <h1 className="text-2xl font-semibold text-slate-900">Does Heliox match your cloud bill?</h1>
        <p className="mt-2 text-sm text-slate-500">
          Enter each provider&apos;s invoice total. Heliox compares it with its own total for that month and flags
          any difference over {data?.tolerance_pct ?? 1}%. Heliox tracks GPU and inference cost, so enter the
          GPU part of the bill: storage, egress and other services on the same invoice will show as a difference.
        </p>
      </div>

      <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <h2 className="text-sm font-semibold text-slate-900">Enter an invoice total</h2>
        <div className="mt-3 grid gap-3 md:grid-cols-5">
          <label className="text-xs text-slate-500">
            Provider
            <input
              className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm text-slate-900"
              value={provider}
              onChange={(e) => setProvider(e.target.value)}
              maxLength={100}
            />
          </label>
          <label className="text-xs text-slate-500">
            Month
            <input
              type="month"
              className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm text-slate-900"
              value={month}
              onChange={(e) => setMonth(e.target.value)}
            />
          </label>
          <label className="text-xs text-slate-500">
            Invoice total (USD)
            <input
              inputMode="decimal"
              className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm text-slate-900"
              value={amount}
              onChange={(e) => setAmount(e.target.value)}
              placeholder="12345.67"
            />
          </label>
          <label className="text-xs text-slate-500">
            Note (optional)
            <input
              className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm text-slate-900"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              maxLength={500}
            />
          </label>
          <div className="flex items-end">
            <button
              type="button"
              className="w-full rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
              disabled={!amountValid || !provider.trim() || !month || saving}
              onClick={save}
            >
              {saving ? "Saving…" : "Save"}
            </button>
          </div>
        </div>
        {formError && (
          <p role="alert" className="mt-3 text-sm text-red-600">
            {formError}
          </p>
        )}
      </div>

      {error && <LoadError what="The comparison" reason={error} onRetry={reload} />}

      {data && (
        <div className="rounded-2xl border border-slate-200 bg-white shadow-sm">
          <div className="flex items-center justify-between border-b border-slate-100 px-5 py-3">
            <h2 className="text-sm font-semibold text-slate-900">Last 12 months</h2>
            <span data-testid="flagged-count" className="text-xs text-slate-500">
              {data.flagged_count === 0
                ? "No months flagged"
                : `${data.flagged_count} month${data.flagged_count === 1 ? "" : "s"} flagged`}
            </span>
          </div>
          {data.rows.length === 0 ? (
            <p className="px-5 py-6 text-sm text-slate-500">No cost data or invoice totals yet.</p>
          ) : (
            <table className="w-full text-sm">
              <thead className="text-left text-xs uppercase text-slate-400">
                <tr>
                  <th className="px-5 py-2">Month</th>
                  <th className="px-5 py-2">Provider</th>
                  <th className="px-5 py-2 text-right">Heliox</th>
                  <th className="px-5 py-2 text-right">Invoice</th>
                  <th className="px-5 py-2 text-right">Difference</th>
                  <th className="px-5 py-2">Status</th>
                  <th className="px-5 py-2">
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {data.rows.map((row) => (
                  <tr
                    key={`${row.provider}-${row.month}`}
                    data-testid="reconciliation-row"
                    className="border-t border-slate-100"
                  >
                    <td className="px-5 py-2 text-slate-700">{monthLabel(row.month)}</td>
                    <td className="px-5 py-2 text-slate-700">{row.provider}</td>
                    <td className="px-5 py-2 text-right tabular-nums text-slate-900">{usd(row.heliox_total_usd)}</td>
                    <td className="px-5 py-2 text-right tabular-nums text-slate-900">
                      {row.invoice_total_usd === null ? "—" : usd(row.invoice_total_usd)}
                    </td>
                    <td className="px-5 py-2 text-right tabular-nums text-slate-900">
                      {row.difference_usd === null
                        ? "—"
                        : `${row.difference_usd > 0 ? "+" : ""}${usd(row.difference_usd)}${
                            row.difference_pct === null ? "" : ` (${row.difference_pct > 0 ? "+" : ""}${row.difference_pct.toFixed(2)}%)`
                          }`}
                    </td>
                    <td className="px-5 py-2">
                      {row.status === "mismatch" && (
                        <span className="rounded-full bg-red-50 px-2 py-0.5 text-xs font-medium text-red-700">
                          Over {data.tolerance_pct}% off
                        </span>
                      )}
                      {row.status === "matched" && (
                        <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-xs font-medium text-emerald-700">
                          Matches
                        </span>
                      )}
                      {row.status === "no_invoice" && <span className="text-xs text-slate-400">No invoice entered</span>}
                    </td>
                    <td className="px-5 py-2 text-right">
                      {row.invoice_total_usd !== null && (
                        <button
                          type="button"
                          className="text-xs text-slate-500 underline"
                          onClick={() => remove(row)}
                          aria-label={`Remove the ${row.provider} invoice total for ${monthLabel(row.month)}`}
                        >
                          Remove
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}
    </div>
  );
}

export default function ReconciliationPage() {
  return (
    <EnterpriseLayout>
      <ReconciliationContent />
    </EnterpriseLayout>
  );
}
