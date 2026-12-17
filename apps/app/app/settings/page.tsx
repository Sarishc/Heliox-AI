"use client";

import ActivityLog from "@/components/ActivityLog";
import { useEffect, useRef, useState } from "react";
import { EnterpriseLayout } from "@/components/layout/EnterpriseLayout";
import { GoogleAccountCard } from "@/components/GoogleAccountCard";
import { LoadError, reasonOf } from "@/components/ui/LoadError";
import { fetchJson } from "@/lib/api";

interface MeResponse {
  team_id: string;
  role: string;
}

interface TeamApiKey {
  id: string;
  team_id: string;
  key_name: string;
  is_active: boolean;
  scope?: "full" | "ingest";
  created_at: string;
  last_used_at?: string | null;
}

interface TeamResponse {
  id: string;
  monthly_budget_usd?: number | null;
}

interface TeamInvite {
  id: string;
  team_id: string;
  email: string;
  role: string;
  invited_by_user_id: string | null;
  expires_at: string;
  accepted_at: string | null;
  created_at: string;
}

interface TeamInviteCreateResponse {
  id: string;
  team_id: string;
  email: string;
  role: string;
  expires_at: string;
  invite_link: string;
  created_at: string;
}

const RUNWAY_EXPAND_FLAG = "heliox_runway_expand_after_budget";

