"use client";

import { useEffect, useState, type FormEvent } from "react";
import { Trash2 } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { fetchApi, fetchJson } from "@/lib/api";
import { parseRevenueCsv, type RevenueRow } from "@/lib/margins";

interface Price {
  model_name: string;
  input_usd_per_million: number;
  output_usd_per_million: number;
}

const FIELD =
  "mt-1 w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus-visible:outline-2 focus-visible:outline-brand-500";
const LABEL = "block text-xs text-muted-foreground";
const money = /^\d+(\.\d{1,2})?$/;
const price = /^\d+(\.\d{1,6})?$/;
const reasonOf = (err: unknown) => (err instanceof Error ? err.message : "Could not save. Try again.");

function RevenueForm({ onSaved }: { onSaved: () => void }) {
  const [customer, setCustomer] = useState("");
  const [name, setName] = useState("");
  const [month, setMonth] = useState(() => new Date().toISOString().slice(0, 7));
  const [amount, setAmount] = useState("");
  const [message, setMessage] = useState<{ text: string; failed: boolean } | null>(null);
  const [saving, setSaving] = useState(false);

  const save = async (rows: RevenueRow[]) => {
    setSaving(true);
    try {
      const { saved } = await fetchJson<{ saved: number }>("/api/v1/margins/revenue", { method: "PUT", body: JSON.stringify({ rows }) });
      setMessage({ text: saved === 1 ? "Saved." : `Saved ${saved} rows.`, failed: false });
      onSaved();
      return true;
    } catch (err) {
      setMessage({ text: reasonOf(err), failed: true });
      return false;
    } finally {
      setSaving(false);
    }
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (await save([{ customer_id: customer.trim(), customer_name: name.trim() || null, month, revenue_usd: amount.trim() }])) setAmount("");
  };

  const upload = async (file: File) => {
    const { rows, error } = parseRevenueCsv(await file.text());
    if (error) setMessage({ text: error, failed: true });
    else await save(rows);
  };

  return (
    <form onSubmit={submit} className="panel border border-border bg-card p-5" aria-labelledby="revenue-title">
      <h2 id="revenue-title" className="text-base font-medium text-foreground">What customers pay you</h2>
      <p className="mt-0.5 text-xs text-muted-foreground">A month&apos;s amount also counts for later months, until you enter a new one. Enter 0 for a customer that left.</p>
      <div className="mt-4 grid gap-3 sm:grid-cols-2">
        <label className={LABEL}>Customer ID, as in your requests<input required className={FIELD} value={customer} maxLength={200} onChange={(e) => setCustomer(e.target.value)} /></label>
        <label className={LABEL}>Name (optional)<input className={FIELD} value={name} maxLength={255} onChange={(e) => setName(e.target.value)} /></label>
        <label className={LABEL}>Month<input required type="month" className={FIELD} value={month} onChange={(e) => setMonth(e.target.value)} /></label>
        <label className={LABEL}>Revenue that month (USD)<input required inputMode="decimal" className={FIELD} value={amount} placeholder="1200.00" onChange={(e) => setAmount(e.target.value)} /></label>
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-3">
        <Button type="submit" size="sm" loading={saving} disabled={!customer.trim() || !month || !money.test(amount.trim())}>Save revenue</Button>
        <label className="cursor-pointer rounded-full border border-border px-3 py-1.5 text-[13px] font-medium text-foreground transition-colors hover:bg-muted focus-within:outline-2 focus-within:outline-brand-500">
          Upload a CSV
          <input type="file" accept=".csv,text/csv" className="sr-only" onChange={(e) => { const file = e.target.files?.[0]; if (file) void upload(file); e.target.value = ""; }} />
        </label>
        <span className="text-xs text-muted-foreground">Columns: customer_id, month, revenue_usd, customer_name</span>
      </div>
      {message && <p role={message.failed ? "alert" : "status"} className={`mt-3 text-[13px] ${message.failed ? "text-danger-500" : "text-muted-foreground"}`}>{message.text}</p>}
    </form>
  );
}

function PriceForm({ onSaved }: { onSaved: () => void }) {
  const [prices, setPrices] = useState<Price[]>([]);
  const [model, setModel] = useState("");
  const [input, setInput] = useState("");
  const [output, setOutput] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let cancelled = false;
    fetchJson<Price[]>("/api/v1/margins/prices")
      .then((found) => !cancelled && setPrices(found))
      .catch((err) => !cancelled && setError(reasonOf(err)));
    return () => { cancelled = true; };
  }, [version]);

  const changed = () => { setError(null); setVersion((v) => v + 1); onSaved(); };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    try {
      await fetchJson("/api/v1/margins/prices", {
        method: "PUT",
        body: JSON.stringify({ model_name: model.trim(), input_usd_per_million: input.trim(), output_usd_per_million: output.trim() }),
      });
      setModel(""); setInput(""); setOutput("");
      changed();
    } catch (err) {
      setError(reasonOf(err));
    }
  };

  const remove = async (name: string) => {
    const res = await fetchApi(`/api/v1/margins/prices?${new URLSearchParams({ model_name: name })}`, { method: "DELETE" });
    if (res.ok) changed();
    else setError("Could not remove the price. Only team admins can.");
  };

  return (
    <form onSubmit={submit} className="panel border border-border bg-card p-5" aria-labelledby="prices-title">
      <h2 id="prices-title" className="text-base font-medium text-foreground">What API models cost you</h2>
      <p className="mt-0.5 text-xs text-muted-foreground">For models you call from a provider and pay per token. Models without a price here count as running on your own GPUs.</p>
      <div className="mt-4 grid gap-3 sm:grid-cols-3">
        <label className={LABEL}>Model, as in your requests<input required className={FIELD} value={model} maxLength={255} onChange={(e) => setModel(e.target.value)} /></label>
        <label className={LABEL}>USD per million input tokens<input required inputMode="decimal" className={FIELD} value={input} onChange={(e) => setInput(e.target.value)} /></label>
        <label className={LABEL}>USD per million output tokens<input required inputMode="decimal" className={FIELD} value={output} onChange={(e) => setOutput(e.target.value)} /></label>
      </div>
      <Button type="submit" size="sm" className="mt-4" disabled={!model.trim() || !price.test(input.trim()) || !price.test(output.trim())}>Save price</Button>
      {error && <p role="alert" className="mt-3 text-[13px] text-danger-500">{error}</p>}
      {prices.length > 0 && (
        <ul className="mt-4 divide-y divide-border border-t border-border text-[13px]">
          {prices.map((p) => (
            <li key={p.model_name} className="flex items-center justify-between gap-3 py-2">
              <span className="truncate text-foreground">{p.model_name}</span>
              <span className="ml-auto tabular-nums text-muted-foreground">${p.input_usd_per_million} in, ${p.output_usd_per_million} out</span>
              <button type="button" aria-label={`Remove the price of ${p.model_name}`} onClick={() => remove(p.model_name)} className="rounded-md p-1.5 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"><Trash2 aria-hidden="true" className="h-3.5 w-3.5" /></button>
            </li>
          ))}
        </ul>
      )}
    </form>
  );
}

export function MarginInputs({ onSaved }: { onSaved: () => void }) {
  return <div className="grid gap-3 xl:grid-cols-2"><RevenueForm onSaved={onSaved} /><PriceForm onSaved={onSaved} /></div>;
}
