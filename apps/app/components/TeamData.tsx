"use client";

/** An owner downloads the team's data, deletes the team, or takes a deletion back (HLX-108). */

import { useEffect, useState } from "react";
import { fetchJson } from "@/lib/api";
import { forgetTeam } from "@/lib/team";
import { Button } from "@/components/ui/Button";
import { reasonOf } from "@/components/ui/LoadError";

const DAYS_TO_UNDO = 30;

export function TeamDataCard({ teamId }: { teamId: string }) {
  const [name, setName] = useState<string | null>(null);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchJson<{ name: string }>(`/api/v1/teams/${teamId}`)
      .then((team) => !cancelled && setName(team.name))
      .catch((e) => !cancelled && setError(`Your team's name couldn't be loaded. ${reasonOf(e) ?? ""}`.trim()));
    return () => {
      cancelled = true;
    };
  }, [teamId]);

  const remove = async () => {
    setBusy(true);
    setError(null);
    try {
      await fetchJson(`/api/v1/teams/${teamId}`, { method: "DELETE" });
      forgetTeam();
      window.location.assign("/"); // another team of theirs, or onboarding with the way back
    } catch (e) {
      setError(`The team wasn't deleted. ${reasonOf(e) ?? ""}`.trim());
      setBusy(false);
    }
  };

  return (
    <section aria-label="Team data" className="bg-white border border-gray-200 rounded-lg p-6 text-sm">
      <h2 className="text-lg font-semibold text-gray-900">Team data</h2>
      <p className="mt-1 text-gray-500">
        Download everything Heliox stores for your team as a zip file. Passwords, keys and tokens are left out.
      </p>
      <a
        href={`/api/v1/teams/${teamId}/export`}
        download
        className="mt-3 inline-block text-blue-600 hover:text-blue-700"
      >
        Download team data
      </a>

      <h3 className="mt-6 font-semibold text-gray-900">Delete this team</h3>
      <p className="mt-1 text-gray-500">
        Everyone loses access and API keys stop working at once. You can undo it for {DAYS_TO_UNDO} days. After that,
        all of the team&apos;s data is erased for good.
      </p>
      {name && (
        <div className="mt-3 flex flex-wrap items-end gap-3">
          <label className="text-gray-700">
            Type <strong>{name}</strong> to confirm
            <input
              value={typed}
              onChange={(e) => setTyped(e.target.value)}
              autoComplete="off"
              className="mt-1 block w-64 max-w-full border border-gray-300 rounded-md px-3 py-2"
            />
          </label>
          <Button variant="danger" loading={busy} disabled={busy || typed.trim() !== name.trim()} onClick={remove}>
            Delete team
          </Button>
        </div>
      )}
      {error && (
        <p role="alert" className="mt-3 text-red-600">
          {error}
        </p>
      )}
    </section>
  );
}

interface DeletedTeam {
  id: string;
  name: string;
  erase_at: string;
}

export function DeletedTeams() {
  const [teams, setTeams] = useState<DeletedTeam[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchJson<DeletedTeam[]>("/api/v1/teams/deleted", { skipAuthRedirect: true })
      .then((deleted) => !cancelled && setTeams(deleted))
      .catch(() => {
        // The page's own requests report auth or network problems
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const restore = async (team: DeletedTeam) => {
    setBusy(true);
    setError(null);
    try {
      await fetchJson(`/api/v1/teams/${team.id}/restore`, { method: "POST" });
      window.location.assign("/");
    } catch (e) {
      setError(`${team.name} wasn't restored. ${reasonOf(e) ?? ""}`.trim());
      setBusy(false);
    }
  };

  if (teams.length === 0) return null;
  return (
    <section
      aria-label="Deleted teams"
      className="mb-6 space-y-3 rounded-lg border border-border bg-card p-4 text-sm text-foreground"
    >
      {teams.map((team) => (
        <div key={team.id} className="flex flex-wrap items-center justify-between gap-3">
          <p className="min-w-0 flex-1 basis-60">
            <strong>{team.name}</strong> is deleted. Its data is erased for good after{" "}
            {new Date(team.erase_at).toLocaleDateString(undefined, { dateStyle: "long" })}.
          </p>
          <Button variant="outline" size="sm" disabled={busy} onClick={() => restore(team)}>
            Restore {team.name}
          </Button>
        </div>
      ))}
      {error && <p role="alert">{error}</p>}
    </section>
  );
}
