"use client";

/**
 * Enterprise Integrations Page
 * Cloud provider integrations management
 */

import { useState, useEffect, useRef } from "react";
import {
  Plus,
  RefreshCw,
  Trash2,
  CheckCircle,
  XCircle,
  AlertCircle,
  ExternalLink,
  Cloud,
} from "lucide-react";
import { LoadError, reasonOf } from "@/components/ui/LoadError";
import { EnterpriseLayout } from "@/components/layout/EnterpriseLayout";
import { PageHeader } from "@/components/ui/PageHeader";
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Modal, ConfirmDialog } from "@/components/ui/Modal";
import { useToast } from "@/components/ui/Toast";
import { fetchJson } from "@/lib/api";

import { GUIDES } from "@/components/AccessNeeded";

// Existing forms
import CostCsvUploadCard from "@/components/CostCsvUploadCard";
import AWSIntegrationForm from "@/components/AWSIntegrationForm";
import AzureIntegrationForm from "@/components/AzureIntegrationForm";
import GCPIntegrationForm from "@/components/GCPIntegrationForm";
import { GPU_CLOUDS, GpuCloudForm, type GpuCloud } from "@/components/GpuCloudForm";

interface AvailableIntegration {
  provider: string;
  display_name: string;
  description: string;
  enabled: boolean;
  config_schema: Record<string, unknown>;
}

interface IntegrationConnection {
  id: string;
  team_id: string;
  provider: string;
  name: string;
  description?: string;
  config: Record<string, unknown>;
  status: string;
  last_error?: string;
  last_sync_at?: string;
  last_successful_sync_at?: string;
  auto_sync_enabled: boolean;
  sync_interval_minutes: number;
  created_at: string;
  updated_at: string;
}

/** Providers with a connect form. The API also lists names that customers can't use yet, like SSO_OKTA. */
const CONNECTABLE = new Set(["aws", "aws_cost_explorer", "azure", "gcp_billing_bigquery", "nebius", "coreweave"]);

// HLX-079: per-connection health from GET /api/v1/integrations/health-summary
interface ConnectionHealth {
  connection_id: string;
  health: "healthy" | "failing" | "stale" | "pending" | "disabled";
  stale: boolean;
  stale_hours: number | null;
  last_successful_sync_at: string | null;
  rows_imported_last_sync: number | null;
  error: { message: string; detail: string } | null;
  // HLX-030: the sync in progress, if any
  sync?: "queued" | "waiting" | "running" | "retrying" | null;
  sync_since?: string | null;
}

const SYNC_TEXT = {
  queued: "A sync is about to start.",
  waiting: "A sync is waiting to start and nothing has picked it up yet. Your data is safe, but it isn't being updated.",
  running: "A sync is running.",
  retrying: "The provider didn't answer as expected. Heliox tries this sync again by itself.",
} as const;

