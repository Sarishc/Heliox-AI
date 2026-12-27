"use client";

/** Connect Nebius or CoreWeave: enter, test, connect. */

import { useState } from "react";
import { AccessNeeded } from "@/components/AccessNeeded";
import { Button } from "@/components/ui/Button";
import { reasonOf } from "@/components/ui/LoadError";
import { fetchJson } from "@/lib/api";

interface Field {
  name: string;
  label: string;
  hint?: string;
  placeholder?: string;
  secret?: boolean;
  optional?: boolean;
  lines?: number;
}

export type GpuCloud = "nebius" | "coreweave";

export const GPU_CLOUDS: Record<GpuCloud, { title: string; description: string; fields: Field[] }> = {
  nebius: {
    title: "Connect Nebius",
    description: "Import daily GPU costs from your billing export",
    fields: [
      { name: "bucket", label: "Export bucket", placeholder: "my-billing-export" },
      { name: "region", label: "Region", placeholder: "eu-north1", hint: "The region the bucket is in" },
      { name: "prefix", label: "Folder", optional: true, hint: "Only if the export writes to a folder in the bucket" },
      { name: "access_key_id", label: "Access key ID" },
      { name: "secret_access_key", label: "Secret access key", secret: true },
    ],
  },
  coreweave: {
    title: "Connect CoreWeave",
    description: "Import daily GPU-hours, priced at your rates",
    fields: [
      { name: "api_token", label: "API access token", secret: true },
      {
        name: "gpu_hour_prices",
        label: "Your price per GPU-hour, in US dollars",
        placeholder: "h100 4.25\nh100 reservation 2.10",
        hint: "CoreWeave reports hours but no amounts. Write one GPU per line. Add on-demand, reservation, spot or flex-usage for a price that only applies to that plan.",
        lines: 4,
      },
    ],
  },
};

const INPUT =
  "mt-1 block w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground focus-visible:outline-2 focus-visible:outline-brand-500";

export function GpuCloudForm({ cloud, onSuccess, onCancel }: { cloud: GpuCloud; onSuccess: () => void; onCancel: () => void }) {
  const { fields } = GPU_CLOUDS[cloud];
  const [values, setValues] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<"test" | "connect" | null>(null);
  const [result, setResult] = useState<{ valid: boolean; message: string } | null>(null);
  const complete = fields.every((f) => f.optional || values[f.name]?.trim());
  const config = Object.fromEntries(fields.map((f) => [f.name, (values[f.name] ?? "").trim()]));

  async function send(kind: "test" | "connect") {
    setBusy(kind);
    try {
      if (kind === "test") {
        setResult(await fetchJson<{ valid: boolean; message: string }>("/api/v1/integrations/test", {
          method: "POST",
          body: JSON.stringify({ provider: cloud, config }),
        }));
      } else {
        await fetchJson("/api/v1/integrations/connect", {
          method: "POST",
          body: JSON.stringify({
            provider: cloud,
            name: cloud === "nebius" ? "Nebius" : "CoreWeave",
            config,
            auto_sync_enabled: true,
            sync_interval_minutes: 60,
          }),
        });
        onSuccess();
      }
    } catch (error) {
      setResult({ valid: false, message: reasonOf(error) || "This didn't work. Try again in a moment." });
    } finally {
      setBusy(null);
    }
  }

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        void send(result?.valid ? "connect" : "test");
      }}
    >
      <AccessNeeded cloud={cloud} />
      <div className="space-y-4">
        {fields.map((field) => {
          const shared = {
            id: `${cloud}-${field.name}`,
            value: values[field.name] ?? "",
            placeholder: field.placeholder,
            required: !field.optional,
            "aria-describedby": field.hint ? `${cloud}-${field.name}-hint` : undefined,
            onChange: (event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => {
              setValues((now) => ({ ...now, [field.name]: event.target.value }));
              setResult(null);
            },
          };
          return (
            <div key={field.name}>
              <label htmlFor={shared.id} className="text-sm font-medium text-foreground">
                {field.label}{field.optional && <span className="font-normal text-muted-foreground"> (optional)</span>}
              </label>
              {field.lines
                ? <textarea {...shared} rows={field.lines} className={INPUT} />
                : <input {...shared} type={field.secret ? "password" : "text"} autoComplete="off" spellCheck={false} className={INPUT} />}
              {field.hint && <p id={`${cloud}-${field.name}-hint`} className="mt-1 text-xs text-muted-foreground">{field.hint}</p>}
            </div>
          );
        })}
      </div>
      {result && (
        <p
          role={result.valid ? "status" : "alert"}
          className={`mt-4 break-words rounded-lg border p-3 text-sm text-foreground ${result.valid ? "border-success-500" : "border-danger-500"}`}
        >
          {result.message}
        </p>
      )}
      <div className="mt-6 flex flex-wrap justify-end gap-3">
        <Button type="button" variant="ghost" onClick={onCancel}>Cancel</Button>
        <Button type="button" variant="outline" loading={busy === "test"} disabled={!complete || busy !== null} onClick={() => void send("test")}>Test connection</Button>
        <Button type="button" loading={busy === "connect"} disabled={!result?.valid || busy !== null} onClick={() => void send("connect")}>Connect</Button>
      </div>
      <p className="mt-4 text-xs text-muted-foreground">Heliox encrypts what you enter and never shows secrets again.</p>
    </form>
  );
}
