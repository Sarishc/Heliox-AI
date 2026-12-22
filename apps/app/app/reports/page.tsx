"use client";

import { useEffect, useMemo, useState } from "react";
import { format, subDays } from "date-fns";
import { LoadError, reasonOf } from "@/components/ui/LoadError";
import { EnterpriseLayout } from "@/components/layout/EnterpriseLayout";
import { errorMessage, fetchApi, fetchJson } from "@/lib/api";

type ReportSection =
  | "overview_kpis"
  | "daily_spend"
  | "idle_waste"
  | "top_models"
  | "top_recommendations";

interface ReportConfig {
  start_date: string;
  end_date: string;
  /** Only on reports saved before filters were removed. They were never applied. */
  filters?: Record<string, string | null>;
  sections: ReportSection[];
}

interface SavedReport {
  id: string;
  team_id: string;
  name: string;
  description?: string | null;
  config: ReportConfig;
  created_at: string;
  updated_at: string;
}

interface ShareLink {
  id: string;
  created_at: string;
  expires_at: string;
}

interface ShareResponse extends ShareLink {
  share_url: string;
}

const SECTION_OPTIONS: { id: ReportSection; label: string }[] = [
  { id: "overview_kpis", label: "Overview KPIs" },
  { id: "daily_spend", label: "Daily Spend" },
  { id: "idle_waste", label: "Idle Waste" },
  { id: "top_models", label: "Top Models" },
  { id: "top_recommendations", label: "Top Recommendations" },
];

function daysAgo(days: number) {
  return format(subDays(new Date(), days), "yyyy-MM-dd"); // the person's own date, not UTC's
}

