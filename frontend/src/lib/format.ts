/** Pure helpers shared by pages (unit-tested in tests/format.test.ts). */
import type { SpanView } from "./types";

export type AnswerSegment = { kind: "text"; text: string } | { kind: "cite"; id: string };

/** Split an answer into text and `[S#]` citation markers so markers can render as links. */
export function parseAnswer(answer: string): AnswerSegment[] {
  const out: AnswerSegment[] = [];
  const re = /\[(S\d{1,2})\]/g;
  let last = 0;
  for (let m = re.exec(answer); m; m = re.exec(answer)) {
    if (m.index > last) out.push({ kind: "text", text: answer.slice(last, m.index) });
    out.push({ kind: "cite", id: m[1] });
    last = m.index + m[0].length;
  }
  if (last < answer.length) out.push({ kind: "text", text: answer.slice(last) });
  return out;
}

export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "–";
  if (ms < 1) return "<1 ms";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  return `${(ms / 1000).toFixed(ms < 10_000 ? 2 : 1)} s`;
}

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return "never";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

/** Order spans depth-first (parent before children) and compute their depth for a waterfall. */
export function spanTree(spans: SpanView[]): (SpanView & { depth: number })[] {
  const children = new Map<string | null, SpanView[]>();
  const ids = new Set(spans.map((s) => s.span_id));
  for (const s of spans) {
    const parent = s.parent_span_id && ids.has(s.parent_span_id) ? s.parent_span_id : null;
    children.set(parent, [...(children.get(parent) || []), s]);
  }
  for (const list of children.values()) list.sort((a, b) => a.offset_ms - b.offset_ms);
  const out: (SpanView & { depth: number })[] = [];
  const walk = (parent: string | null, depth: number) => {
    for (const s of children.get(parent) || []) {
      out.push({ ...s, depth });
      walk(s.span_id, depth + 1);
    }
  };
  walk(null, 0);
  return out;
}

export const SOURCE_LABEL: Record<string, string> = { jira: "Jira", google_drive: "Google Drive", local: "Local files" };

export const OAUTH_REASON: Record<string, string> = {
  access_denied: "You declined access at the provider.",
  invalid_state: "The sign-in link was not valid for this session. Please try again.",
  state_reused: "That sign-in link was already used. Please start again.",
  state_expired: "The sign-in link expired (10 minutes). Please start again.",
  provider_mismatch: "The response came from a different provider than expected.",
  session_mismatch: "Your session changed during sign-in. Please start again.",
  exchange_failed: "The provider did not accept the authorisation. Check the OAuth configuration.",
  missing_code: "The provider did not return an authorisation code.",
  provider_error: "The provider reported an error.",
};
