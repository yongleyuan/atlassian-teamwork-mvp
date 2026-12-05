"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useMemo, useState } from "react";

import AppShell from "@/components/AppShell";
import { Card, ErrorBox, StatusPill } from "@/components/ui";
import { api } from "@/lib/api";
import { formatDate, formatDuration, spanTree } from "@/lib/format";
import type { TraceDetail } from "@/lib/types";

function TraceView() {
  const { id } = useParams<{ id: string }>();
  const [trace, setTrace] = useState<TraceDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);

  useEffect(() => {
    api<TraceDetail>(`/api/telemetry/traces/${id}`).then((t) => { setTrace(t); setOpen(t.spans[0]?.span_id ?? null); })
      .catch((e) => setError(e.message));
  }, [id]);

  const rows = useMemo(() => (trace ? spanTree(trace.spans) : []), [trace]);
  if (error) return <ErrorBox error={error} />;
  if (!trace) return <p className="muted">Loading…</p>;
  const total = Math.max(trace.duration_ms, 0.001);
  const selected = trace.spans.find((s) => s.span_id === open);

  return (
    <>
      <p><Link href="/traces">← All traces</Link></p>
      <h1>{trace.name}</h1>
      <div className="row muted small" style={{ marginBottom: "1rem" }}>
        <StatusPill status={trace.status} />
        <span>{trace.kind}</span>
        <span>{formatDate(trace.started_at)}</span>
        <span>{formatDuration(trace.duration_ms)}</span>
        <span>{trace.span_count} steps</span>
        <code>{trace.trace_id}</code>
      </div>
      {trace.error && <div className="alert alert-error">{trace.error}</div>}
      <Card title="Steps (waterfall)">
        {rows.map((s) => (
          <div key={s.span_id} className="waterfall-row" onClick={() => setOpen(s.span_id)}
            style={{ background: open === s.span_id ? "var(--accent-soft)" : undefined }}>
            <div style={{ paddingLeft: s.depth * 14 }} title={s.name}>
              {s.status === "error" ? "✗ " : ""}{s.name}
            </div>
            <div className="waterfall-track">
              <div className={`waterfall-bar ${s.status === "error" ? "error" : ""}`}
                style={{ left: `${(s.offset_ms / total) * 100}%`, width: `${Math.max((s.duration_ms / total) * 100, 0.3)}%` }} />
            </div>
            <div className="small muted" style={{ textAlign: "right" }}>{formatDuration(s.duration_ms)}</div>
          </div>
        ))}
      </Card>
      {selected && (
        <Card title={selected.name}>
          <div className="row small muted">
            <StatusPill status={selected.status} />
            <span>starts +{formatDuration(selected.offset_ms)}</span>
            <span>takes {formatDuration(selected.duration_ms)}</span>
          </div>
          {selected.error && <div className="alert alert-error" style={{ marginTop: "0.5rem" }}>{selected.error}</div>}
          <h3 className="small">Attributes</h3>
          <pre className="attrs">{JSON.stringify(selected.attributes, null, 2)}</pre>
          {!!selected.events.length && (
            <>
              <h3 className="small">Events</h3>
              <pre className="attrs">{JSON.stringify(selected.events, null, 2)}</pre>
            </>
          )}
        </Card>
      )}
    </>
  );
}

export default function Page() {
  return (
    <AppShell>
      <TraceView />
    </AppShell>
  );
}
