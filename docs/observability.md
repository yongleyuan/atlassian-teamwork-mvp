# Observability & telemetry

Goal: every intermediate step of every important operation (sync, search, AI answer,
OAuth refresh) can be reviewed afterwards — *what ran, in which order, how long it took,
what it found, and where it failed* — without ever recording secrets or document bodies.

There are three complementary signals:

| Signal | Where | Answers |
|--------|-------|---------|
| **Traces & spans** | `traces` / `trace_spans` tables (per user, RLS), API `/api/telemetry/traces`, UI trace viewer | "Why did *this* answer cite these documents?" "Which step of *this* sync failed?" |
| **Structured logs** | stdout (`LOG_FORMAT=json` for one JSON object per line) | Correlating events across API, worker and DB by `request_id` / `trace_id` |
| **Metrics** | `GET /metrics` (Prometheus) | Trends: latency percentiles per step, error rates, sync throughput, LLM token usage |

## 1. Traces

A **trace** is one operation (e.g. one chat question). It contains **spans** — timed steps
arranged as a tree (`parent_span_id`). Ids follow OpenTelemetry conventions
(32-hex trace id, 16-hex span id), so exporting to an OTel collector later only requires a
new `TraceSink`.

Each span records: `name`, `started_at`, `duration_ms`, `status` (`ok`/`error`), `error`
(exception type + message), `attributes` (counts, ids, scores, model names) and `events`
(timestamped sub-steps, e.g. "fetched page 3").

### Where trace ids surface

- Every API response carries `X-Request-ID`; logs carry both `request_id` and `trace_id`.
- Chat answers return `trace_id`; sync jobs store `trace_id` (column `sync_jobs.trace_id`).
- `GET /api/telemetry/traces?kind=chat&status=error&limit=50` lists your recent runs.
- `GET /api/telemetry/traces/{trace_id}` returns the full span tree with `offset_ms` per span
  (ready for a waterfall chart).

### Span catalogue

Span names are stable identifiers (they are also Prometheus label values). New parts add rows here.

| Span | Kind | Key attributes |
|------|------|----------------|
| *(root)* | any | operation-level attributes |
| `oauth.callback` (root) | oauth | provider, outcome, connection_id |
| `oauth.state.validate` | oauth | provider |
| `oauth.code.exchange` | oauth | provider, has_refresh_token, scope |
| `oauth.identity.fetch` | oauth | provider, sites |
| `oauth.sources.ensure` | oauth | provider, sources |
| `oauth.token.get` | (inside sync/search) | provider, outcome = cached / reused_concurrent_refresh / refreshed / reauth_required / error, token_version |
| `oauth.token.refresh` | (child of token.get) | provider, token_version, rotated |
| `oauth.revoke` | — | provider, revoked_at_provider |
| `sync.<source_type>` (root) | sync | job_id, source_id, source_type, outcome, partial |
| `sync.fetch` | sync | resources, records, item_errors, complete_resources |
| `sync.fetch.file` | sync | file_type, size_bytes, records, item_errors |
| `sync.persist` | sync | created, updated, unchanged, deleted, relationships, mentions, … |
| `sync.upsert_entities` | sync | records, created, updated, unchanged |
| `sync.aliases` | sync | aliases |
| `sync.resolve_people` | sync | people_seen, people_created, rules (matched_email / matched_account / matched_name / created) |
| `sync.relationships` | sync | created, unresolved |
| `sync.mentions` | sync | mentions |
| `sync.mirror_delete` | sync | complete_resources, selected_resources, deleted |
| `sync.gc_people` | sync | deleted |
| `sync.index` | sync | entities, indexed_entities, chunks |
| `jira.fetch_project` | sync | project, issues; events `page` (issues so far) |
| `jira.list_projects` / `jira.get_project` / `jira.search_page` | sync, selection | method, status_code, attempts; events `retry` |
| `drive.fetch_resource` | sync | resource_type, records_so_far, complete |
| `drive.get_file` / `drive.list_children` / `drive.export` / `drive.download` | sync, selection | status_code, attempts; events `retry` |
| `sources.set_resources` (root) | selection | source_type, added, removed, rejected |
| `selection.verify_jira` / `selection.verify_drive` | selection | requested, accepted, rejected |
| `index.chunk` | sync | entities, chunks |
| `index.embed` | sync | chunks, model, dim |
| `index.write` | sync | chunks |
| `embedding.request` | sync, search | provider, model, inputs, total_tokens, dim |
| `search.query` (root) | search | query, limit, results |
| `search.keyword` | search, chat | k, candidates, cjk |
| `search.vector` | search, chat | k, model, candidates, best_distance |
| `search.key_lookup` | search, chat | keys |
| `search.fuse` | search, chat | rrf_k, entities, returned, top[{entity_id, score, channels}] |
| `evaluation.retrieval` (root) | evaluation | questions, mean_recall, k, misses |
| `chat.answer` (root) | chat | question, conversation_id, provider, insufficient_evidence, citations |
| `chat.analyze` | chat | key_entities, named_entities, history_turns |
| `chat.retrieve` | chat | k, hits, entities |
| `chat.graph_expand` | chat | added_named, facts, related |
| `chat.assemble` | chat | evidence[{sid, entity_id, channels}], prompt_chars |
| `chat.generate` | chat | provider, model, prompt_tokens, completion_tokens, stop_reason, served_by, truncated, refusal_category |
| `chat.validate_citations` | chat | valid, invalid, insufficient_evidence |

