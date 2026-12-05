"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";

import AppShell from "@/components/AppShell";
import { Card, ErrorBox, StatusPill, SyntheticBadge, TypeBadge } from "@/components/ui";
import { api } from "@/lib/api";
import { formatDate } from "@/lib/format";
import type { EntityDetail } from "@/lib/types";

function Entity() {
  const { id } = useParams<{ id: string }>();
  const [e, setE] = useState<EntityDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<EntityDetail>(`/api/entities/${id}`).then(setE).catch((err) => setError(err.message));
  }, [id]);

  if (error) return <ErrorBox error={error} />;
  if (!e) return <p className="muted">Loading…</p>;
  const attrs = Object.entries(e.attributes).filter(([k]) => !["key", "status"].includes(k));

  return (
    <>
      <div className="row">
        <TypeBadge type={e.entity_type} />
        <SyntheticBadge show={e.is_synthetic} />
        {e.status && <StatusPill status={e.status} />}
      </div>
      <h1>{e.key && !e.title.includes(e.key) ? `${e.key} · ` : ""}{e.title}</h1>
      <div className="row muted small" style={{ marginBottom: "1rem" }}>
        <span>{e.source_name ?? "Resolved across sources"}</span>
        {e.source_url && <a href={e.source_url} target="_blank" rel="noopener noreferrer">Open in source ↗</a>}
        <Link href={`/graph?entity=${e.id}`}>View in graph</Link>
        <span>Updated {formatDate(e.updated_at)}</span>
        <span>{e.chunk_count} indexed chunk{e.chunk_count === 1 ? "" : "s"}</span>
      </div>
      <div className="grid grid-2">
        <Card title="Relationships">
          <table>
            <tbody>
              {e.relationships.map((r, i) => (
                <tr key={i}>
                  <td className="muted small">
                    {r.direction === "outgoing" ? "this" : <TypeBadge type={r.entity.entity_type} />} {r.relation_type.replace("_", " ").toLowerCase()}{" "}
                    {r.direction === "outgoing" ? <TypeBadge type={r.entity.entity_type} /> : "this"}
                    {r.rule === "mention_scan" && <span title="Inferred from text"> (mention)</span>}
                  </td>
                  <td>
                    <Link href={`/entities/${r.entity.id}`}>
                      {r.entity.key && !r.entity.title.includes(r.entity.key) ? `${r.entity.key} · ` : ""}{r.entity.title}
                    </Link>
                  </td>
                </tr>
              ))}
              {!e.relationships.length && <tr><td className="muted">No relationships.</td></tr>}
            </tbody>
          </table>
        </Card>
        <Card title="Attributes">
          <table>
            <tbody>
              {attrs.map(([k, v]) => (
                <tr key={k}>
                  <th>{k}</th>
                  <td>{Array.isArray(v) ? v.join(", ") : String(v)}</td>
                </tr>
              ))}
              <tr><th>external id</th><td className="small">{e.external_id}</td></tr>
            </tbody>
          </table>
        </Card>
      </div>
      {e.content && (
        <Card title="Content">
          <div className="answer-text">{e.content}</div>
        </Card>
      )}
    </>
  );
}

export default function Page() {
  return (
    <AppShell>
      <Entity />
    </AppShell>
  );
}
