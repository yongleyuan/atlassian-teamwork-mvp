"use client";

import "@xyflow/react/dist/style.css";

import { Background, Controls, MiniMap, ReactFlow } from "@xyflow/react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useState } from "react";

import AppShell from "@/components/AppShell";
import { Card, ErrorBox, SyntheticBadge, TypeBadge } from "@/components/ui";
import { api, qs } from "@/lib/api";
import { layout } from "@/lib/graphLayout";
import type { GraphData, NodeView } from "@/lib/types";

function GraphExplorer() {
  const router = useRouter();
  const params = useSearchParams();
  const entityId = params.get("entity");
  const [depth, setDepth] = useState(1);
  const [data, setData] = useState<GraphData | null>(null);
  const [selected, setSelected] = useState<NodeView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [projects, setProjects] = useState<NodeView[]>([]);
  const [filter, setFilter] = useState("");
  const [matches, setMatches] = useState<NodeView[]>([]);

  useEffect(() => {
    api<{ items: NodeView[] }>("/api/entities?type=Project&limit=50").then((r) => setProjects(r.items)).catch(() => undefined);
  }, []);

  useEffect(() => {
    if (!entityId) return;
    setError(null);
    api<GraphData>(`/api/graph${qs({ entity_id: entityId, depth })}`)
      .then((g) => { setData(g); setSelected(g.nodes.find((n) => n.id === g.root) ?? null); })
      .catch((e) => setError(e.message));
  }, [entityId, depth]);

  useEffect(() => {
    if (filter.length < 2) { setMatches([]); return; }
    const t = setTimeout(() => {
      api<{ items: NodeView[] }>(`/api/entities${qs({ q: filter, limit: 10 })}`).then((r) => setMatches(r.items)).catch(() => undefined);
    }, 250);
    return () => clearTimeout(t);
  }, [filter]);

  const flow = useMemo(() => (data ? layout(data) : { nodes: [], edges: [] }), [data]);
  const open = (id: string) => router.push(`/graph?entity=${id}`);

  return (
    <>
      <h1>Graph explorer</h1>
      <Card>
        <div className="row">
          <span className="muted small">Projects:</span>
          {projects.map((p) => (
            <button key={p.id} onClick={() => open(p.id)}>{p.title}</button>
          ))}
          <input className="grow" placeholder="…or find any entity by title / key" value={filter} onChange={(e) => setFilter(e.target.value)} aria-label="Find entity" />
          <label className="row small">
            Depth
            <select value={depth} onChange={(e) => setDepth(Number(e.target.value))}>
              <option value={1}>1 hop</option>
              <option value={2}>2 hops</option>
            </select>
          </label>
        </div>
        {!!matches.length && (
          <div className="row" style={{ marginTop: "0.5rem" }}>
            {matches.map((m) => (
              <button key={m.id} onClick={() => { setFilter(""); open(m.id); }}>
                <TypeBadge type={m.entity_type} /> {m.title}
              </button>
            ))}
          </div>
        )}
      </Card>
      <ErrorBox error={error} />
      {!entityId && <p className="muted">Pick a project or search for an entity to explore its connections.</p>}
      {data && (
        <div className="grid" style={{ gridTemplateColumns: "1fr 280px" }}>
          <div className="graph-canvas">
            <ReactFlow nodes={flow.nodes} edges={flow.edges} fitView minZoom={0.2}
              onNodeClick={(_, n) => setSelected((n.data as { entity: NodeView }).entity)}
              onNodeDoubleClick={(_, n) => open(n.id)}>
              <Background />
              <Controls />
              <MiniMap pannable zoomable />
            </ReactFlow>
          </div>
          <Card title="Selected">
            {selected ? (
              <div className="stack">
                <div className="row"><TypeBadge type={selected.entity_type} /><SyntheticBadge show={selected.is_synthetic} /></div>
                <strong>{selected.title}</strong>
                {selected.status && <span className="muted small">Status: {selected.status}</span>}
                <span className="muted small">{selected.source_name}</span>
                <Link href={`/entities/${selected.id}`}>Open details</Link>
                {selected.id !== data.root && <button onClick={() => open(selected.id)}>Centre graph here</button>}
                {selected.source_url && <a href={selected.source_url} target="_blank" rel="noopener noreferrer">Open source ↗</a>}
              </div>
            ) : <p className="muted">Click a node.</p>}
            <p className="muted small">
              {data.nodes.length} nodes · {data.edges.length} edges{data.truncated ? " · truncated" : ""}. Dashed edges are
              inferred text mentions. Double-click a node to re-centre.
            </p>
          </Card>
        </div>
      )}
    </>
  );
}

export default function Page() {
  return (
    <AppShell>
      <Suspense>
        <GraphExplorer />
      </Suspense>
    </AppShell>
  );
}