export default function SettingsPage() {
  const [me, setMe] = useState<MeResponse | null>(null);
  const [meFailure, setMeFailure] = useState<{ reason: string | null } | null>(null);
  // What owners and admins manage; null until it is loaded
  const [managed, setManaged] = useState<{
    keys: TeamApiKey[];
    invites: TeamInvite[];
    budget: number | null;
  } | null>(null);
  const [managedFailure, setManagedFailure] = useState<{ reason: string | null } | null>(null);
  const [version, setVersion] = useState(0);
  const [newKeyName, setNewKeyName] = useState("Founder key");
  // Ingest-only keys work on every plan (agent/SDK); full access needs Growth+
  const [newKeyScope, setNewKeyScope] = useState<"ingest" | "full">("ingest");
  const [newKey, setNewKey] = useState<{ id: string; api_key: string } | null>(null);
  const [budgetInput, setBudgetInput] = useState("");
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState<"viewer" | "admin">("viewer");
  const [createdInviteLink, setCreatedInviteLink] = useState<string | null>(null);
  const [infoMessage, setInfoMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const loadMe = async () => {
    setMeFailure(null);
    try {
      setMe(await fetchJson<MeResponse>("/api/v1/me"));
    } catch (err) {
      setMeFailure({ reason: reasonOf(err) });
    }
  };
  useEffect(() => {
    void loadMe();
  }, []);

  const teamId = me?.team_id;
  // What the API asks for: viewers may read, not manage
  const canManage = me?.role === "owner" || me?.role === "admin";

  useEffect(() => {
    if (!teamId || !canManage) return;
    let cancelled = false;
    Promise.all([
      fetchJson<TeamApiKey[]>(`/api/v1/teams/${teamId}/api-keys`),
      fetchJson<TeamInvite[]>(`/api/v1/teams/${teamId}/invites`),
      fetchJson<TeamResponse>(`/api/v1/teams/${teamId}`),
    ])
      .then(([keys, invites, team]) => {
        if (cancelled) return;
        setManaged({ keys, invites, budget: team.monthly_budget_usd ?? null });
        setManagedFailure(null);
      })
      .catch((err) => {
        if (!cancelled) setManagedFailure({ reason: reasonOf(err) });
      });
    return () => {
      cancelled = true;
    };
  }, [teamId, canManage, version]);

  /** Runs a change, says how it went, and reads the settings again. */
  const changing = useRef(false);
  const change = async (failure: string, action: () => Promise<string>) => {
    if (changing.current) return; // a double click would make two keys
    changing.current = true;
    setErrorMessage(null);
    setInfoMessage(null);
    try {
      setInfoMessage(await action());
      setVersion((n) => n + 1);
    } catch (err) {
      setErrorMessage(`${failure} ${reasonOf(err) ?? ""}`.trim());
    } finally {
      changing.current = false;
    }
  };

  const createApiKey = () =>
    change("The key wasn't created.", async () => {
      const response = await fetchJson<{ id: string; api_key: string }>(`/api/v1/teams/${teamId}/api-keys`, {
        method: "POST",
        body: JSON.stringify({ team_id: teamId, key_name: newKeyName, scope: newKeyScope }),
      });
      setNewKey(response);
      return "New API key created. Save it now: it isn't shown again.";
    });

  const rotateApiKey = (key: TeamApiKey) =>
    change("The key wasn't replaced.", async () => {
      const response = await fetchJson<{ id: string; api_key: string }>(`/api/v1/teams/${teamId}/api-keys/${key.id}/rotate`, {
        method: "POST",
        body: JSON.stringify({ team_id: teamId, key_name: key.key_name }),
      });
      setNewKey(response);
      return `${key.key_name} has a new key. Save it now: it isn't shown again.`;
    });

  const revokeApiKey = (key: TeamApiKey) => {
    if (!window.confirm(`Revoke ${key.key_name}? Anything that uses it stops sending data.`)) return;
    void change("The key wasn't revoked.", async () => {
      await fetchJson(`/api/v1/teams/${teamId}/api-keys/${key.id}`, { method: "DELETE" });
      setNewKey((shown) => (shown?.id === key.id ? null : shown)); // another new key is shown only here
      return `${key.key_name} is revoked.`;
    });
  };

  const createInvite = () =>
    change("The invite wasn't created.", async () => {
      const result = await fetchJson<TeamInviteCreateResponse>(`/api/v1/teams/${teamId}/invites`, {
        method: "POST",
        body: JSON.stringify({ email: inviteEmail.trim().toLowerCase(), role: inviteRole }),
      });
      setCreatedInviteLink(result.invite_link);
      setInviteEmail("");
      return "Invite created. Copy the link and share it with your teammate.";
    });

  const revokeInvite = (invite: TeamInvite) =>
    change("The invite wasn't revoked.", async () => {
      await fetchJson(`/api/v1/teams/${teamId}/invites/${invite.id}`, { method: "DELETE" });
      return `The invite for ${invite.email} is revoked.`;
    });

  const copyInviteLink = async (link: string) => {
    setErrorMessage(null);
    setInfoMessage(null);
    try {
      await navigator.clipboard.writeText(link);
      setInfoMessage("Invite link copied.");
    } catch {
      setErrorMessage("The link couldn't be copied. Select it and copy it yourself.");
    }
  };

  const updateBudget = () => {
    const monthly = Number(budgetInput);
    if (!Number.isFinite(monthly) || monthly <= 0) {
      setInfoMessage(null);
      setErrorMessage("Enter a monthly budget above zero.");
      return;
    }
    void change("The budget wasn't saved.", async () => {
      await fetchJson<TeamResponse>(`/api/v1/teams/${teamId}/budget`, {
        method: "PUT",
        body: JSON.stringify({ monthly_budget_usd: monthly }),
      });
      setBudgetInput("");
      localStorage.setItem(RUNWAY_EXPAND_FLAG, "true");
      return "Monthly budget updated.";
    });
  };

  const ready = canManage && managed;

  return (
    <EnterpriseLayout>
      <div className="max-w-5xl space-y-6">
        <div>
          <p className="text-xs uppercase tracking-wide text-slate-500">Settings</p>
          <h1 className="text-2xl font-semibold text-slate-900">Workspace configuration</h1>
          <p className="mt-2 text-sm text-slate-500">Manage API access, budgets, and security settings.</p>
        </div>

        {meFailure ? (
          <LoadError what="Your team" reason={meFailure.reason} onRetry={loadMe} />
        ) : (
          managedFailure && (
            <LoadError
              what="Your budget, API keys and invites"
              reason={managedFailure.reason}
              onRetry={() => setVersion((n) => n + 1)}
            />
          )
        )}

        {me && (
          <section className="bg-white border border-slate-200 rounded-2xl p-6 shadow-sm">
            <h2 className="text-lg font-semibold text-gray-900">Your team</h2>
            <div className="mt-4 text-sm text-gray-700 space-y-1">
              <div>Team ID: {me.team_id || "—"}</div>
              <div>Your role: {me.role}</div>
            </div>
            {!canManage && (
              <p className="mt-3 text-sm text-gray-500">
                Owners and admins manage the team&apos;s budget, API keys and invites.
              </p>
            )}
          </section>
        )}

        <GoogleAccountCard />

        {ready && (
          <>
            <section className="bg-white border border-slate-200 rounded-2xl p-6 shadow-sm">
              <h2 className="text-lg font-semibold text-gray-900">Monthly Budget</h2>
              <p className="text-sm text-gray-500 mt-1">Sets the budget used for runway forecasting.</p>
              <div className="mt-4 flex flex-col gap-3">
                <input
                  value={budgetInput}
                  onChange={(e) => setBudgetInput(e.target.value)}
                  placeholder="e.g. 25000"
                  aria-label="Monthly budget in US dollars"
                  inputMode="decimal"
                  className="border border-gray-300 rounded-md px-3 py-2 text-sm"
                />
                <div className="flex items-center gap-3 text-sm text-gray-500">
                  <button onClick={updateBudget} className="px-4 py-2 bg-blue-600 text-white rounded-md text-sm">
                    Update budget
                  </button>
                  <span>Current: {managed.budget ? `$${Number(managed.budget).toLocaleString()}` : "Not set"}</span>
                </div>
              </div>
            </section>

            <section className="bg-white border border-gray-200 rounded-lg p-6">
              <h2 className="text-lg font-semibold text-gray-900">API keys</h2>
              <div className="mt-4 flex flex-wrap gap-2">
                <input
                  value={newKeyName}
                  onChange={(e) => setNewKeyName(e.target.value)}
                  className="border border-gray-300 rounded-md px-3 py-2 text-sm"
                  placeholder="Key name"
                  aria-label="Key name"
                />
                <select
                  value={newKeyScope}
                  onChange={(e) => setNewKeyScope(e.target.value as "ingest" | "full")}
                  className="border border-gray-300 rounded-md px-3 py-2 text-sm"
                  aria-label="Key access"
                >
                  <option value="ingest">Ingest only (agent/SDK)</option>
                  <option value="full">Full access (Growth plan)</option>
                </select>
                <button onClick={createApiKey} className="px-4 py-2 bg-blue-600 text-white rounded-md text-sm">
                  Create key
                </button>
              </div>
              {newKey && (
                <div className="mt-4 p-3 bg-yellow-50 border border-yellow-200 rounded-md text-sm">
                  <p className="font-medium text-yellow-800">New API key (save now):</p>
                  <p className="mt-1 text-yellow-900 break-all">{newKey.api_key}</p>
                </div>
              )}
              <div className="mt-4 space-y-2">
                {managed.keys.map((key) => (
                  <div
                    key={key.id}
                    className="flex items-center justify-between border border-gray-200 rounded-md px-3 py-2 text-sm"
                  >
                    <div>
                      <div className="font-medium text-gray-900">{key.key_name}</div>
                      <div className="text-gray-500">
                        {key.is_active ? "Active" : "Revoked"} •{" "}
                        {key.scope === "ingest" ? "Ingest only" : "Full access"} • {key.id.slice(0, 8)}
                      </div>
                    </div>
                    {key.is_active && (
                      <div className="flex gap-2">
                        <button
                          onClick={() => rotateApiKey(key)}
                          aria-label={`Rotate ${key.key_name}`}
                          className="text-blue-600 hover:text-blue-700"
                        >
                          Rotate
                        </button>
                        <button
                          onClick={() => revokeApiKey(key)}
                          aria-label={`Revoke ${key.key_name}`}
                          className="text-red-600 hover:text-red-700"
                        >
                          Revoke
                        </button>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </section>

            <section className="bg-white border border-gray-200 rounded-lg p-6">
              <h2 className="text-lg font-semibold text-gray-900">Team Invites</h2>
              <p className="text-sm text-gray-500 mt-1">
                Invite teammates by email. They receive a link to join your team.
              </p>
              <div className="mt-4 flex flex-wrap gap-2 items-center">
                <input
                  value={inviteEmail}
                  onChange={(e) => setInviteEmail(e.target.value)}
                  placeholder="teammate@company.com"
                  aria-label="Teammate's email"
                  className="border border-gray-300 rounded-md px-3 py-2 text-sm"
                  type="email"
                />
                <select
                  value={inviteRole}
                  onChange={(e) => setInviteRole(e.target.value as "viewer" | "admin")}
                  aria-label="Teammate's role"
                  className="border border-gray-300 rounded-md px-3 py-2 text-sm"
                >
                  <option value="viewer">Viewer</option>
                  <option value="admin">Admin</option>
                </select>
                <button
                  onClick={createInvite}
                  disabled={!inviteEmail.trim()}
                  className="px-4 py-2 bg-blue-600 text-white rounded-md text-sm disabled:opacity-50"
                >
                  Create invite
                </button>
              </div>
              {createdInviteLink && (
                <div className="mt-4 p-3 bg-amber-50 border border-amber-200 rounded-md text-sm">
                  <p className="font-medium text-amber-800">Invite link (share with your teammate):</p>
                  <div className="mt-2 flex gap-2 items-center">
                    <code className="flex-1 break-all text-amber-900">{createdInviteLink}</code>
                    <button
                      onClick={() => copyInviteLink(createdInviteLink)}
                      className="px-2 py-1 bg-amber-100 text-amber-800 rounded text-xs whitespace-nowrap"
                    >
                      Copy
                    </button>
                  </div>
                </div>
              )}
              <div className="mt-4 space-y-2">
                <p className="text-sm font-medium text-gray-700">Pending invites</p>
                {managed.invites.length === 0 && <p className="text-sm text-gray-500">No pending invites.</p>}
                {managed.invites.map((invite) => (
                  <div
                    key={invite.id}
                    className="flex items-center justify-between border border-gray-200 rounded-md px-3 py-2 text-sm"
                  >
                    <div>
                      <span className="font-medium text-gray-900">{invite.email}</span>
                      <span className="text-gray-500 ml-2">({invite.role})</span>
                    </div>
                    <button
                      onClick={() => revokeInvite(invite)}
                      aria-label={`Revoke the invite for ${invite.email}`}
                      className="text-red-600 hover:text-red-700"
                    >
                      Revoke
                    </button>
                  </div>
                ))}
              </div>
            </section>
          </>
        )}

        {teamId && canManage && <ActivityLog key={teamId} teamId={teamId} refreshKey={version} />}

        {/* Stays in view: the button that was pressed can be far from here */}
        <div
          className={
            infoMessage || errorMessage
              ? "sticky bottom-4 rounded-lg border border-gray-200 bg-white p-4 text-sm shadow-lg"
              : ""
          }
        >
          {/* Always there: screen readers announce a change in it, not its arrival */}
          <p role="status" className="text-green-600">
            {infoMessage}
          </p>
          {errorMessage && (
            <p role="alert" className="text-red-600">
              {errorMessage}
            </p>
          )}
        </div>
      </div>
    </EnterpriseLayout>
  );
}
