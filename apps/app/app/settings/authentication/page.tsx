"use client";

import { useState, useEffect } from "react";
import { EnterpriseLayout } from "@/components/layout/EnterpriseLayout";
import { LoadError, reasonOf } from "@/components/ui/LoadError";
import { fetchJson } from "@/lib/api";
import { samlMetadataUrl } from "@/lib/saml";

interface SSOSettings {
  team_id: string;
  sso_enabled: boolean;
  sso_enforce_domain: boolean;
  allowed_email_domains: string[] | null;
  google_oauth_configured: boolean;
  saml_configured?: boolean;
}

interface SamlConfig {
  team_id: string;
  idp_entity_id: string;
  idp_sso_url: string;
  enabled: boolean;
  default_role: string;
}

type Box = "google" | "domains" | "saml";

const domainsIn = (text: string) => [
  ...new Set(
    text
      .split(/[\s,;]+/)
      .map((domain) => domain.replace(/^@/, "").toLowerCase())
      .filter(Boolean)
  ),
];

function AuthenticationSettingsContent() {
  const [settings, setSettings] = useState<SSOSettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [role, setRole] = useState("");
  const [loadFailure, setLoadFailure] = useState<{ reason: string | null } | null>(null);
  // How the last change went, shown in the box it was made in
  const [result, setResult] = useState<{ box: Box; ok: boolean; text: string } | null>(null);

  // Form state
  const [ssoEnabled, setSsoEnabled] = useState(false);
  const [enforceDomain, setEnforceDomain] = useState(false);
  const [domains, setDomains] = useState<string>("");

  // SAML config state
  const [samlConfig, setSamlConfig] = useState<SamlConfig | null>(null);
  const [samlEntityId, setSamlEntityId] = useState("");
  const [samlSsoUrl, setSamlSsoUrl] = useState("");
  const [samlCert, setSamlCert] = useState("");
  const [samlEnabled, setSamlEnabled] = useState(true);
  const [samlDefaultRole, setSamlDefaultRole] = useState("viewer");

  useEffect(() => {
    loadSettings();
  }, []);

  async function loadSettings() {
    setLoading(true);
    setLoadFailure(null);
    try {
      const [data, me] = await Promise.all([
        fetchJson<SSOSettings>("/api/v1/teams/sso/settings"),
        fetchJson<{ role: string }>("/api/v1/me"),
      ]);
      setRole(me.role);
      // The API shows the SAML record to owners and admins
      const saml =
        data.saml_configured && ["owner", "admin"].includes(me.role)
          ? await fetchJson<SamlConfig>("/api/v1/teams/sso/saml", { headers: { "X-Team-Id": data.team_id } })
          : null;
      setSettings(data);
      setSsoEnabled(data.sso_enabled);
      setEnforceDomain(data.sso_enforce_domain);
      setDomains(data.allowed_email_domains?.join(", ") || "");
      setSamlConfig(saml);
      if (saml) {
        setSamlEntityId(saml.idp_entity_id);
        setSamlSsoUrl(saml.idp_sso_url);
        setSamlEnabled(saml.enabled);
        // Owner is no longer an allowed default; sign-in already treats it as admin
        setSamlDefaultRole(saml.default_role === "owner" ? "admin" : saml.default_role);
      }
    } catch (err) {
      // No form: blank fields could be saved over the team's real settings
      setLoadFailure({ reason: reasonOf(err) });
    } finally {
      setLoading(false);
    }
  }

  /** Runs a change and says in its box how it went. */
  async function change(box: Box, done: string, action: () => Promise<void>) {
    setSaving(true);
    setResult(null);
    try {
      await action();
      setResult({ box, ok: true, text: done });
    } catch (err) {
      setResult({ box, ok: false, text: reasonOf(err) ?? "It wasn't saved. Try again." });
    } finally {
      setSaving(false);
    }
  }

  const headers = settings ? { "X-Team-Id": settings.team_id } : undefined;

  const handleSamlSave = () =>
    change("saml", "SAML sign-in is saved.", async () => {
      const saved = {
        idp_entity_id: samlEntityId.trim(),
        idp_sso_url: samlSsoUrl.trim(),
        enabled: samlEnabled,
        default_role: samlDefaultRole,
      };
      await fetchJson("/api/v1/teams/sso/saml", {
        method: "PUT",
        headers,
        body: JSON.stringify({ ...saved, idp_x509_cert: samlCert.trim() }),
      });
      setSamlConfig({ ...saved, team_id: settings!.team_id });
      setSamlCert("");
    });

  function handleSamlDelete() {
    if (!window.confirm("Remove SAML sign-in? People who use it can't sign in that way any more.")) return;
    void change("saml", "SAML sign-in is removed.", async () => {
      await fetchJson("/api/v1/teams/sso/saml", { method: "DELETE", headers });
      setSamlConfig(null);
      setSamlEntityId("");
      setSamlSsoUrl("");
      setSamlCert("");
      setSamlEnabled(true);
      setSamlDefaultRole("viewer");
    });
  }

  /** The API takes Google sign-in and the domains together: what this box doesn't change stays as it was saved. */
  const saveSettings = (box: Box, done: string, changed: Partial<SSOSettings>) =>
    change(box, done, async () => {
      const { sso_enabled, sso_enforce_domain, allowed_email_domains } = { ...settings!, ...changed };
      setSettings(
        await fetchJson<SSOSettings>("/api/v1/teams/sso/settings", {
          method: "PUT",
          headers,
          body: JSON.stringify({ sso_enabled, sso_enforce_domain, allowed_email_domains }),
        })
      );
    });

  // The status element is always there: screen readers announce a change in it, not its arrival
  const said = (box: Box) => {
    const shown = result?.box === box ? result : null;
    return (
      <div className="text-sm">
        <p role="status" className="text-green-600">
          {shown?.ok && shown.text}
        </p>
        {shown && !shown.ok && (
          <p role="alert" className="text-red-600">
            {shown.text}
          </p>
        )}
      </div>
    );
  };

  if (loading) {
    return (
      <div>
        <div className="max-w-4xl mx-auto">
          <h1 className="text-3xl font-bold mb-6">Authentication Settings</h1>
          <div className="text-gray-600">Loading...</div>
        </div>
      </div>
    );
  }

  if (loadFailure || !settings) {
    return (
      <div className="max-w-4xl mx-auto">
        <h1 className="text-3xl font-bold mb-6">Authentication Settings</h1>
        <LoadError what="Your sign-in settings" reason={loadFailure?.reason} onRetry={loadSettings} />
      </div>
    );
  }

  const domainList = domainsIn(domains);
  // What the API allows: admins change Google sign-in and domains, only an owner changes SAML
  // A team that had it on can still switch it off
  const canChangeGoogle = settings.google_oauth_configured || settings.sso_enabled;
  const canManage = role === "owner" || role === "admin";

  return (
    <div>
      <div className="max-w-4xl mx-auto">
        {/* Header */}
        <div className="mb-8">
          <h1 className="text-3xl font-bold mb-2">Authentication Settings</h1>
          <p className="text-gray-600">
            Configure Single Sign-On (SSO) for your team
          </p>
          {!canManage && <p className="mt-2 text-sm text-gray-600">Only owners and admins can change these settings.</p>}
        </div>

        <fieldset disabled={!canManage} className="min-w-0">
        <section className="bg-white rounded-lg shadow border border-gray-200 p-6">
          <h2 className="text-xl font-bold mb-4">Google sign-in</h2>
          <label className="flex items-start gap-3">
            <input
              type="checkbox"
              checked={ssoEnabled}
              onChange={(e) => setSsoEnabled(e.target.checked)}
              disabled={!canChangeGoogle}
              className="mt-1 rounded"
            />
            <span>
              <span className="font-semibold text-gray-900">Let people sign in with Google</span>
              <span className="block text-sm text-gray-600">
                {settings.google_oauth_configured
                  ? "People use their company Google account instead of a password."
                  : "Google sign-in isn't available on this Heliox site yet. Ask whoever runs it to set it up."}
              </span>
            </span>
          </label>
          <div className="mt-6 flex items-center justify-between gap-4">
            <div>{said("google")}</div>
            <button
              onClick={() => saveSettings("google", "Google sign-in is saved.", { sso_enabled: ssoEnabled })}
              disabled={saving || !canChangeGoogle}
              className="px-6 py-2 bg-blue-600 text-white rounded-lg font-medium hover:bg-blue-700 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
            >
              Save Google sign-in
            </button>
          </div>
        </section>

        <section className="mt-8 bg-white rounded-lg shadow border border-gray-200 p-6">
          <h2 className="text-xl font-bold mb-1">Allowed email domains</h2>
          <p className="text-sm text-gray-600 mb-4">Applies to both Google and SAML sign-in.</p>
          <label className="flex items-center gap-3">
            <input
              type="checkbox"
              checked={enforceDomain}
              onChange={(e) => setEnforceDomain(e.target.checked)}
              className="rounded"
            />
            <span className="font-semibold text-gray-900">Only these email domains may sign in</span>
          </label>
          <label htmlFor="domains" className="block font-medium text-gray-700 mt-4 mb-1">
            Domains, separated by commas
          </label>
          <input
            id="domains"
            type="text"
            value={domains}
            onChange={(e) => setDomains(e.target.value)}
            placeholder="company.com, example.com"
            aria-describedby="domains-meaning"
            className="w-full border border-gray-300 rounded-lg px-4 py-2 text-sm"
          />
          <p id="domains-meaning" className="text-sm text-gray-600 mt-2">
            {!enforceDomain
              ? "Not limited: people with any email domain may use the sign-in types you turned on."
              : domainList.length === 0
                ? "List at least one domain. With an empty list there is nothing to limit."
                : `Only people whose email ends in ${domainList.map((d) => `@${d}`).join(" or ")} may sign in.`}
          </p>
          <div className="mt-6 flex items-center justify-between gap-4">
            <div>{said("domains")}</div>
            <button
              onClick={() =>
                saveSettings("domains", "The allowed domains are saved.", {
                  sso_enforce_domain: enforceDomain,
                  allowed_email_domains: domainList.length > 0 ? domainList : null,
                })
              }
              disabled={saving || (enforceDomain && domainList.length === 0)}
              className="px-6 py-2 bg-blue-600 text-white rounded-lg font-medium hover:bg-blue-700 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
            >
              Save domains
            </button>
          </div>
        </section>

        </fieldset>

        {/* SAML / Okta SSO */}
        <fieldset disabled={role !== "owner"} className="min-w-0">
        <div className="mt-8 bg-white rounded-lg shadow border border-gray-200 p-6">
          <h2 className="text-xl font-bold mb-4">SAML / Okta SSO</h2>
          <p className="text-sm text-gray-600 mb-4">
            Configure Okta or another SAML 2.0 IdP for enterprise SSO. Users enter their Team ID on
            the login page and authenticate via your IdP.
          </p>
          {role !== "owner" && <p className="text-sm text-gray-600 mb-4">Only the team&apos;s owner can change SAML sign-in.</p>}
          {!canManage && (
            <p className="text-sm text-gray-900">
              {settings.saml_configured ? "SAML is set up for this team." : "SAML isn't set up for this team."}
            </p>
          )}
          {samlConfig && (
            <div className="mb-4 p-3 bg-green-50 border border-green-200 rounded-lg text-sm text-green-800">
              SAML is configured{samlConfig.enabled ? "" : ", but switched off"}. New people join as: {samlConfig.default_role}
            </div>
          )}
          {canManage && (
            <>
          <div className="space-y-4">
            <div>
              <label htmlFor="idp-entity" className="block font-medium text-gray-700 mb-1">IdP Entity ID</label>
              <input
                id="idp-entity"
                type="text"
                value={samlEntityId}
                onChange={(e) => setSamlEntityId(e.target.value)}
                placeholder="https://dev-123456.okta.com/saml2/sso"
                className="w-full border border-gray-300 rounded-lg px-4 py-2 text-sm"
              />
            </div>
            <div>
              <label htmlFor="idp-sso-url" className="block font-medium text-gray-700 mb-1">IdP SSO URL</label>
              <input
                id="idp-sso-url"
                type="url"
                value={samlSsoUrl}
                onChange={(e) => setSamlSsoUrl(e.target.value)}
                placeholder="https://dev-123456.okta.com/saml2/sso"
                className="w-full border border-gray-300 rounded-lg px-4 py-2 text-sm"
              />
            </div>
            <div>
              <label htmlFor="idp-cert" className="block font-medium text-gray-700 mb-1">IdP X.509 Certificate (PEM){samlConfig && ". Paste it again to save a change"}</label>
              <textarea
                id="idp-cert"
                value={samlCert}
                onChange={(e) => setSamlCert(e.target.value)}
                placeholder="-----BEGIN CERTIFICATE-----\n...\n-----END CERTIFICATE-----"
                rows={6}
                className="w-full border border-gray-300 rounded-lg px-4 py-2 text-sm font-mono"
              />
            </div>
            <div className="flex items-center gap-4">
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={samlEnabled}
                  onChange={(e) => setSamlEnabled(e.target.checked)}
                  className="rounded"
                />
                <span className="text-sm">Enable SAML login</span>
              </label>
              <div className="flex items-center gap-2">
                <label htmlFor="saml-role" className="text-sm text-gray-600">Default role for new users:</label>
                <select
                  id="saml-role"
                  value={samlDefaultRole}
                  onChange={(e) => setSamlDefaultRole(e.target.value)}
                  className="border border-gray-300 rounded px-2 py-1 text-sm"
                >
                  <option value="viewer">Viewer</option>
                  <option value="admin">Admin</option>
                </select>
              </div>
            </div>
          </div>
          <div className="mt-4">{said("saml")}</div>
          <div className="mt-4 flex gap-3">
            <button
              onClick={handleSamlSave}
              disabled={saving || !samlEntityId.trim() || !samlSsoUrl.trim() || !samlCert.trim()}
              className="px-4 py-2 bg-blue-600 text-white rounded-lg text-sm font-medium hover:bg-blue-700 disabled:opacity-50"
            >
              Save SAML Config
            </button>
            {samlConfig && (
              <button
                onClick={handleSamlDelete}
                disabled={saving}
                className="px-4 py-2 border border-red-300 text-red-700 rounded-lg text-sm hover:bg-red-50 disabled:opacity-50"
              >
                Remove SAML
              </button>
            )}
          </div>
            </>
          )}
          <div className="mt-4 p-3 bg-gray-50 rounded-lg text-xs text-gray-600">
            <strong>SP Metadata URL:</strong>{" "}
            <span className="break-all">
              {samlMetadataUrl(settings.team_id, window.location.origin, process.env.NEXT_PUBLIC_API_BASE_URL)}
            </span>
          </div>
        </div>

        </fieldset>

        {/* Info Section */}
        <div className="mt-6 bg-blue-50 border border-blue-200 rounded-lg p-4">
          <h3 className="font-semibold text-blue-900 mb-2">How to use SSO</h3>
          <ol className="text-sm text-blue-800 space-y-1 list-decimal list-inside">
            <li>Enable Google SSO and/or configure SAML/Okta above</li>
            <li>Optionally limit which email domains may sign in</li>
            <li>Share your Team ID with users who should have access</li>
            <li>Users login at /login: enter Team ID, then &ldquo;Continue with Google&rdquo; or &ldquo;Continue with Okta&rdquo;</li>
            <li>If their email domain is allowed, they&apos;ll be logged in automatically</li>
          </ol>
          <div className="mt-4 bg-white border border-blue-300 rounded px-3 py-2">
            <div className="text-xs text-blue-700 font-medium mb-1">Your Team ID:</div>
            <div className="font-mono text-sm text-blue-900">{settings.team_id}</div>
          </div>
        </div>
      </div>
    </div>
  );
}

export default function AuthenticationSettingsPage() {
  return (
    <EnterpriseLayout>
      <AuthenticationSettingsContent />
    </EnterpriseLayout>
  );
}
