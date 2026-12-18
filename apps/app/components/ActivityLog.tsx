"use client";

import { useCallback, useEffect, useState } from "react";
import { activityDetails, activityTitle } from "@/lib/activity";
import { fetchJson } from "@/lib/api";

interface Activity {
  id: string;
  actor_type: string;
  actor_name?: string | null;
  action: string;
  metadata: Record<string, unknown>;
  created_at: string;
}

const PAGE = 20;
const WITHOUT_NAME: Record<string, string> = { system: "Heliox", admin: "Heliox support", api_key: "A deleted API key" };

/** Who changed what in the team, newest first. The API allows owners and admins only. */
export default function ActivityLog({ teamId, refreshKey }: { teamId: string; refreshKey?: unknown }) {
  const [entries, setEntries] = useState<Activity[] | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [failed, setFailed] = useState(false);

  const load = useCallback(
    (offset: number) =>
      fetchJson<Activity[]>(`/api/v1/teams/${teamId}/audit-logs?limit=${PAGE}&offset=${offset}`).then(
        (page) => {
          setFailed(false);
          // Something recorded meanwhile shifts the pages, so an entry can come twice
          setEntries((shown) => {
            const before = offset ? shown ?? [] : [];
            const known = new Set(before.map((entry) => entry.id));
            return [...before, ...page.filter((entry) => !known.has(entry.id))];
          });
          setHasMore(page.length === PAGE);
        },
        () => setFailed(true)
      ),
    [teamId]
  );

  useEffect(() => {
    void load(0);
  }, [load, refreshKey]);

  return (
    <section aria-labelledby="activity-log" className="rounded-lg border border-gray-200 bg-white p-6">
      <h2 id="activity-log" className="text-lg font-semibold text-gray-900">
        Activity log
      </h2>
      <p className="mt-1 text-sm text-gray-500">Who changed what in this team. Only owners and admins see it.</p>
      {entries?.length === 0 && !failed && <p className="mt-3 text-sm text-gray-500">Nothing recorded yet.</p>}
      {entries && entries.length > 0 && (
        <ul className="mt-3 divide-y divide-border text-sm">
          {entries.map((entry) => {
            const details = activityDetails(entry.metadata);
            return (
              <li key={entry.id} className="py-2.5">
                <p className="font-medium text-gray-900">{activityTitle(entry.action)}</p>
                {details && <p className="break-words text-gray-600">{details}</p>}
                <p className="text-gray-500">
                  {entry.actor_name ?? WITHOUT_NAME[entry.actor_type] ?? "A former member"} ·{" "}
                  <time dateTime={entry.created_at}>{new Date(entry.created_at).toLocaleString()}</time>
                </p>
              </li>
            );
          })}
        </ul>
      )}
      {failed && (
        <p role="alert" className="mt-3 text-sm text-red-600">
          The activity log couldn&apos;t be loaded.{" "}
          <button
            onClick={() => {
              setFailed(false); // the message goes while the retry runs
              void load(entries?.length ?? 0);
            }}
            className="underline"
          >
            Try again
          </button>
        </p>
      )}
      {hasMore && !failed && (
        <button
          onClick={() => void load(entries?.length ?? 0)}
          className="mt-3 rounded-md border border-gray-200 px-3 py-1.5 text-sm text-gray-700"
        >
          Show older
        </button>
      )}
    </section>
  );
}