### Retention

Traces older than `TELEMETRY_RETENTION_DAYS` (default 14) are deleted by the worker's
housekeeping loop. Deleting a user deletes their traces (FK cascade).

## 2. Structured logs

- `LOG_FORMAT=text` (default, human-readable) or `json` (for log shippers).
- Every line carries `request_id` and `trace_id`. Span completions are logged as
  `{"type":"span", "name":…, "duration_ms":…, "attributes":…}`; HTTP requests as
  `{"type":"access", "method":…, "route":"/api/entities/{entity_id}", "status":…}`.
- The access log records the **route template**, never the raw URL or query string
  (OAuth callbacks carry `code`/`state` in the query).
- Every message passes the redaction filter (tokens, codes, secrets, bearer headers).

## 3. Metrics

| Metric | Type | Labels |
|--------|------|--------|
| `http_requests_total` | counter | method, route, status |
| `http_request_duration_seconds` | histogram | method, route |
| `span_duration_seconds` | histogram | name, status — **every span feeds this** |
| `oauth_token_refresh_total` | counter | provider, outcome |
| `sync_jobs_total` | counter | source_type, status |
| `sync_items_total` | counter | source_type, outcome |
| `llm_tokens_total` | counter | provider, kind |
| `retrieval_candidates` | histogram | channel |

Labels are low-cardinality by design: no user ids, e-mails, queries or URLs.

Access control: if `METRICS_TOKEN` is set, scrapers must send `Authorization: Bearer <token>`.
In production without a token the endpoint returns 404.

Example PromQL:

```promql
histogram_quantile(0.95, sum by (le, name) (rate(span_duration_seconds_bucket[5m])))
sum by (name) (rate(span_duration_seconds_count{status="error"}[15m]))
```

## 4. Privacy rules for instrumentation

When adding a span:

1. Record **counts, ids, scores, sizes, model names, durations** — not document text,
   e-mails or tokens. Attribute keys containing `token`, `secret`, `password`,
   `authorization`, `cookie`, `api_key` are automatically replaced by `[REDACTED]`
   (allow-listed: `prompt_tokens`, `completion_tokens`, `total_tokens`, `tokens`, `token_version`).
2. Strings are truncated to 500 characters and lists to 50 items automatically.
3. The user's own question may be stored in their own (RLS-protected) trace; it is never
   written to stdout logs.
4. Keep span names static (`retrieval.vector`, not `retrieval.vector.<query>`).
