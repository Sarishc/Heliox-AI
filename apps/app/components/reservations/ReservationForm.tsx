"use client";

import { useState, type FormEvent } from "react";
import { Button } from "@/components/ui/Button";

const FIELD =
  "mt-1 w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground focus-visible:outline-2 focus-visible:outline-brand-500";
const LABEL = "block text-xs text-muted-foreground";
const EMPTY = { name: "", provider: "", gpu_type: "", gpu_count: "", usd_per_gpu_hour: "", starts_on: "", ends_on: "" };

export type NewReservation = Omit<typeof EMPTY, "gpu_count"> & { gpu_count: number };

export function ReservationForm({ saving, onAdd }: { saving: boolean; onAdd: (reservation: NewReservation) => Promise<boolean> }) {
  const [values, setValues] = useState(EMPTY);
  const set = (name: keyof typeof EMPTY) => (event: { target: { value: string } }) => setValues((now) => ({ ...now, [name]: event.target.value }));
  const backwards = values.starts_on !== "" && values.ends_on !== "" && values.ends_on < values.starts_on;

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!backwards && (await onAdd({ ...values, gpu_count: Number(values.gpu_count) }))) setValues(EMPTY);
  };

  return (
    <form onSubmit={submit} aria-labelledby="add-reservation" className="panel border border-border bg-card p-5">
      <h2 id="add-reservation" className="text-base font-medium text-foreground">Add a reservation</h2>
      <p className="mt-0.5 max-w-3xl text-xs text-muted-foreground">Any GPUs you pay for whether you use them or not. Reservations in a FOCUS bill, such as the Nebius export, appear here by themselves.</p>
      <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <label className={LABEL}>Name<input required maxLength={200} className={FIELD} value={values.name} placeholder="Training block" onChange={set("name")} /></label>
        <label className={LABEL}>Cloud<input required maxLength={100} list="reservation-clouds" className={FIELD} value={values.provider} placeholder="aws" onChange={set("provider")} /></label>
        <label className={LABEL}>GPU<input required maxLength={100} className={FIELD} value={values.gpu_type} placeholder="H100" onChange={set("gpu_type")} /></label>
        <label className={LABEL}>Number of GPUs<input required type="number" min={1} max={100000} step={1} className={FIELD} value={values.gpu_count} onChange={set("gpu_count")} /></label>
        <label className={LABEL}>Price per GPU-hour (USD)<input required type="number" min={0.000001} max={1000} step="any" className={FIELD} value={values.usd_per_gpu_hour} placeholder="2.60" onChange={set("usd_per_gpu_hour")} /></label>
        <label className={LABEL}>First day<input required type="date" className={FIELD} value={values.starts_on} onChange={set("starts_on")} /></label>
        <label className={LABEL}>Last day<input required type="date" className={FIELD} value={values.ends_on} aria-invalid={backwards} aria-describedby={backwards ? "dates-error" : undefined} onChange={set("ends_on")} /></label>
        <div className="flex items-end"><Button type="submit" loading={saving}>Add reservation</Button></div>
      </div>
      {backwards && <p id="dates-error" role="alert" className="mt-3 text-[13px] text-danger-500">The last day is before the first day.</p>}
      <datalist id="reservation-clouds">{["aws", "gcp", "azure", "nebius", "coreweave"].map((cloud) => <option key={cloud} value={cloud} />)}</datalist>
    </form>
  );
}