function ReportsContent() {
  const [reports, setReports] = useState<SavedReport[]>([]);
  const [loading, setLoading] = useState(true);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [startDate, setStartDate] = useState(daysAgo(6));
  const [endDate, setEndDate] = useState(daysAgo(0));
  const [sections, setSections] = useState<ReportSection[]>([
    "overview_kpis",
    "daily_spend",
    "idle_waste",
    "top_models",
    "top_recommendations",
  ]);
  const [shareExpiry, setShareExpiry] = useState("7");
  const [shareLink, setShareLink] = useState<{ id: string; url: string } | null>(null);
  // The report whose share links are listed, and those links
  const [sharing, setSharing] = useState<{ report: SavedReport; links: ShareLink[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loadFailure, setLoadFailure] = useState<{ reason: string | null } | null>(null);

  /** Runs an action and shows why it failed, if it does. */
  const attempt = async (what: string, action: () => Promise<void>) => {
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(`${what}. ${err instanceof Error ? err.message : ""}`.trim());
    }
  };

  /** Fetch the saved reports and show them, or why they could not load. */
  const showReports = () =>
    fetchJson<SavedReport[]>("/api/v1/reports")
      .then(setReports, (err) => setLoadFailure({ reason: reasonOf(err) }))
      .finally(() => setLoading(false));

  const loadReports = async () => {
    setLoading(true);
    setLoadFailure(null);
    await showReports();
  };

  useEffect(() => {
    void showReports(); // loading already starts true
  }, []);

  const resetForm = () => {
    setEditingId(null);
    setName("");
    setDescription("");
    setStartDate(daysAgo(6));
    setEndDate(daysAgo(0));
    setSections([
      "overview_kpis",
      "daily_spend",
      "idle_waste",
      "top_models",
      "top_recommendations",
    ]);
  };

  const buildConfig = (): ReportConfig => ({
    start_date: startDate,
    end_date: endDate,
    sections,
  });

  const handleSave = async () => {
    const payload = {
      name,
      description: description || null,
      config: buildConfig(),
    };
    if (!name.trim()) {
      setError("Give the report a name first.");
      return;
    }
    if (editingId) {
      await fetchJson(`/api/v1/reports/${editingId}`, {
        method: "PUT",
        body: JSON.stringify(payload),
      });
    } else {
      await fetchJson("/api/v1/reports", {
        method: "POST",
        body: JSON.stringify(payload),
      });
    }
    await loadReports();
    resetForm();
  };

  const handleEdit = (report: SavedReport) => {
    setEditingId(report.id);
    setName(report.name);
    setDescription(report.description ?? "");
    setStartDate(report.config.start_date);
    setEndDate(report.config.end_date);
    setSections(report.config.sections ?? []);
  };

  const handleDelete = async (reportId: string) => {
    if (!window.confirm("Delete this report? Its share links stop working too.")) return;
    await fetchJson(`/api/v1/reports/${reportId}`, { method: "DELETE" });
    if (sharing?.report.id === reportId) setSharing(null);
    if (editingId === reportId) resetForm();
    await loadReports();
  };

  const handleRun = async (reportId: string, fileType: "csv" | "pdf") => {
    const run = await fetchJson<{ id: string }>(`/api/v1/reports/${reportId}/run`, {
      method: "POST",
      body: JSON.stringify({ file_type: fileType }),
    });
    const response = await fetchApi(`/api/v1/reports/runs/${run.id}/download`);
    if (!response.ok) throw new Error(await errorMessage(response, response.statusText));
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = `report-${run.id}.${fileType}`;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 10_000); // some browsers still read it after the click
  };

  const showSharing = async (report: SavedReport) => {
    const links = await fetchJson<ShareLink[]>(`/api/v1/reports/${report.id}/share`);
    setSharing({ report, links });
  };

  const handleShare = async (report: SavedReport) => {
    const created = await fetchJson<ShareResponse>(`/api/v1/reports/${report.id}/share`, {
      method: "POST",
      body: JSON.stringify({ expires_in_days: Number(shareExpiry) || undefined }),
    });
    setShareLink({ id: created.id, url: created.share_url });
    await attempt("The link was created, but the list couldn't be refreshed", () => showSharing(report));
  };

  const handleRevoke = async (report: SavedReport, linkId: string) => {
    await fetchJson(`/api/v1/reports/${report.id}/share/${linkId}`, { method: "DELETE" });
    if (shareLink?.id === linkId) setShareLink(null);
    await showSharing(report);
  };

  const formTitle = useMemo(
    () => (editingId ? "Edit saved report" : "Create a saved report"),
    [editingId]
  );

  return (
    <div className="space-y-8">
      <div>
        <p className="text-xs uppercase tracking-wide text-slate-500">Reports</p>
        <h1 className="text-2xl font-semibold text-slate-900">Saved Reports & Exports</h1>
        <p className="mt-2 text-sm text-slate-500">
          Build board-ready reports, export CSV/PDF, and create share links.
        </p>
      </div>

      {error && (
        <p role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">
          {error}
        </p>
      )}

      <div className="grid gap-6 lg:grid-cols-[1.2fr_1fr]">
        <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
          <h2 className="text-lg font-semibold text-slate-900 mb-4">{formTitle}</h2>
          <div className="grid gap-4">
            <input
              className="w-full rounded-lg border border-slate-200 px-3 py-2 text-sm"
              aria-label="Report name"
              placeholder="Report name"
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
            <textarea
              className="w-full rounded-lg border border-slate-200 px-3 py-2 text-sm"
              aria-label="Description (optional)"
              placeholder="Description (optional)"
              value={description}
              onChange={(event) => setDescription(event.target.value)}
            />
            <div className="grid gap-3 md:grid-cols-2">
              <label className="text-sm text-slate-600">
                Start date
                <input
                  type="date"
                  className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm"
                  value={startDate}
                  onChange={(event) => setStartDate(event.target.value)}
                />
              </label>
              <label className="text-sm text-slate-600">
                End date
                <input
                  type="date"
                  className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm"
                  value={endDate}
                  onChange={(event) => setEndDate(event.target.value)}
                />
              </label>
            </div>
            <div>
              <p className="text-sm font-medium text-slate-700">Sections</p>
              <div className="mt-2 grid gap-2 md:grid-cols-2">
                {SECTION_OPTIONS.map((section) => (
                  <label key={section.id} className="flex items-center gap-2 text-sm text-slate-600">
                    <input
                      type="checkbox"
                      checked={sections.includes(section.id)}
                      onChange={(event) => {
                        if (event.target.checked) {
                          setSections((prev) => [...prev, section.id]);
                        } else {
                          setSections((prev) => prev.filter((item) => item !== section.id));
                        }
                      }}
                    />
                    {section.label}
                  </label>
                ))}
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <button
                className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white"
                onClick={() => attempt("Couldn't save the report", handleSave)}
              >
                {editingId ? "Update report" : "Save report"}
              </button>
              {editingId && (
                <button
                  className="rounded-lg border border-slate-200 px-4 py-2 text-sm font-medium"
                  onClick={resetForm}
                >
                  Cancel edit
                </button>
              )}
            </div>
          </div>
        </div>

        <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
          <h2 className="text-lg font-semibold text-slate-900 mb-4">Share link</h2>
          <div className="space-y-3 text-sm text-slate-600">
            <label className="block">
              Expiry (days)
              <input
                type="number"
                min={1}
                max={90}
                className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm"
                value={shareExpiry}
                onChange={(event) => setShareExpiry(event.target.value)}
              />
            </label>
            {shareLink ? (
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs">
                <p className="font-semibold text-slate-700">Copy this now: it isn&apos;t shown again</p>
                <p className="break-all text-slate-600">{shareLink.url}</p>
              </div>
            ) : (
              <p className="text-slate-500">Create a share link from a report in the list.</p>
            )}
            {sharing && (
              <div>
                <p className="font-medium text-slate-700">Active links to {sharing.report.name}</p>
                {sharing.links.length === 0 && <p className="mt-1 text-slate-500">No active links.</p>}
                <ul className="mt-2 space-y-2">
                  {sharing.links.map((link) => (
                    <li key={link.id} className="flex items-center justify-between gap-3 text-xs">
                      <span>
                        Created {new Date(link.created_at).toLocaleString()}, expires{" "}
                        {new Date(link.expires_at).toLocaleDateString()}
                      </span>
                      <button
                        className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 text-rose-700"
                        onClick={() =>
                          attempt("Couldn't revoke the link", () => handleRevoke(sharing.report, link.id))
                        }
                      >
                        Revoke
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </div>
      </div>

      <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex items-center justify-between">
          <h2 className="text-lg font-semibold text-slate-900">Saved reports</h2>
          {loading && <span className="text-sm text-slate-400">Loading...</span>}
        </div>
        <div className="mt-4 space-y-4">
          {reports.map((report) => (
            <div
              key={report.id}
              className="rounded-xl border border-slate-200 bg-slate-50 p-4"
            >
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <p className="text-sm font-semibold text-slate-800">{report.name}</p>
                  <p className="text-xs text-slate-500">{report.description}</p>
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs"
                    onClick={() => attempt("Couldn't export the report", () => handleRun(report.id, "csv"))}
                  >
                    Export CSV
                  </button>
                  <button
                    className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs"
                    onClick={() => attempt("Couldn't export the report", () => handleRun(report.id, "pdf"))}
                  >
                    Export PDF
                  </button>
                  <button
                    className="rounded-lg border border-blue-200 bg-blue-50 px-3 py-1.5 text-xs text-blue-700"
                    onClick={() => attempt("Couldn't create a share link", () => handleShare(report))}
                  >
                    Create share link
                  </button>
                  <button
                    className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs"
                    onClick={() => attempt("Couldn't load the share links", () => showSharing(report))}
                  >
                    Manage links
                  </button>
                  <button
                    className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs"
                    onClick={() => handleEdit(report)}
                  >
                    Edit
                  </button>
                  <button
                    className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs text-rose-700"
                    onClick={() => attempt("Couldn't delete the report", () => handleDelete(report.id))}
                  >
                    Delete
                  </button>
                </div>
              </div>
              <div className="mt-3 text-xs text-slate-500">
                {report.config.sections.length} sections • {report.config.start_date} to{" "}
                {report.config.end_date}
              </div>
              {Object.values(report.config.filters ?? {}).some(Boolean) && (
                <p className="mt-2 text-xs text-amber-700">
                  This report covers all of your team&apos;s spend: its saved{" "}
                  {Object.entries(report.config.filters ?? {})
                    .filter(([, value]) => value)
                    .map(([key, value]) => `${key} filter (${value})`)
                    .join(" and ")}{" "}
                  isn&apos;t applied. Edit and save the report to remove it.
                </p>
              )}
            </div>
          ))}
          {loadFailure && <LoadError what="Your reports" reason={loadFailure.reason} onRetry={loadReports} />}
          {!reports.length && !loading && !loadFailure && (
            <div className="text-sm text-slate-500">No saved reports yet.</div>
          )}
        </div>
      </div>
    </div>
  );
}

export default function ReportsPage() {
  return (
    <EnterpriseLayout>
      <ReportsContent />
    </EnterpriseLayout>
  );
}