function IntegrationsContent() {
  const [available, setAvailable] = useState<AvailableIntegration[]>([]);
  const [connections, setConnections] = useState<IntegrationConnection[]>([]);
  const [loading, setLoading] = useState(true);
  const [syncing, setSyncing] = useState<Record<string, boolean>>({});
  const [health, setHealth] = useState<Record<string, ConnectionHealth>>({});
  const healthRequest = useRef(0); // only the newest health response may land
  const [showAWSForm, setShowAWSForm] = useState(false);
  const [showAzureForm, setShowAzureForm] = useState(false);
  const [showGCPForm, setShowGCPForm] = useState(false);
  const [gpuCloud, setGpuCloud] = useState<GpuCloud | null>(null);
  const [deleteConfirm, setDeleteConfirm] = useState<string | null>(null);

  const [loadFailure, setLoadFailure] = useState<{ reason: string | null } | null>(null);

  const { showSuccess, showError, showInfo } = useToast();

  useEffect(() => {
    loadData();
  }, []);

  // Health is extra detail: if it can't load, the page keeps what it shows
  async function loadHealth() {
    const request = ++healthRequest.current;
    try {
      const res = await fetchJson<{ connections: ConnectionHealth[] }>("/api/v1/integrations/health-summary");
      if (request === healthRequest.current) {
        setHealth(Object.fromEntries(res.connections.map((h) => [h.connection_id, h])));
      }
    } catch {}
  }

  // While a sync is in progress, follow it; when it ends, read the connections again
  const followed = Object.values(health).some((h) => h.sync);
  const wasFollowed = useRef(false);
  useEffect(() => {
    if (wasFollowed.current && !followed) void loadData();
    wasFollowed.current = followed;
    if (!followed) return;
    const timer = setInterval(() => void loadHealth(), 15_000);
    return () => clearInterval(timer);
  }, [followed]);

  async function loadData() {
    setLoading(true);
    setLoadFailure(null);
    try {
      const [availableData, connectionsResponse] = await Promise.all([
        fetchJson<AvailableIntegration[]>("/api/v1/integrations/available"),
        fetchJson<{ connections?: IntegrationConnection[]; total?: number }>("/api/v1/integrations"),
      ]);
      setAvailable(availableData);
      setConnections(connectionsResponse?.connections ?? []);
      await loadHealth();
    } catch (err) {
      setLoadFailure({ reason: reasonOf(err) });
    } finally {
      setLoading(false);
    }
  }

  async function handleSync(connectionId: string) {
    setSyncing((prev) => ({ ...prev, [connectionId]: true }));
    try {
      await fetchJson(`/api/v1/integrations/${connectionId}/sync`, {
        method: "POST",
      });
      showInfo("Sync requested", "It runs in the background. This page shows how it goes.");
      await loadData();
    } catch (err) {
      showError("Sync not started", reasonOf(err) || "Could not start the sync");
    } finally {
      setSyncing((prev) => ({ ...prev, [connectionId]: false }));
    }
  }

  async function handleDelete(connectionId: string) {
    try {
      await fetchJson(`/api/v1/integrations/${connectionId}`, {
        method: "DELETE",
      });
      showSuccess("Integration removed", "The integration has been deleted");
      await loadData();
    } catch (err) {
      showError("Delete failed", reasonOf(err) || "Could not delete integration");
    } finally {
      setDeleteConfirm(null);
    }
  }

  return (
    <>
      {/* Page Header */}
      <PageHeader
        title="Integrations"
        description="Connect cloud providers to automatically import cost data"
      />

      {loadFailure ? (
        <LoadError className="mb-8" what="Your integrations" reason={loadFailure.reason} onRetry={loadData} />
      ) : (
      <>
      {/* Available Integrations */}
      <div id="available-integrations" />
      <Card className="mb-8">
        <CardHeader>
          <CardTitle>Available Integrations</CardTitle>
          <CardDescription>Connect to cloud providers and data sources</CardDescription>
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            {available.filter((i) => CONNECTABLE.has(i.provider)).map((integration) => (
              <IntegrationCard
                key={integration.provider}
                integration={integration}
                isConnected={connections.some((c) => c.provider === integration.provider)}
                onConnect={() => {
                  if (integration.provider === "aws" || integration.provider === "aws_cost_explorer") {
                    setShowAWSForm(true);
                  } else if (integration.provider === "azure") {
                    setShowAzureForm(true);
                  } else if (integration.provider === "gcp_billing_bigquery") {
                    setShowGCPForm(true);
                  } else if (integration.provider in GPU_CLOUDS) {
                    setGpuCloud(integration.provider as GpuCloud);
                  }
                }}
              />
            ))}

            <IntegrationCard
              integration={{
                provider: "kubernetes",
                display_name: "Kubernetes",
                description: "Measure how busy your GPUs are, also when pods share them",
                enabled: true,
                config_schema: {},
              }}
              isConnected={false}
              guide={`${GUIDES}/shared-gpus.md`}
            />
            <IntegrationCard
              integration={{
                provider: "slurm",
                display_name: "Slurm",
                description: "Split spend by job and account from Slurm's accounting",
                enabled: true,
                config_schema: {},
              }}
              isConnected={false}
              guide={`${GUIDES}/slurm.md`}
            />
            <IntegrationCard
              integration={{
                provider: "datadog",
                display_name: "Datadog",
                description: "Import metrics from Datadog monitoring",
                enabled: false,
                config_schema: {},
              }}
              isConnected={false}
              comingSoon
            />
          </div>
        </CardContent>
      </Card>

      {/* Active Connections */}
      <Card>
        <CardHeader>
          <CardTitle>Active Connections</CardTitle>
          <CardDescription>
            {connections.length} integration{connections.length !== 1 ? "s" : ""} configured
          </CardDescription>
        </CardHeader>
        <CardContent>
          {connections.length === 0 ? (
            <div className="text-center py-12">
              <Cloud className="w-12 h-12 text-muted-foreground mx-auto mb-4" />
              <h3 className="text-lg font-semibold text-foreground mb-2">
                No integrations yet
              </h3>
              <p className="text-sm text-muted-foreground mb-6">
                Connect a cloud provider to start importing cost data
              </p>
              <Button
                variant="primary"
                icon={<Plus className="w-4 h-4" />}
                onClick={() => document.getElementById("available-integrations")?.scrollIntoView({ behavior: "smooth" })}
              >
                Choose a provider
              </Button>
            </div>
          ) : (
            <div className="space-y-4">
              {connections.map((connection) => (
                <ConnectionCard
                  key={connection.id}
                  connection={connection}
                  health={health[connection.id]}
                  onSync={() => handleSync(connection.id)}
                  onDelete={() => setDeleteConfirm(connection.id)}
                  syncing={syncing[connection.id]}
                />
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      </>
      )}

      <CostCsvUploadCard />

      {/* AWS Form Modal */}
      <Modal
        isOpen={showAWSForm}
        onClose={() => setShowAWSForm(false)}
        title="Connect AWS Cost Explorer"
        description="Import your AWS billing data"
        size="lg"
      >
        <AWSIntegrationForm
          onSuccess={() => {
            setShowAWSForm(false);
            loadData();
            showSuccess("AWS connected", "Your AWS integration is now active");
          }}
          onCancel={() => setShowAWSForm(false)}
        />
      </Modal>

      {/* Azure Form Modal */}
      <Modal
        isOpen={showAzureForm}
        onClose={() => setShowAzureForm(false)}
        title="Connect Azure Cost Management"
        description="Import your Azure billing data"
        size="lg"
      >
        <AzureIntegrationForm
          onSuccess={() => {
            setShowAzureForm(false);
            loadData();
            showSuccess("Azure connected", "Your Azure integration is now active");
          }}
          onCancel={() => setShowAzureForm(false)}
        />
      </Modal>

      {/* GCP Form Modal */}
      <Modal
        isOpen={showGCPForm}
        onClose={() => setShowGCPForm(false)}
        title="Connect GCP BigQuery"
        description="Import your GCP billing data"
        size="lg"
      >
        <GCPIntegrationForm
          onSuccess={() => {
            setShowGCPForm(false);
            loadData();
            showSuccess("GCP connected", "Your GCP integration is now active");
          }}
          onCancel={() => setShowGCPForm(false)}
        />
      </Modal>

      {/* Nebius and CoreWeave */}
      <Modal
        isOpen={gpuCloud !== null}
        onClose={() => setGpuCloud(null)}
        title={gpuCloud ? GPU_CLOUDS[gpuCloud].title : undefined}
        description={gpuCloud ? GPU_CLOUDS[gpuCloud].description : undefined}
        size="lg"
      >
        {gpuCloud && (
          <GpuCloudForm
            key={gpuCloud}
            cloud={gpuCloud}
            onSuccess={() => {
              setGpuCloud(null);
              void loadData();
              showSuccess("Connected", "The first import has been requested. This page shows how it goes.");
            }}
            onCancel={() => setGpuCloud(null)}
          />
        )}
      </Modal>

      {/* Delete Confirmation */}
      <ConfirmDialog
        isOpen={deleteConfirm !== null}
        onClose={() => setDeleteConfirm(null)}
        onConfirm={() => deleteConfirm && handleDelete(deleteConfirm)}
        title="Remove Integration"
        message="Are you sure you want to remove this integration? Historical data will be preserved, but new data will no longer be imported."
        confirmText="Remove"
        variant="danger"
      />
    </>
  );
}

function IntegrationCard({
  integration,
  isConnected,
  onConnect,
  comingSoon = false,
  guide,
}: {
  integration: AvailableIntegration;
  isConnected: boolean;
  onConnect?: () => void;
  comingSoon?: boolean;
  /** Set up on your own machines, by following this guide */
  guide?: string;
}) {
  const providerLogos: Record<string, string> = {
    aws: "AWS",
    aws_cost_explorer: "AWS",
    gcp_billing_bigquery: "GCP",
    azure: "Az",
    nebius: "Nb",
    coreweave: "CW",
    azure_cost_management: "Az",
    kubernetes: "K8s",
    slurm: "Sl",
    datadog: "DD",
  };

  return (
    <Card
      variant={isConnected ? "elevated" : "default"}
      className={`${isConnected ? "ring-2 ring-brand-500" : ""}`}
    >
      <CardContent className="p-6">
        <div className="flex items-start justify-between mb-4">
          <div
            aria-hidden="true"
            className="flex h-10 w-10 items-center justify-center rounded-md border border-border bg-muted text-[13px] font-semibold text-foreground"
          >
            {providerLogos[integration.provider] ?? integration.display_name?.slice(0, 2)}
          </div>
          {isConnected ? (
            <Badge variant="success" size="sm">
              <CheckCircle className="w-3 h-3 mr-1" />
              Connected
            </Badge>
          ) : comingSoon ? (
            <Badge variant="default" size="sm">
              Coming Soon
            </Badge>
          ) : (
            <Badge variant="default" size="sm">
              Available
            </Badge>
          )}
        </div>

        <h3 className="font-semibold text-foreground mb-2">
          {integration.display_name}
        </h3>
        <p className="text-sm text-muted-foreground mb-4 line-clamp-2">
          {integration.description}
        </p>

        {guide && (
          <a
            href={guide}
            target="_blank"
            rel="noopener noreferrer"
            aria-label={`Setup guide for ${integration.display_name}`}
            className="flex items-center justify-center gap-2 rounded-full border border-border px-3 py-1.5 text-[13px] font-medium text-foreground transition-colors hover:bg-muted focus-visible:outline-2 focus-visible:outline-brand-500"
          >
            <ExternalLink aria-hidden="true" className="h-4 w-4" />
            Setup guide
          </a>
        )}
        {!isConnected && !comingSoon && !guide && (
          <Button
            variant="outline"
            size="sm"
            fullWidth
            aria-label={`Connect ${integration.display_name}`}
            onClick={onConnect}
            icon={<Plus className="w-4 h-4" />}
          >
            Connect
          </Button>
        )}
      </CardContent>
    </Card>
  );
}

function ConnectionCard({
  connection,
  health,
  onSync,
  onDelete,
  syncing,
}: {
  connection: IntegrationConnection;
  health?: ConnectionHealth;
  onSync: () => void;
  onDelete: () => void;
  syncing?: boolean;
}) {
  const statusConfig = {
    active: { icon: CheckCircle, color: "success", text: "Active" },
    error: { icon: XCircle, color: "danger", text: "Error" },
    syncing: { icon: RefreshCw, color: "info", text: "Syncing" },
  } as const;

  const status = syncing ? "syncing" : connection.status === "active" ? "active" : "error";
  const { icon: StatusIcon, color, text } = statusConfig[status];

  return (
    <div className="flex items-start gap-4 p-4 rounded-lg border border-border hover:bg-muted/50 transition-colors">
      <div className="p-3 rounded-lg bg-brand-50 dark:bg-brand-500/10">
        <Cloud className="w-6 h-6 text-brand-600 dark:text-brand-400" />
      </div>

      <div className="flex-1 min-w-0">
        <div className="flex items-start justify-between mb-2">
          <div>
            <h4 className="font-semibold text-foreground">{connection.name}</h4>
            {connection.description && (
              <p className="text-sm text-muted-foreground mt-0.5">
                {connection.description}
              </p>
            )}
          </div>
          <div className="flex items-center gap-2">
            {health?.stale && (
              <Badge variant="warning" size="sm" data-testid="stale-badge">
                <AlertCircle className="w-3 h-3 mr-1" aria-hidden="true" />
                Stale: no sync for {health.stale_hours} h
              </Badge>
            )}
            <Badge variant={color} size="sm">
              <StatusIcon className="w-3 h-3 mr-1" aria-hidden="true" />
              {text}
            </Badge>
          </div>
        </div>

        <div className="flex items-center gap-4 text-xs text-muted-foreground mb-3">
          {connection.last_successful_sync_at ? (
            <span>
              Last synced: {new Date(connection.last_successful_sync_at).toLocaleString()}
            </span>
          ) : (
            <span>Never synced</span>
          )}
          {health?.rows_imported_last_sync != null && (
            <span data-testid="rows-imported">
              {health.rows_imported_last_sync.toLocaleString()} rows imported
            </span>
          )}
          {connection.auto_sync_enabled && (
            <span className="flex items-center gap-1">
              <RefreshCw className="w-3 h-3" />
              Auto-sync every {connection.sync_interval_minutes} min
            </span>
          )}
        </div>

        {health?.sync && (
          <p
            role="status"
            data-testid="sync-state"
            className={`text-xs mb-3 ${health.sync === "waiting" ? "text-amber-700 dark:text-amber-300" : "text-muted-foreground"}`}
          >
            {SYNC_TEXT[health.sync]}
            {health.sync_since && ` Requested ${new Date(health.sync_since).toLocaleString()}.`}
          </p>
        )}

        {health?.error ? (
          <div
            role="status"
            data-testid="integration-error"
            className="flex items-start gap-2 p-2 rounded bg-danger-50 dark:bg-danger-500/10 mb-3"
          >
            <AlertCircle className="w-4 h-4 text-danger-600 flex-shrink-0 mt-0.5" aria-hidden="true" />
            <div className="text-xs text-danger-900 dark:text-danger-100">
              <p>{health.error.message}</p>
              <details className="mt-1">
                <summary className="cursor-pointer">Technical detail</summary>
                <p className="mt-1 break-all font-mono">{health.error.detail}</p>
              </details>
            </div>
          </div>
        ) : (
          connection.last_error && (
            <div className="flex items-start gap-2 p-2 rounded bg-danger-50 dark:bg-danger-500/10 mb-3">
              <AlertCircle className="w-4 h-4 text-danger-600 flex-shrink-0 mt-0.5" aria-hidden="true" />
              <p className="text-xs text-danger-900 dark:text-danger-100">{connection.last_error}</p>
            </div>
          )
        )}

        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={onSync}
            loading={syncing}
            icon={<RefreshCw className="w-4 h-4" />}
          >
            Sync Now
          </Button>
          <Button
            variant="ghost"
            size="sm"
            onClick={onDelete}
            icon={<Trash2 className="w-4 h-4" />}
          >
            Remove
          </Button>
        </div>
      </div>
    </div>
  );
}

export default function IntegrationsPage() {
  return (
    <EnterpriseLayout>
      <IntegrationsContent />
    </EnterpriseLayout>
  );
}
