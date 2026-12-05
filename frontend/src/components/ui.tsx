"use client";

import Link from "next/link";
import type { ReactNode } from "react";

import { parseAnswer } from "@/lib/format";
import type { Citation, EntityType } from "@/lib/types";

export function SyntheticBadge({ show = true }: { show?: boolean }) {
  if (!show) return null;
  return (
    <span className="badge badge-synthetic" title="Fictional sample data for demos and tests">
      Synthetic sample data
    </span>
  );
}

export function TypeBadge({ type }: { type: EntityType | string }) {
  return <span className={`badge badge-type badge-${String(type).toLowerCase()}`}>{type}</span>;
}

export function StatusPill({ status }: { status: string }) {
  return <span className={`pill pill-${status.replace(/[^a-z_]/gi, "").toLowerCase()}`}>{status}</span>;
}

export function TraceLink({ traceId, label = "View trace" }: { traceId?: string | null; label?: string }) {
  if (!traceId) return null;
  return (
    <Link className="trace-link" href={`/traces/${traceId}`} title="Step-by-step telemetry for this run">
      {label}
    </Link>
  );
}

export function ErrorBox({ error }: { error: string | null }) {
  if (!error) return null;
  return (
    <div className="alert alert-error" role="alert">
      {error}
    </div>
  );
}

export function Card({ title, actions, children }: { title?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  return (
    <section className="card">
      {(title || actions) && (
        <header className="card-header">
          {title && <h2>{title}</h2>}
          {actions && <div className="card-actions">{actions}</div>}
        </header>
      )}
      {children}
    </section>
  );
}

/** Renders `[S#]` markers as anchor chips that jump to the matching citation card. */
export function AnswerText({ answer, citations }: { answer: string; citations: Citation[] }) {
  const ids = new Set(citations.map((c) => c.id));
  return (
    <div className="answer-text">
      {parseAnswer(answer).map((seg, i) =>
        seg.kind === "text" ? (
          <span key={i}>{seg.text}</span>
        ) : ids.has(seg.id) ? (
          <a key={i} className="cite-chip" href={`#cite-${seg.id}`} aria-label={`Citation ${seg.id}`}>
            {seg.id}
          </a>
        ) : null,
      )}
    </div>
  );
}

export function CitationCard({ c }: { c: Citation }) {
  return (
    <article className="citation" id={`cite-${c.id}`}>
      <header>
        <span className="cite-chip">{c.id}</span>
        <Link href={`/entities/${c.entity_id}`} className="citation-title">
          {c.key && !c.title.includes(c.key) ? `${c.key} · ` : ""}
          {c.title}
        </Link>
      </header>
      <div className="citation-meta">
        <TypeBadge type={c.entity_type} />
        <span className="muted">{c.source_name || c.source_type}</span>
        <SyntheticBadge show={c.is_synthetic} />
        {c.source_url && (
          <a href={c.source_url} target="_blank" rel="noopener noreferrer" className="muted">
            Open source ↗
          </a>
        )}
      </div>
      <p className="snippet">{c.snippet}</p>
    </article>
  );
}
