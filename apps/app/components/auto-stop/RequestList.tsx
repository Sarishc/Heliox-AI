"use client";

import { useState, type ReactNode } from "react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/Modal";
import { detail, gpusOf, STATUS, type StopRequest } from "@/lib/auto-stop";
import { usd } from "@/lib/overview";

export type Decision = "approve" | "decline" | "start";

function Row({ request, actions }: { request: StopRequest; actions?: ReactNode }) {
  const status = STATUS[request.status];
  return (
    <li data-request={request.name} className="grid items-center gap-x-5 gap-y-3 border-t border-border px-5 py-4 first:border-t-0 lg:grid-cols-[minmax(200px,1.4fr)_minmax(180px,1.6fr)_120px_110px_auto]">
      <div className="min-w-0">
        <p className="truncate text-sm font-medium text-foreground">{request.name}</p>
        <p className="truncate text-xs text-muted-foreground">{request.namespace} on {request.cluster}</p>
      </div>
      <div className="min-w-0 text-[13px]">
        <p className="text-foreground">{gpusOf(request)}</p>
        <p className="text-xs text-muted-foreground">{detail(request)}</p>
      </div>
      <p className="text-sm tabular-nums text-foreground lg:text-right">
        {request.hourly_usd === null ? <span className="text-xs text-muted-foreground">Price not known</span> : <>{usd(request.hourly_usd, 2)}<span className="text-xs text-muted-foreground"> an hour</span></>}
      </p>
      <p className="text-sm tabular-nums text-foreground lg:text-right">
        {request.saved_usd !== null && <>{usd(request.saved_usd)}<span className="text-xs text-muted-foreground"> saved</span></>}
      </p>
      <div className="flex flex-wrap items-center gap-2 lg:min-w-[210px] lg:justify-end">{actions ?? <Badge variant={status.badge} size="sm">{status.label}</Badge>}</div>
    </li>
  );
}

function Section({ title, about, children }: { title: string; about?: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="panel overflow-hidden border border-border bg-card">
      <div className="px-5 py-4">
        <h2 className="text-base font-medium text-foreground">{title}</h2>
        {about && <p className="mt-0.5 text-xs text-muted-foreground">{about}</p>}
      </div>
      <ul className="border-t border-border">{children}</ul>
    </section>
  );
}

export function RequestList({ waiting, stopped, past, canManage, busy, onDecide }: {
  waiting: StopRequest[];
  stopped: StopRequest[];
  past: StopRequest[];
  canManage: boolean;
  busy: string | null;
  onDecide: (request: StopRequest, decision: Decision) => Promise<void>;
}) {
  const [asking, setAsking] = useState<StopRequest | null>(null);
  return (
    <>
      {waiting.length > 0 && (
        <Section title="Idle now" about={canManage ? "Stop them, or keep them running and Heliox won't ask again for a day." : "A team admin decides whether to stop these."}>
          {waiting.map((r) => (
            <Row key={r.id} request={r} actions={canManage ? (
              <>
                <Button size="sm" variant="outline" disabled={busy !== null} onClick={() => void onDecide(r, "decline")} aria-label={`Keep ${r.name} running`}>Keep running</Button>
                <Button size="sm" disabled={busy !== null} onClick={() => setAsking(r)} aria-label={`Stop ${r.name}`}>Stop</Button>
              </>
            ) : undefined} />
          ))}
        </Section>
      )}
      {stopped.length > 0 && (
        <Section title="Stopped">
          {stopped.map((r) => (
            <Row key={r.id} request={r} actions={canManage && r.status === "stopped" ? (
              <Button size="sm" variant="outline" loading={busy === r.id} disabled={busy !== null} onClick={() => void onDecide(r, "start")} aria-label={`Start ${r.name} again`}>Start again</Button>
            ) : undefined} />
          ))}
        </Section>
      )}
      {past.length > 0 && <Section title="Earlier">{past.map((r) => <Row key={r.id} request={r} />)}</Section>}
      <ConfirmDialog
        isOpen={asking !== null}
        onClose={() => setAsking(null)}
        onConfirm={() => { if (asking) void onDecide(asking, "approve").then(() => setAsking(null)); }}
        title={`Stop ${asking?.name ?? ""}?`}
        message={`${asking?.kind ?? ""} ${asking?.name ?? ""} in ${asking?.namespace ?? ""} on ${asking?.cluster ?? ""} goes to zero replicas. Anything it keeps only in memory is lost. Heliox checks once more that its GPUs are idle, and you can start it again here.`}
        confirmText="Stop"
        cancelText="Cancel"
        loading={busy !== null}
      />
    </>
  );
}
