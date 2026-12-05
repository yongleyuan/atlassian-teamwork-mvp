"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import AppShell from "@/components/AppShell";
import { Card, ErrorBox, StatusPill, SyntheticBadge, TraceLink } from "@/components/ui";
import { api } from "@/lib/api";
import { formatDate, SOURCE_LABEL } from "@/lib/format";
import type { EntityType, Overview } from "@/lib/types";

const TYPES: EntityType[] = ["Project", "WorkItem", "Document", "Meeting", "Person"];

function Dashboard() {
  const [data, setData] = useState<Overview | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<Overview>("/api/stats/overview").then(setData).catch((e) => setError(e.message));
  }, []);

  if (error) return <ErrorBox error={error} />;
  if (!data) return <p className="muted">Loading…</p>;
  const empty = TYPES.every((t) => !data.entity_counts[t]);

  return (
    <>
      <h1>Dashboard</h1>
      {empty && (
        <div className="alert alert-info">
          No data yet. Go to <Link href="/sources">Sources</Link> to connect Jira or Google Drive, or import the synthetic
          sample data.
        </div>
      )}
      <div className="grid grid-5">
        {TYPES.map((t) => (
          <Card key={t}>
            <div className="stat">
              <div className="value">{data.entity_counts[t] ?? 0}</div>
              <Link href={`/search?type=${t}`} className="muted">
                {t === "WorkItem" ? "Work items" : t === "Person" ? "People" : `${t}s`}
              </Link>
            </div>
          </Card>
        ))}
      </div>
      <p className="muted small">
        {data.relationships} relationships · {data.chunks} indexed chunks
      </p>
      <div className="grid grid-2">
        <Card title="Sources" actions={<Link href="/sources">Manage</Link>}>
          <table>
            <tbody>
              {data.sources.map((s) => (
                <tr key={s.id}>
                  <td>
                    {s.name} <SyntheticBadge show={s.is_synthetic} />
                    <div className="muted small">{SOURCE_LABEL[s.source_type] ?? s.source_type}</div>
                  </td>
                  <td>
                    <StatusPill status={s.status} />
                  </td>
                  <td className="muted small">{formatDate(s.last_synced_at)}</td>
                </tr>
              ))}
              {!data.sources.length && (
                <tr>
                  <td className="muted">No sources yet.</td>
                </tr>
              )}
            </tbody>
          </table>
        </Card>
        <Card title="Recent sync jobs" actions={<Link href="/traces?kind=sync">All traces</Link>}>
          <table>
            <tbody>
              {data.recent_jobs.map((j) => (
                <tr key={j.id}>
                  <td>
                    <StatusPill status={j.status} />
                  </td>
                  <td className="muted small">{formatDate(j.created_at)}</td>
                  <td>
                    <TraceLink traceId={j.trace_id} />
                  </td>
                </tr>
              ))}
              {!data.recent_jobs.length && (
                <tr>
                  <td className="muted">No jobs yet.</td>
                </tr>
              )}
            </tbody>
          </table>
        </Card>
      </div>
    </>
  );
}

export default function Page() {
  return (
    <AppShell>
      <Dashboard />
    </AppShell>
  );
}
