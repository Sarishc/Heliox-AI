"use client";

import { useState } from "react";
import { ChevronDown } from "lucide-react";
import { Badge } from "@/components/ui/Badge";
import { usd } from "@/lib/overview";
import { STATUS, type CustomerMargin } from "@/lib/margins";

/** What a customer pays above what it costs, on one scale for all customers. */
function PaidAndCost({ customer, scale }: { customer: CustomerMargin; scale: number }) {
  const width = (value: number) => `${Math.max((value / scale) * 100, value > 0 ? 0.5 : 0)}%`;
  return (
    <div aria-hidden="true" className="space-y-1">
      <div className="h-2 rounded-r-[4px] bg-brand-500 motion-safe:transition-[width] motion-safe:duration-500" style={{ width: width(customer.revenue_usd ?? 0) }} />
      <div className="h-2 rounded-r-[4px] bg-foreground/35 motion-safe:transition-[width] motion-safe:duration-500" style={{ width: width(customer.cost_usd) }} />
    </div>
  );
}

function Row({ customer, scale }: { customer: CustomerMargin; scale: number }) {
  const [open, setOpen] = useState(false);
  const status = STATUS[customer.status];
  const id = `customer-${customer.customer_id}`;
  return (
    <li data-customer={customer.customer_id} className="border-t border-border first:border-t-0">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen(!open)}
        className="grid w-full grid-cols-[1fr_auto] items-center gap-x-5 gap-y-2 px-5 py-3.5 text-left transition-colors hover:bg-muted/60 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-brand-500 lg:grid-cols-[minmax(150px,1.1fr)_minmax(160px,2fr)_100px_100px_120px_130px_16px]"
      >
        <span className="min-w-0">
          <span className="block truncate text-sm font-medium text-foreground">{customer.name}</span>
          <span className="block text-xs tabular-nums text-muted-foreground">{customer.requests.toLocaleString("en-US")} requests</span>
        </span>
        <span className="order-3 col-span-2 lg:order-none lg:col-span-1"><PaidAndCost customer={customer} scale={scale} /></span>
        <span className="hidden text-right text-sm tabular-nums text-foreground lg:block">
          <span className="sr-only">Pays </span>{customer.revenue_usd === null ? "Not set" : usd(customer.revenue_usd)}
        </span>
        <span className="hidden text-right text-sm tabular-nums text-foreground lg:block"><span className="sr-only">Costs </span>{usd(customer.cost_usd)}</span>
        <span className="text-right text-sm font-medium tabular-nums text-foreground">
          <span className="sr-only">Profit </span>{customer.margin_usd === null ? "Unknown" : usd(customer.margin_usd)}
          {customer.margin_pct !== null && <span className="block text-xs font-normal text-muted-foreground">{customer.margin_pct}%</span>}
        </span>
        <span className="hidden justify-self-end lg:block"><Badge variant={status.badge} size="sm">{status.label}</Badge></span>
        <ChevronDown aria-hidden="true" className={`hidden h-4 w-4 text-muted-foreground transition-transform lg:block ${open ? "rotate-180" : ""}`} />
      </button>
      {open && (
        <div id={id} className="grid gap-x-10 gap-y-3 bg-muted/40 px-5 py-4 text-[13px] sm:grid-cols-2">
          <dl className="space-y-1.5">
            <div className="flex justify-between gap-4"><dt className="text-muted-foreground">Status</dt><dd className="text-foreground">{status.label}</dd></div>
            <div className="flex justify-between gap-4"><dt className="text-muted-foreground">Pays in this period</dt><dd className="tabular-nums text-foreground">{customer.revenue_usd === null ? "Not set" : usd(customer.revenue_usd)}</dd></div>
            <div className="flex justify-between gap-4"><dt className="text-muted-foreground">Your GPUs</dt><dd className="tabular-nums text-foreground">{usd(customer.gpu_cost_usd)}</dd></div>
            <div className="flex justify-between gap-4"><dt className="text-muted-foreground">API models</dt><dd className="tabular-nums text-foreground">{usd(customer.api_cost_usd)}</dd></div>
          </dl>
          <dl className="space-y-1.5">
            {customer.models.map((model) => (
              <div key={model.model_name} className="flex justify-between gap-4">
                <dt className="truncate text-muted-foreground">{model.model_name}</dt>
                <dd className="tabular-nums text-foreground">{usd(model.cost_usd)}</dd>
              </div>
            ))}
          </dl>
        </div>
      )}
    </li>
  );
}

export function CustomerList({ customers }: { customers: CustomerMargin[] }) {
  const scale = Math.max(1, ...customers.flatMap((c) => [c.revenue_usd ?? 0, c.cost_usd]));
  return (
    <section aria-labelledby="customers-title" className="panel overflow-hidden border border-border bg-card">
      <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-4">
        <h2 id="customers-title" className="text-base font-medium text-foreground">What each customer pays and costs</h2>
        <p className="flex items-center gap-4 text-xs text-muted-foreground">
          <span className="flex items-center gap-1.5"><span aria-hidden="true" className="h-2 w-4 rounded-r-[3px] bg-brand-500" />Pays</span>
          <span className="flex items-center gap-1.5"><span aria-hidden="true" className="h-2 w-4 rounded-r-[3px] bg-foreground/35" />Costs</span>
        </p>
      </div>
      <div aria-hidden="true" className="hidden grid-cols-[minmax(150px,1.1fr)_minmax(160px,2fr)_100px_100px_120px_130px_16px] gap-x-5 border-t border-border px-5 py-2 text-xs text-muted-foreground lg:grid">
        <span>Customer</span><span /><span className="text-right">Pays</span><span className="text-right">Costs</span><span className="text-right">Profit</span>
      </div>
      <ul className="border-t border-border">
        {customers.map((customer) => <Row key={customer.customer_id} customer={customer} scale={scale} />)}
      </ul>
    </section>
  );
}
