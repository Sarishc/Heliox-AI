"use client";

/**
 * Cost CSV upload for team admins (HLX-081).
 * Valid rows are stored; bad rows are listed with their row number and reason.
 */

import { useState } from "react";
import { Upload } from "lucide-react";
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { fetchApi } from "@/lib/api";

interface RejectedRow {
  row: number;
  reason: string;
}

interface CsvImportResult {
  imported: number;
  updated: number;
  rejected: RejectedRow[];
  rejected_count: number;
  refunds_left_out_usd?: number;
}

export default function CostCsvUploadCard() {
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<CsvImportResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [errorRows, setErrorRows] = useState<RejectedRow[]>([]);

  async function upload() {
    if (!file) return;
    setBusy(true);
    setResult(null);
    setError(null);
    setErrorRows([]);
    try {
      const form = new FormData();
      form.append("file", file);
      const response = await fetchApi("/api/v1/costs/import-csv", { method: "POST", body: form });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) {
        setError(body?.message ?? body?.detail ?? response.statusText);
        setErrorRows(Array.isArray(body?.rejected) ? body.rejected : []);
        return;
      }
      setResult(body as CsvImportResult);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Upload failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div data-testid="csv-upload-card">
      <Card>
        <CardHeader>
          <CardTitle>Upload cost CSV</CardTitle>
          <CardDescription>
            No cloud API access? Upload daily costs as a CSV with the columns{" "}
            <code>date,provider,gpu_type,cost_usd</code> (date as YYYY-MM-DD), or upload a FOCUS bill from any cloud as it is.
            A large bill can be compressed as .gz.
            Costs must be in US dollars: other currencies are refused. Re-uploading the same file
            does not double count, but it replaces any existing figure for the same day, provider and GPU type.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="flex flex-wrap items-center gap-3">
            <input
              type="file"
              className="min-w-0 max-w-full"
              accept=".csv,.gz,text/csv,application/gzip"
              aria-label="Cost CSV file"
              disabled={busy}
              onChange={(e) => {
                // The last outcome describes the previous file
                setFile(e.target.files?.[0] ?? null);
                setResult(null);
                setError(null);
                setErrorRows([]);
              }}
            />
            <Button variant="primary" icon={<Upload className="w-4 h-4" />} onClick={upload} disabled={!file || busy}>
              {busy ? "Uploading..." : "Upload"}
            </Button>
          </div>
          {error && (
            <p role="alert" className="mt-3 text-sm text-red-600">
              {error}
            </p>
          )}
          {result && (
            <p role="status" className="mt-3 text-sm text-foreground">
              Imported {result.imported} new rows, updated {result.updated}, rejected {result.rejected_count}.
            </p>
          )}
          {result?.refunds_left_out_usd ? (
            <p className="mt-2 text-sm text-muted-foreground">
              Some days had more refunds than costs. Heliox can&apos;t store a negative day, so its total is $
              {result.refunds_left_out_usd.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} higher
              than your bill.
            </p>
          ) : null}
          {(result?.rejected.length || errorRows.length) ? (
            <ul className="mt-2 text-sm text-muted-foreground list-disc pl-5" data-testid="csv-rejected-rows">
              {(result?.rejected ?? errorRows).map((r, i) => (
                <li key={i}>
                  {r.row > 0 ? `Row ${r.row}` : "Row"}: {r.reason}
                </li>
              ))}
            </ul>
          ) : null}
          {result && result.rejected_count > result.rejected.length && (
            <p className="mt-2 text-sm text-muted-foreground">
              Showing the first {result.rejected.length} of {result.rejected_count} rejected rows.
            </p>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
