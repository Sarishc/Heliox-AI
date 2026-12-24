"use client";

import { useCallback, useEffect, useState } from "react";
import { EnterpriseLayout } from "@/components/layout/EnterpriseLayout";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/Modal";
import { PageHeader } from "@/components/ui/PageHeader";
import { fetchJson } from "@/lib/api";

type Role = "owner" | "admin" | "viewer";

interface Member {
  id: string;
  email: string;
  full_name: string | null;
  role: Role;
  is_you: boolean;
  created_at: string;
}

interface Invite {
  id: string;
  email: string;
  role: Role;
  expires_at: string;
}

const ROLES: { value: Role; label: string; can: string }[] = [
  { value: "owner", label: "Owner", can: "everything, including choosing other owners" },
  { value: "admin", label: "Admin", can: "manage members, API keys and settings" },
  { value: "viewer", label: "Viewer", can: "see dashboards and reports" },
];

const fieldClass = "rounded-md border border-border bg-background px-3 py-2 text-sm text-foreground disabled:opacity-60";
const message = (err: unknown) => (err instanceof Error ? err.message : "Something went wrong. Try again.");
const shortDate = (value: string) => new Date(value).toLocaleDateString();

export default function MembersPage() {
  const [teamId, setTeamId] = useState<string | null>(null);
  const [myRole, setMyRole] = useState<string | null>(null);
  const [members, setMembers] = useState<Member[]>([]);
  const [invites, setInvites] = useState<Invite[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("viewer");
  const [link, setLink] = useState<{ email: string; url: string } | null>(null);
  const [removing, setRemoving] = useState<Member | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const isOwner = myRole === "owner";
  const canManage = isOwner || myRole === "admin";
  const grantable = ROLES.filter((r) => isOwner || r.value !== "owner");

  const load = useCallback(
    () =>
      fetchJson<{ team_id: string; role: string }>("/api/v1/me").then(async (me) => {
        setTeamId(me.team_id || null);
        setMyRole(me.role);
        if (!me.team_id || (me.role !== "owner" && me.role !== "admin")) return;
        const [memberRows, inviteRows] = await Promise.all([
          fetchJson<Member[]>(`/api/v1/teams/${me.team_id}/members`),
          fetchJson<Invite[]>(`/api/v1/teams/${me.team_id}/invites`),
        ]);
        setMembers(memberRows);
        setInvites(inviteRows);
      }),
    []
  );

  useEffect(() => {
    load()
      .catch((err) => setLoadError(message(err)))
      .finally(() => setLoading(false));
  }, [load]);

  /** Run one change, then show the server's current list whether or not it worked. */
  const change = async (action: () => Promise<string>) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      setNotice(await action());
    } catch (err) {
      setError(message(err));
    }
    await load().catch((err) => setError(message(err)));
    setBusy(false);
  };

  const invite = (event: React.FormEvent) => {
    event.preventDefault();
    const address = email.trim().toLowerCase();
    setLink(null);
    return change(async () => {
      const created = await fetchJson<{ invite_link: string }>(`/api/v1/teams/${teamId}/invites`, {
        method: "POST",
        body: JSON.stringify({ email: address, role }),
      });
      setLink({ email: address, url: created.invite_link });
      setEmail("");
      return `Invite for ${address} created.`;
    });
  };

  const changeRole = (member: Member, next: Role) =>
    change(async () => {
      await fetchJson(`/api/v1/teams/${teamId}/members/${member.id}`, {
        method: "PUT",
        body: JSON.stringify({ role: next }),
      });
      return `${member.email} is now ${next === "viewer" ? "a" : "an"} ${next}.`;
    });

  const remove = async (member: Member) => {
    await change(async () => {
      await fetchJson(`/api/v1/teams/${teamId}/members/${member.id}`, { method: "DELETE" });
      const removed = `${member.email} was removed from the team.`;
      const keys = await fetchJson<{ is_active: boolean; creator_left: boolean; created_by: string | null }[]>(
        `/api/v1/teams/${teamId}/api-keys`
      ).catch(() => []); // Settings shows it too
      const left = keys.filter((key) => key.is_active && key.creator_left && key.created_by === member.email).length;
      if (left === 0) return removed;
      const count = left === 1 ? "An API key they created still works" : `${left} API keys they created still work`;
      return `${removed} ${count}. Rotate or revoke ${left === 1 ? "it" : "them"} in Settings.`;
    });
    setRemoving(null);
  };

  const revoke = (target: Invite) =>
    change(async () => {
      await fetchJson(`/api/v1/teams/${teamId}/invites/${target.id}`, { method: "DELETE" });
      setLink((current) => (current?.email === target.email ? null : current));
      return `Invite for ${target.email} revoked.`;
    });

  const copyLink = async (url: string) => {
    try {
      await navigator.clipboard.writeText(url);
      setNotice("Invite link copied.");
    } catch {
      setError("Your browser blocked copying. Select the link and copy it yourself.");
    }
  };

  return (
    <EnterpriseLayout>
      <div className="max-w-4xl space-y-6">
        <PageHeader title="Team members" description="Invite teammates, change what they can do, or remove them." />

        {loading && <p className="text-sm text-muted-foreground">Loading members…</p>}
        {loadError && (
          <p role="alert" className="text-sm text-red-600">
            Couldn&apos;t load your team: {loadError}
          </p>
        )}
        {!loading && !loadError && !canManage && (
          <p className="text-sm text-muted-foreground">
            Only owners and admins can see and manage members. Ask one of them to make changes.
          </p>
        )}

        {canManage && (
          <>
            <div aria-live="polite" className="text-sm">
              {notice && <p className="text-green-600">{notice}</p>}
              {error && (
                <p role="alert" className="text-red-600">
                  {error}
                </p>
              )}
            </div>

            <section className="rounded-xl border border-border bg-card p-6">
              <h2 className="text-lg font-semibold text-foreground">Invite a teammate</h2>
              <form onSubmit={invite} className="mt-4 flex flex-wrap items-center gap-2">
                <input
                  type="email"
                  required
                  aria-label="Email to invite"
                  placeholder="teammate@company.com"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  className={`${fieldClass} min-w-0 flex-1`}
                />
                <select
                  aria-label="Role for the invite"
                  value={role}
                  onChange={(e) => setRole(e.target.value as Role)}
                  className={fieldClass}
                >
                  {grantable.map((r) => (
                    <option key={r.value} value={r.value}>
                      {r.label}
                    </option>
                  ))}
                </select>
                <Button type="submit" disabled={busy}>
                  Create invite
                </Button>
              </form>
              <ul className="mt-3 space-y-1 text-sm text-muted-foreground">
                {grantable.map((r) => (
                  <li key={r.value}>
                    <span className="font-medium text-foreground">{r.label}:</span> {r.can}
                  </li>
                ))}
              </ul>
              {link && (
                <div className="mt-4 rounded-md border border-border bg-muted/40 p-3 text-sm">
                  <p className="text-foreground">
                    Send this link to {link.email}. Heliox doesn&apos;t email it, and it is shown only once.
                  </p>
                  <div className="mt-2 flex items-center gap-2">
                    <code data-testid="invite-link" className="min-w-0 flex-1 break-all text-foreground">
                      {link.url}
                    </code>
                    <Button size="sm" variant="secondary" onClick={() => copyLink(link.url)}>
                      Copy link
                    </Button>
                  </div>
                </div>
              )}
            </section>

            <section className="rounded-xl border border-border bg-card p-6">
              <h2 className="text-lg font-semibold text-foreground">Members</h2>
              <ul className="mt-4 divide-y divide-border">
                {members.map((member) => {
                  // Only owners may touch owners; changing yourself is left to another owner or admin
                  const locked = member.is_you || (member.role === "owner" && !isOwner);
                  return (
                    <li key={member.id} data-testid="member" className="flex flex-wrap items-center gap-3 py-3 text-sm">
                      <div className="min-w-0 flex-1">
                        <p className="truncate font-medium text-foreground">
                          {member.full_name || member.email}
                          {member.is_you && <span className="text-muted-foreground"> (you)</span>}
                        </p>
                        <p className="truncate text-muted-foreground">
                          {member.email} · joined {shortDate(member.created_at)}
                        </p>
                      </div>
                      <select
                        aria-label={`Role of ${member.email}`}
                        value={member.role}
                        disabled={locked || busy}
                        onChange={(e) => changeRole(member, e.target.value as Role)}
                        className={fieldClass}
                      >
                        {ROLES.filter((r) => isOwner || r.value !== "owner" || member.role === "owner").map((r) => (
                          <option key={r.value} value={r.value}>
                            {r.label}
                          </option>
                        ))}
                      </select>
                      {!locked && (
                        <Button
                          size="sm"
                          variant="ghost"
                          disabled={busy}
                          aria-label={`Remove ${member.email}`}
                          onClick={() => setRemoving(member)}
                        >
                          Remove
                        </Button>
                      )}
                    </li>
                  );
                })}
              </ul>
            </section>

            <section className="rounded-xl border border-border bg-card p-6">
              <h2 className="text-lg font-semibold text-foreground">Pending invites</h2>
              {invites.length === 0 ? (
                <p className="mt-2 text-sm text-muted-foreground">No one is waiting to join.</p>
              ) : (
                <ul className="mt-4 divide-y divide-border">
                  {invites.map((item) => (
                    <li key={item.id} className="flex items-center justify-between gap-3 py-3 text-sm">
                      <p className="min-w-0 truncate text-foreground">
                        {item.email}{" "}
                        <span className="text-muted-foreground">
                          ({item.role}, expires {shortDate(item.expires_at)})
                        </span>
                      </p>
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={busy}
                        aria-label={`Revoke the invite for ${item.email}`}
                        onClick={() => revoke(item)}
                      >
                        Revoke
                      </Button>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </>
        )}
      </div>

      <ConfirmDialog
        isOpen={removing !== null}
        onClose={() => setRemoving(null)}
        onConfirm={() => removing && remove(removing)}
        title="Remove member"
        message={`${removing?.email ?? "This person"} will lose access to this team right away. You can invite them again later.`}
        confirmText="Remove from team"
        variant="danger"
        loading={busy}
      />
    </EnterpriseLayout>
  );
}
