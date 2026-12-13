"use client";

import { useEffect, useState } from "react";
import { EnterpriseLayout } from "@/components/layout/EnterpriseLayout";
import { fetchJson } from "@/lib/api";

// HLX-083: ingest requests the team's API keys sent that Heliox refused, with the reasons, for admins.

interface RejectionReason {
  field: string;
  message: string;
}

interface IngestRejection {
  id: string;
  received_at: string;
  endpoint: string;
  key_name: string;
  api_key_id: string | null;
  rejected_count: number;
  reasons: RejectionReason[];
}

interface IngestRejectionList {
  items: IngestRejection[];
  kept_per_team: number;
}

const when = (iso: string) => new Date(iso).toLocaleString();

function IngestionErrorsContent() {
  const [data, setData] = useState<IngestRejectionList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let cancelled = false;
    fetchJson<IngestRejectionList>("/api/v1/ingestion/errors?limit=200")
      .then((res) => {
        if (cancelled) return;
        setData(res);
        setError(null);
      })
      .catch((err) => {
        if (cancelled) return;
        const message = err instanceof Error ? err.message : "";
        setError(
          /insufficient role|not a member/i.test(message)
            ? "Only team owners and admins can see the ingestion error log."
            : message || "Unable to load the ingestion error log."
        );
      });
    return () => {
      cancelled = true;
    };
  }, [version]);

  return (
    <div className="space-y-6">
      <div>
        <p className="text-xs uppercase tracking-wide text-slate-500">Ingestion errors</p>
        <h1 className="text-2xl font-semibold text-slate-900">Data Heliox refused</h1>
        <p className="mt-2 text-sm text-slate-500">
          Each row is one request from your API keys that Heliox could not accept, with the field and the reason, so
          you can fix the sender. The values you sent are not stored.
          {data ? ` The newest ${data.kept_per_team} are kept.` : ""}
        </p>
      </div>

      {error && (
        <div className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-800" role="alert">
          {error}
        </div>
      )}

      {!data && !error && <p className="text-sm text-slate-500">Loading…</p>}

      {data && data.items.length === 0 && (
        <div className="rounded-2xl border border-slate-200 bg-white p-6 text-sm text-slate-600" data-testid="empty-state">
          <p className="font-medium text-slate-900">Nothing refused.</p>
          <p className="mt-1">
            Every request your API keys sent was accepted. If data is missing from the dashboard, check that your
            pipeline is sending it under Settings → Integrations.
          </p>
        </div>
      )}

      {data && data.items.length > 0 && (
        <div className="overflow-x-auto rounded-2xl border border-slate-200 bg-white shadow-sm">
          <table className="min-w-full text-sm">
            <caption className="sr-only">Rejected ingestion requests, newest first</caption>
            <thead className="bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
              <tr>
                <th scope="col" className="px-4 py-3">Received</th>
                <th scope="col" className="px-4 py-3">Endpoint</th>
                <th scope="col" className="px-4 py-3">API key</th>
                <th scope="col" className="px-4 py-3 text-right">Records refused</th>
                <th scope="col" className="px-4 py-3">Why</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {data.items.map((item) => (
                <tr key={item.id} className="align-top" data-testid="rejection-row">
                  <td className="whitespace-nowrap px-4 py-3 text-slate-600">{when(item.received_at)}</td>
                  <td className="whitespace-nowrap px-4 py-3 font-mono text-xs text-slate-700">{item.endpoint}</td>
                  <td className="px-4 py-3 text-slate-700">
                    {item.key_name}
                    {item.api_key_id === null && <span className="ml-1 text-xs text-slate-400">(deleted)</span>}
                  </td>
                  <td className="px-4 py-3 text-right tabular-nums text-slate-900">{item.rejected_count}</td>
                  <td className="px-4 py-3">
                    <ul className="space-y-1">
                      {item.reasons.map((r, i) => (
                        <li key={i}>
                          <span className="font-mono text-xs text-slate-500">{r.field}</span>{" "}
                          <span className="text-slate-800">{r.message}</span>
                        </li>
                      ))}
                    </ul>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <button
        type="button"
        onClick={() => setVersion((v) => v + 1)}
        className="rounded-lg border border-slate-200 px-3 py-2 text-sm text-slate-700 hover:bg-slate-50"
      >
        Refresh
      </button>
    </div>
  );
}

export default function IngestionErrorsPage() {
  return (
    <EnterpriseLayout>
      <IngestionErrorsContent />
    </EnterpriseLayout>
  );
}
