"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import AppShell from "@/components/AppShell";
import { Card, ErrorBox, StatusPill } from "@/components/ui";
import { api, qs } from "@/lib/api";
import { formatDate, formatDuration } from "@/lib/format";
import type { TraceSummary } from "@/lib/types";

const KINDS = ["", "chat", "search", "sync", "oauth", "selection", "evaluation"];

function Traces() {
  const router = useRouter();
  const params = useSearchParams();
  const kind = params.get("kind") ?? "";
  const status = params.get("status") ?? "";
  const [traces, setTraces] = useState<TraceSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<{ traces: TraceSummary[] }>(`/api/telemetry/traces${qs({ kind, status, limit: 100 })}`)
      .then((r) => setTraces(r.traces)).catch((e) => setError(e.message));
  }, [kind, status]);

  const set = (k: string, v: string) => router.push(`/traces${qs({ kind, status, [k]: v })}`);

  return (
    <>
      <h1>Telemetry</h1>
      <p className="muted">
        Every sync, search, AI answer and OAuth step is recorded as a trace of timed steps so it can be reviewed later.
        Only you can see your traces. They are kept for the configured retention period.
      </p>
      <Card>
        <div className="row">
          <select value={kind} onChange={(e) => set("kind", e.target.value)} aria-label="Kind">
            {KINDS.map((k) => <option key={k} value={k}>{k || "All kinds"}</option>)}
          </select>
          <select value={status} onChange={(e) => set("status", e.target.value)} aria-label="Status">
            <option value="">Any status</option>
            <option value="ok">ok</option>
            <option value="error">error</option>
          </select>
        </div>
      </Card>
      <ErrorBox error={error} />
      {traces && (
        <Card>
          <table>
            <thead>
              <tr><th>When</th><th>Kind</th><th>Operation</th><th>Status</th><th>Duration</th><th>Steps</th></tr>
            </thead>
            <tbody>
              {traces.map((t) => (
                <tr key={t.trace_id}>
                  <td className="small">{formatDate(t.started_at)}</td>
                  <td>{t.kind}</td>
                  <td>
                    <Link href={`/traces/${t.trace_id}`}>{t.name}</Link>
                    {typeof t.attributes.query === "string" && <div className="muted small">“{t.attributes.query}”</div>}
                    {typeof t.attributes.question === "string" && <div className="muted small">“{t.attributes.question}”</div>}
                    {t.error && <div className="small" style={{ color: "var(--danger)" }}>{t.error}</div>}
                  </td>
                  <td><StatusPill status={t.status} /></td>
                  <td>{formatDuration(t.duration_ms)}</td>
                  <td>{t.span_count}</td>
                </tr>
              ))}
              {!traces.length && <tr><td className="muted" colSpan={6}>No traces yet.</td></tr>}
            </tbody>
          </table>
        </Card>
      )}
    </>
  );
}

export default function Page() {
  return (
    <AppShell>
      <Suspense>
        <Traces />
      </Suspense>
    </AppShell>
  );
}
