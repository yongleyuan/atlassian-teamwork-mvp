"use client";

import { useSearchParams } from "next/navigation";
import { type FormEvent, Suspense, useCallback, useEffect, useState } from "react";

import AppShell from "@/components/AppShell";
import { Card, ErrorBox, StatusPill, SyntheticBadge, TraceLink } from "@/components/ui";
import { api } from "@/lib/api";
import { formatBytes, formatDate, OAUTH_REASON, SOURCE_LABEL } from "@/lib/format";
import { pickDriveFiles, type PickerConfig } from "@/lib/googlePicker";
import type { Connection, Job, Source } from "@/lib/types";

type Integrations = { providers: Record<"jira" | "google", { configured: boolean }>; connections: Connection[] };
type JiraProject = { id: string; key: string; name: string; selected: boolean };

function OAuthBanner() {
  const params = useSearchParams();
  const status = params.get("oauth");
  const provider = params.get("provider") === "google" ? "Google Drive" : "Jira";
  if (status === "connected")
    return <div className="alert alert-ok">{provider} connected. Choose what to sync below.</div>;
  if (status === "error")
    return (
      <div className="alert alert-error">
        Could not connect {provider}: {OAUTH_REASON[params.get("reason") ?? ""] ?? "unknown error"}
      </div>
    );
  return null;
}

