"use client";

import { useState } from "react";
import { Button } from "@/components/ui/Button";
import type { AutoStop } from "@/lib/auto-stop";

const CHOICES = [[30, "30 minutes"], [60, "1 hour"], [120, "2 hours"], [240, "4 hours"], [480, "8 hours"], [1440, "1 day"]] as const;
const INSTALL = `helm upgrade heliox charts/heliox --reuse-values \\
  --set agent.cluster=my-cluster \\
  --set agent.autoStop.enabled=true \\
  --set 'agent.autoStop.namespaces={research}'`;

function Check({ done, children }: { done: boolean; children: React.ReactNode }) {
  return (
    <li className="flex items-baseline gap-2.5">
      <span aria-hidden="true" className={`h-2 w-2 shrink-0 rounded-full ${done ? "bg-success-500" : "border border-foreground/50"}`} />
      <span className="text-[13px] text-foreground"><span className="sr-only">{done ? "Done: " : "To do: "}</span>{children}</span>
    </li>
  );
}

export function AutoStopSettings({ state, sample, saving, onSave }: {
  state: AutoStop;
  sample: boolean;
  saving: boolean;
  onSave: (settings: { enabled: boolean; idle_minutes: number }) => void;
}) {
  const [minutes, setMinutes] = useState(state.idle_minutes);
  const enabled = state.enabled && !sample;
  const known = CHOICES.some(([value]) => value === minutes);
  return (
    <section aria-labelledby="auto-stop-setup" className="panel border border-border bg-card p-5">
      <h2 id="auto-stop-setup" className="text-base font-medium text-foreground">Setup</h2>
      <div className="mt-4 grid gap-x-10 gap-y-6 lg:grid-cols-2">
        <div className="min-w-0">
          <ul className="space-y-2.5">
            <Check done={state.machines_reporting > 0}>{state.machines_reporting > 0 ? `${state.machines_reporting === 1 ? "1 GPU machine reports" : `${state.machines_reporting} GPU machines report`} how long it is idle` : "No GPU machine reports its idle time yet"}</Check>
            <Check done={state.controller_connected}>{state.controller_connected ? "The controller in your cluster is connected" : state.controller_seen_at ? "The controller in your cluster stopped reporting" : "The controller in your cluster is not connected yet"}</Check>
            <Check done={enabled}>{enabled ? "Auto-stop is on" : "Auto-stop is off"}</Check>
          </ul>
          {state.can_manage && !sample && (
            <div className="mt-5 flex flex-wrap items-end gap-3">
              <label className="block text-xs text-muted-foreground">
                Ask after GPUs are idle for
                <select value={minutes} onChange={(e) => setMinutes(Number(e.target.value))} className="mt-1 block rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus-visible:outline-2 focus-visible:outline-brand-500">
                  {!known && <option value={minutes}>{minutes} minutes</option>}
                  {CHOICES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                </select>
              </label>
              {!enabled && <Button loading={saving} onClick={() => onSave({ enabled: true, idle_minutes: minutes })}>Turn on auto-stop</Button>}
              {enabled && <Button variant="outline" loading={saving} disabled={minutes === state.idle_minutes} onClick={() => onSave({ enabled: true, idle_minutes: minutes })}>Save</Button>}
              {enabled && <Button variant="ghost" disabled={saving} onClick={() => onSave({ enabled: false, idle_minutes: minutes })}>Turn off</Button>}
            </div>
          )}
          {sample && <p className="mt-5 text-[13px] text-muted-foreground">These are made-up workloads, so you can try the buttons. Remove the sample data to set this up for your own cluster.</p>}
        </div>
        <div className="min-w-0">
          <p className="text-[13px] text-muted-foreground">Add this to the Heliox agent in your Kubernetes cluster. It may only change how many replicas run, and only in the namespaces you name.</p>
          <pre tabIndex={0} aria-label="Install command" className="mt-3 overflow-x-auto rounded-lg border border-border bg-background p-4 text-xs leading-relaxed text-foreground"><code>{INSTALL}</code></pre>
          <p className="mt-3 text-[13px] text-muted-foreground">To protect a workload, annotate it with <code className="break-all text-foreground">heliox.ai/auto-stop: &quot;never&quot;</code>.</p>
        </div>
      </div>
    </section>
  );
}
