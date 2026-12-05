"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { type FormEvent, Suspense, useEffect, useState } from "react";

import AppShell from "@/components/AppShell";
import { Card, ErrorBox, StatusPill, SyntheticBadge, TraceLink, TypeBadge } from "@/components/ui";
import { api, qs } from "@/lib/api";
import type { SearchResult } from "@/lib/types";

const TYPES = ["", "Project", "WorkItem", "Document", "Meeting", "Person"];

function Search() {
  const router = useRouter();
  const params = useSearchParams();
  const [q, setQ] = useState(params.get("q") ?? "");
  const [type, setType] = useState(params.get("type") ?? "");
  const [project, setProject] = useState(params.get("project") ?? "");
  const [results, setResults] = useState<SearchResult[] | null>(null);
  const [traceId, setTraceId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const query = params.get("q");
    if (!query) return;
    setBusy(true);
    setError(null);
    api<{ results: SearchResult[]; trace_id: string }>(
      `/api/search${qs({ q: query, type: params.get("type"), project: params.get("project"), limit: 20 })}`,
    )
      .then((r) => {
        setResults(r.results);
        setTraceId(r.trace_id);
      })
      .catch((e) => setError(e.message))
      .finally(() => setBusy(false));
  }, [params]);

  function submit(e: FormEvent) {
    e.preventDefault();
    router.push(`/search${qs({ q, type, project })}`);
  }

  return (
    <>
      <h1>Unified search</h1>
      <Card>
        <form className="row" onSubmit={submit} role="search">
          <input className="grow" placeholder="Search work items, documents, meetings, people… (e.g. APP-101, API integration)"
            value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search query" required />
          <select value={type} onChange={(e) => setType(e.target.value)} aria-label="Entity type">
            {TYPES.map((t) => (
              <option key={t} value={t}>{t || "All types"}</option>
            ))}
          </select>
          <input placeholder="Project key" value={project} onChange={(e) => setProject(e.target.value.toUpperCase())}
            aria-label="Project key" style={{ width: 120 }} />
          <button className="primary" disabled={busy}>{busy ? "Searching…" : "Search"}</button>
        </form>
      </Card>
      <ErrorBox error={error} />
      {results && (
        <Card title={`${results.length} result${results.length === 1 ? "" : "s"}`} actions={<TraceLink traceId={traceId} label="How was this ranked?" />}>
          {results.map((r) => (
            <div className="result" key={r.entity_id}>
              <div className="row">
                <TypeBadge type={r.entity_type} />
                <Link className="result-title" href={`/entities/${r.entity_id}`}>
                  {r.key && !r.title.includes(r.key) ? `${r.key} · ` : ""}{r.title}
                </Link>
                {r.status && <StatusPill status={r.status} />}
                <SyntheticBadge show={r.is_synthetic} />
              </div>
              <div className="muted small">
                {r.source_name} · matched by {Object.keys(r.channels).join(" + ")} ·{" "}
                <Link href={`/graph?entity=${r.entity_id}`}>graph</Link>
                {r.source_url && (
                  <>
                    {" · "}
                    <a href={r.source_url} target="_blank" rel="noopener noreferrer">open source ↗</a>
                  </>
                )}
              </div>
              <p className="snippet">{r.snippet}</p>
            </div>
          ))}
          {!results.length && <p className="muted">Nothing found. Try different words.</p>}
        </Card>
      )}
    </>
  );
}

export default function Page() {
  return (
    <AppShell>
      <Suspense>
        <Search />
      </Suspense>
    </AppShell>
  );
}