function JobSummary({ job }: { job: Job | null }) {
  if (!job) return <span className="muted small">Never synced</span>;
  const s = job.stats;
  return (
    <div className="small">
      <div className="row">
        <StatusPill status={job.status} />
        {job.status === "succeeded" && (
          <span className="muted">
            +{s.created ?? 0} new · {s.updated ?? 0} updated · {s.deleted ?? 0} removed
            {s.partial ? " · partial" : ""}
          </span>
        )}
        <TraceLink traceId={job.trace_id} />
      </div>
      {job.error && <div className="alert alert-error" style={{ margin: "0.4rem 0 0" }}>{job.error}</div>}
      {!!s.item_errors?.length && (
        <details>
          <summary className="muted">{s.item_errors.length} item problem(s)</summary>
          <ul>
            {s.item_errors.map((e, i) => (
              <li key={i}><strong>{e.item}</strong>: {e.error}</li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

function JiraProjectsModal({ source, onClose, onSaved }: { source: Source; onClose: () => void; onSaved: () => void }) {
  const [projects, setProjects] = useState<JiraProject[] | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<{ projects: JiraProject[] }>(`/api/sources/${source.id}/jira/projects`)
      .then((r) => { setProjects(r.projects); setPicked(new Set(r.projects.filter((p) => p.selected).map((p) => p.key))); })
      .catch((e) => setError(e.message));
  }, [source.id]);

  async function save() {
    try {
      await api(`/api/sources/${source.id}/resources`, { method: "PUT", json: { jira_project_keys: [...picked] } });
      onSaved();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="Choose Jira projects">
      <div className="modal stack">
        <h2>Choose Jira projects — {source.config.site_name}</h2>
        <ErrorBox error={error} />
        {!projects && !error && <p className="muted">Loading projects…</p>}
        {projects?.map((p) => (
          <label key={p.key} className="row">
            <input type="checkbox" checked={picked.has(p.key)}
              onChange={(e) => { const n = new Set(picked); if (e.target.checked) n.add(p.key); else n.delete(p.key); setPicked(n); }} />
            <strong>{p.key}</strong> {p.name}
          </label>
        ))}
        {projects && !projects.length && <p className="muted">Your Jira account cannot browse any projects on this site.</p>}
        <p className="muted small">Unticking a project removes its data immediately. Saving starts a sync.</p>
        <div className="row">
          <button className="primary" onClick={save} disabled={!projects}>Save &amp; sync</button>
          <button onClick={onClose}>Cancel</button>
        </div>
      </div>
    </div>
  );
}

function SourceCard({ source, reload }: { source: Source; reload: () => void }) {
  const [error, setError] = useState<string | null>(null);
  const [jiraOpen, setJiraOpen] = useState(false);
  const busy = ["queued", "syncing"].includes(source.status);

  const run = async (fn: () => Promise<unknown>) => {
    setError(null);
    try { await fn(); reload(); } catch (e) { setError((e as Error).message); }
  };

  async function chooseDrive() {
    await run(async () => {
      const cfg = await api<PickerConfig>("/api/integrations/google/picker-config");
      const ids = await pickDriveFiles(cfg);
      if (!ids.length) return;
      const existing = source.selected_resources.map((r) => r.external_id);
      const r = await api<{ rejected: { id: string; reason: string }[] }>(`/api/sources/${source.id}/resources`, {
        method: "PUT", json: { drive_file_ids: [...new Set([...existing, ...ids])] },
      });
      if (r.rejected.length) setError(`${r.rejected.length} item(s) not accessible: ${r.rejected.map((x) => x.reason).join("; ")}`);
    });
  }

  async function addFiles(files: FileList | null) {
    if (!files?.length) return;
    const form = new FormData();
    Array.from(files).forEach((f) => form.append("files", f));
    form.append("source_id", source.id);
    await run(() => api("/api/ingestion/import", { form }));
  }

  const counts = Object.entries(source.entity_counts);
  return (
    <Card
      title={<>{source.name} <SyntheticBadge show={source.is_synthetic} /></>}
      actions={
        <>
          {source.source_type === "jira" && <button onClick={() => setJiraOpen(true)}>Choose projects</button>}
          {source.source_type === "google_drive" && <button onClick={chooseDrive}>Choose files</button>}
          {source.source_type === "local" && (
            <label className="button">
              Add files
              <input type="file" multiple accept=".json,.csv,.md,.markdown,.txt" hidden onChange={(e) => addFiles(e.target.files)} />
            </label>
          )}
          <button className="primary" disabled={busy} onClick={() => run(() => api(`/api/sources/${source.id}/sync`, { method: "POST" }))}>
            {busy ? "Syncing…" : "Sync now"}
          </button>
          {source.source_type === "local" && (
            <button className="danger" onClick={() => confirm(`Delete "${source.name}" and all its data?`) &&
              run(() => api(`/api/sources/${source.id}`, { method: "DELETE" }))}>Delete</button>
          )}
        </>
      }
    >
      <ErrorBox error={error} />
      <div className="row muted small">
        <span>{SOURCE_LABEL[source.source_type]}</span>
        {source.config.site_url && <a href={source.config.site_url} target="_blank" rel="noopener noreferrer">{source.config.site_url}</a>}
        <StatusPill status={source.status} />
        <span>Last synced: {formatDate(source.last_synced_at)}</span>
        {counts.length > 0 && <span>{counts.map(([t, n]) => `${n} ${t}`).join(" · ")}</span>}
      </div>
      {!!source.selected_resources.length && (
        <table style={{ marginTop: "0.5rem" }}>
          <tbody>
            {source.selected_resources.map((r) => (
              <tr key={r.id}>
                <td>{r.display_name || r.external_id}</td>
                <td className="muted small">{r.resource_type.replace("_", " ")}</td>
                <td>
                  <button className="danger" onClick={() => confirm("Stop syncing this and remove its data?") &&
                    run(() => api(`/api/sources/${source.id}/resources/${r.id}`, { method: "DELETE" }))}>Remove</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {source.source_type !== "local" && !source.selected_resources.length && (
        <p className="muted small">Nothing selected yet — nothing will be read from this source.</p>
      )}
      {!!source.files.length && (
        <table style={{ marginTop: "0.5rem" }}>
          <tbody>
            {source.files.map((f) => (
              <tr key={f.id}>
                <td>{f.filename}</td>
                <td className="muted small">{formatBytes(f.size_bytes)}</td>
                <td>
                  <button className="danger" onClick={() => run(() => api(`/api/sources/${source.id}/files/${f.id}`, { method: "DELETE" }))}>Remove</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div style={{ marginTop: "0.5rem" }}><JobSummary job={source.last_job} /></div>
      {jiraOpen && <JiraProjectsModal source={source} onClose={() => setJiraOpen(false)} onSaved={() => { setJiraOpen(false); reload(); }} />}
    </Card>
  );
}

function ImportCard({ reload }: { reload: () => void }) {
  const [files, setFiles] = useState<FileList | null>(null);
  const [name, setName] = useState("Local uploads");
  const [synthetic, setSynthetic] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!files?.length) return;
    const form = new FormData();
    Array.from(files).forEach((f) => form.append("files", f));
    form.append("source_name", name);
    form.append("synthetic", String(synthetic));
    setBusy(true);
    setError(null);
    try {
      await api("/api/ingestion/import", { form });
      (e.target as HTMLFormElement).reset();
      setFiles(null);
      reload();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Import files (JSON, CSV, Markdown)">
      <ErrorBox error={error} />
      <form className="stack" onSubmit={submit}>
        <input type="file" multiple accept=".json,.csv,.md,.markdown,.txt" onChange={(e) => setFiles(e.target.files)} aria-label="Files to import" />
        <div className="row">
          <label className="row">Source name <input value={name} onChange={(e) => setName(e.target.value)} maxLength={200} /></label>
          <label className="row">
            <input type="checkbox" checked={synthetic} onChange={(e) => setSynthetic(e.target.checked)} />
            Mark as synthetic sample data
          </label>
          <button className="primary" disabled={busy || !files?.length}>{busy ? "Uploading…" : "Import"}</button>
        </div>
        <p className="muted small">
          Offline/demo channel. The repository ships fictional sample data in <code>sample_data/northwind/</code>.
        </p>
      </form>
    </Card>
  );
}

function Sources() {
  const [integrations, setIntegrations] = useState<Integrations | null>(null);
  const [sources, setSources] = useState<Source[]>([]);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(() => {
    Promise.all([api<Integrations>("/api/integrations"), api<{ sources: Source[] }>("/api/sources")])
      .then(([i, s]) => { setIntegrations(i); setSources(s.sources); })
      .catch((e) => setError(e.message));
  }, []);

  useEffect(reload, [reload]);
  useEffect(() => {
    if (!sources.some((s) => ["queued", "syncing"].includes(s.status))) return;
    const t = setInterval(reload, 2000);
    return () => clearInterval(t);
  }, [sources, reload]);

  async function connect(provider: "jira" | "google") {
    try {
      const r = await api<{ authorization_url: string }>(`/api/integrations/${provider}/authorize`, { method: "POST" });
      window.location.assign(r.authorization_url);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function disconnect(c: Connection) {
    if (!confirm(`Disconnect ${c.account_label}? All data synced from it will be deleted.`)) return;
    try { await api(`/api/integrations/connections/${c.id}`, { method: "DELETE" }); reload(); } catch (e) { setError((e as Error).message); }
  }

  return (
    <>
      <h1>Sources</h1>
      <OAuthBanner />
      <ErrorBox error={error} />
      <Card title="Connections" actions={
        <>
          <button onClick={() => connect("jira")} disabled={!integrations?.providers.jira.configured}
            title={integrations?.providers.jira.configured ? "" : "Server has no Atlassian OAuth credentials (docs/setup/atlassian-oauth.md)"}>
            Connect Jira Cloud
          </button>
          <button onClick={() => connect("google")} disabled={!integrations?.providers.google.configured}
            title={integrations?.providers.google.configured ? "" : "Server has no Google OAuth credentials (docs/setup/google-oauth.md)"}>
            Connect Google Drive
          </button>
        </>
      }>
        <table>
          <tbody>
            {integrations?.connections.map((c) => (
              <tr key={c.id}>
                <td><strong>{c.provider === "jira" ? "Jira Cloud" : "Google Drive"}</strong><div className="muted small">{c.account_label}</div></td>
                <td>
                  <StatusPill status={c.status} />
                  {c.last_error && <div className="muted small">{c.last_error}</div>}
                </td>
                <td className="muted small">Read-only · {c.scopes.length} scope(s)</td>
                <td className="row">
                  {c.status !== "active" && <button className="primary" onClick={() => connect(c.provider)}>Reconnect</button>}
                  <button className="danger" onClick={() => disconnect(c)}>Disconnect</button>
                </td>
              </tr>
            ))}
            {integrations && !integrations.connections.length && (
              <tr><td className="muted">No accounts connected. Connections are private to you and read-only.</td></tr>
            )}
          </tbody>
        </table>
      </Card>
      {sources.map((s) => <SourceCard key={s.id} source={s} reload={reload} />)}
      <ImportCard reload={reload} />
    </>
  );
}

export default function Page() {
  return (
    <AppShell>
      <Suspense>
        <Sources />
      </Suspense>
    </AppShell>
  );
}
