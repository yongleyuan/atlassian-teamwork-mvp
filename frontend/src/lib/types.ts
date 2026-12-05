/** Response shapes of the FastAPI backend (kept in sync with backend/app/api/*). */

export type EntityType = "Person" | "Project" | "WorkItem" | "Document" | "Meeting";

export interface Me { id: string; email: string; display_name: string; email_verified: boolean }

export interface NodeView {
  id: string; entity_type: EntityType; title: string; key: string | null; status: string | null;
  source_url: string; source_type: string | null; source_name: string | null; is_synthetic: boolean;
}

export interface EdgeView { id: string; from: string; to: string; relation_type: string; rule: string | null }

export interface GraphData { root: string; nodes: NodeView[]; edges: EdgeView[]; truncated: boolean }

export interface EntityDetail extends NodeView {
  external_id: string; content: string; attributes: Record<string, unknown>;
  created_at: string; updated_at: string; chunk_count: number;
  relationships: { direction: "incoming" | "outgoing"; relation_type: string; rule: string | null;
    entity: { id: string; title: string; entity_type: EntityType; key: string | null } }[];
}

export interface SearchResult {
  entity_id: string; title: string; entity_type: EntityType; key: string | null; status: string | null;
  source_url: string; source_id: string | null; source_name: string; source_type: string;
  is_synthetic: boolean; snippet: string; score: number; channels: Record<string, number>;
}

export interface Citation {
  id: string; entity_id: string; title: string; entity_type: EntityType; key: string | null;
  source_type: string; source_name: string; source_url: string; is_synthetic: boolean; snippet: string;
}

export interface ChatResponse {
  answer: string; citations: Citation[]; related_entities: { id: string; title: string; entity_type: EntityType }[];
  insufficient_evidence: boolean; conversation_id: string; provider: string; model: string; trace_id: string;
}

export interface Job {
  id: string; data_source_id: string; status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  trigger: string; attempts: number; stats: Record<string, unknown> & {
    created?: number; updated?: number; unchanged?: number; deleted?: number; failed?: number; partial?: boolean;
    item_errors?: { resource: string; item: string; error: string }[]; entity_counts?: Record<string, number>;
  };
  error: string; trace_id: string | null; created_at: string; started_at: string | null; finished_at: string | null;
}

export interface Source {
  id: string; name: string; source_type: "jira" | "google_drive" | "local"; status: string; is_synthetic: boolean;
  connection_id: string | null; config: { site_url?: string; site_name?: string; cloud_id?: string };
  last_synced_at: string | null; entity_counts: Record<string, number>;
  selected_resources: { id: string; resource_type: string; external_id: string; display_name: string }[];
  files: { id: string; filename: string; size_bytes: number; uploaded_at: string }[];
  last_job: Job | null;
}

export interface Connection {
  id: string; provider: "jira" | "google"; account_label: string; status: string; scopes: string[];
  access_expires_at: string | null; last_refreshed_at: string | null; last_error: string; created_at: string;
  sites: { id: string; name: string; url: string }[]; sources: { id: string; name: string; source_type: string }[];
}

export interface Overview {
  entity_counts: Record<EntityType, number>; relationships: number; chunks: number;
  sources: { id: string; name: string; source_type: string; status: string; is_synthetic: boolean; last_synced_at: string | null }[];
  recent_jobs: { id: string; data_source_id: string; status: string; created_at: string; finished_at: string | null; trace_id: string | null }[];
}

export interface TraceSummary {
  trace_id: string; kind: string; name: string; status: "ok" | "error"; error: string; started_at: string;
  duration_ms: number; span_count: number; attributes: Record<string, unknown>;
}

export interface SpanView {
  span_id: string; parent_span_id: string | null; name: string; status: "ok" | "error"; error: string;
  started_at: string; offset_ms: number; duration_ms: number; attributes: Record<string, unknown>;
  events: { name: string; offset_ms: number; [k: string]: unknown }[];
}

export interface TraceDetail extends TraceSummary { spans: SpanView[] }
