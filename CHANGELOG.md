# Changelog

All notable changes are documented here. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow SemVer
(`0.x` = pre-release MVP, one minor version per implementation part).

## [0.12.0] — Part 12: Continuous integration (release candidate)
### Added
- GitHub Actions: backend lint + full test suite (conda env, pgvector service, Recall@5 gate),
  frontend type-check/tests/build, Docker image build.
### Status
- Release candidate. `v1.0.0` is tagged after UAT with real Jira Cloud and Google Drive credentials.

## [0.11.0] — Part 11: Deployment, persistence & backups
### Added
- `docker-compose.yml`: db (pgvector, named volume, internal network only), one-shot `migrate`,
  api, worker and web with health checks and `service_healthy` / `service_completed_successfully`
  start ordering; `docker compose up --build` starts everything.
- Backend image built from the conda `environment.yml` (micromamba), frontend Next.js standalone
  image; both non-root.
- `scripts/backup.sh` (optional GPG encryption), `scripts/restore.sh`, `scripts/restore-drill.sh`
  (restores into a new temporary volume and compares row counts).
- `docs/deployment.md` (local hand-over, online-sharing checklist, Caddy example, RPO/RTO),
  rewritten README quick start, demo script, Part 11 UAT.
### Fixed
- Alembic CLI could not import `app` (`prepend_sys_path`).
- Settings validation errors no longer echo input values (secrets) — `hide_input_in_errors`.

## [0.10.0] — Part 10: Web application
### Added
- Next.js 15 + React 19 + TypeScript frontend (`frontend/`): sign-in/up/verify, dashboard,
  sources & connections (OAuth connect/reconnect/disconnect, Jira project picker, Google Picker,
  local import with synthetic flag, live job status), unified search, AI assistant with citation
  chips and cards, React Flow graph explorer, entity detail, telemetry list and waterfall viewer.
- Same-origin `/api` proxy (session cookie stays first-party), CSRF header from `tg_csrf`,
  security headers + CSP, standalone build output.
- Vitest unit tests (API client, formatting, span tree, graph layout, citation rendering).
### Fixed
- Extractive answers no longer attribute graph facts to the last evidence block.

## [0.9.0] — Part 09: AI assistant with cited answers
### Added
- LLM providers: offline `extractive` (default), OpenAI-compatible chat completions, and Claude via
  the official `anthropic` SDK (`claude-opus-5-5`, effort setting, server-side refusal fallback,
  cached system prompt, typed error mapping).
- RAG orchestrator: question analysis, hybrid retrieval, graph expansion, numbered evidence,
  citation validation, insufficient-evidence refusal, conversation history; each step traced.
- `POST /api/chat`, `GET /api/chat/conversations[/{id}]`, per-IP chat rate limit.
- `docs/setup/ai-providers.md`, Part 09 UAT.

## [0.8.0] — Part 08: Indexing, hybrid search & graph
### Added
- Embedding providers: offline deterministic `hash-v1-<dim>` and OpenAI-compatible `/embeddings`.
- Chunker with graph-aware headers and paragraph-aware splitting; indexer re-embeds changed
  entities, their neighbours and anything missing for the active model.
- Hybrid search (full-text, vector, issue-key pinning, RRF), CJK trigram fallback, filters,
  snippets; each channel traced.
- APIs: `GET /api/search`, `/api/graph`, `/api/entities`, `/api/entities/{id}`, `/api/stats/overview`.
- Retrieval evaluation (20 labelled questions, Recall@5 = 0.975) as a CI quality gate and CLI
  (`python -m app.evaluation.run_eval --email …`).
### Changed
- Entity content hash now includes people and links, so edge changes trigger re-indexing.

## [0.7.0] — Part 07: Jira Cloud & Google Drive connectors
### Added
- Jira Cloud connector: project listing, project details, `search/jql` token pagination,
  ADF + comments to text, issue links → BLOCKS/RELATED_TO, parent → BELONGS_TO.
- Google Drive connector: picked files and folders (depth 2), Docs/Slides/Sheets export,
  text/PDF/DOCX extraction, `modifiedTime` change detection, per-item access errors.
- Shared provider HTTP helper with retry/backoff, `Retry-After`, error mapping.
- Resource selection API: `GET /api/sources/{id}/jira/projects`,
  `PUT /api/sources/{id}/resources` with server-side verification, immediate data removal
  on de-select, automatic sync.
- Connector unit tests and end-to-end sync tests with mocked APIs; Part 07 UAT.

## [0.6.0] — Part 06: Ingestion pipeline & local import
### Added
- Source-independent normalized model (`NormalizedRecord`, `PersonRef`, `LinkRef`).
- Local import of JSON / CSV / Markdown (front matter, meetings, `Name <email>` people),
  per-item error collection; `docs/data-formats.md`.
- Persistence pipeline: hash-based idempotent upserts, aliases, person resolution
  (e-mail → account → name), structural relationships, cross-source MENTIONS,
  safe mirror deletes, orphan-person GC — one transaction per sync.
- Sync job runner with per-stage spans, stats, partial-failure reporting; worker process
  (`python -m app.worker`) with SKIP LOCKED claiming, heartbeats, stale-job requeue,
  trace retention pruning.
- Sources/jobs API: list/read/delete sources, trigger sync (idempotent), job status,
  de-select resources, `POST /api/ingestion/import`, delete uploaded files.
- Migration `0003`: `local_files` (RLS), `entities.resource_key`, `prune_expired_traces()`.
- Synthetic Northwind sample dataset (TC-01 shape) and Part 06 UAT.

## [0.5.0] — Part 05: OAuth connections
### Added
- Provider definitions for Atlassian 3LO (read scopes + offline_access) and Google
  (`drive.file`, offline), token exchange/refresh with `invalid_grant` classification.
- Fernet token encryption with key rotation, ciphertext bound to connection + kind;
  development key derivation when `TOKEN_ENCRYPTION_KEY` is empty.
- One-time OAuth `state` bound to user, session and provider (10-minute TTL).
- Callback creates/updates the connection and data sources (one per Jira site, one Drive).
- Concurrency-safe refresh: row lock + `token_version` CAS; rotated refresh tokens
  persisted; `reauth_required` without retry loops.
- `GET /api/integrations`, `POST /{provider}/authorize`, `GET /{provider}/callback`,
  `DELETE /connections/{id}` (revokes at Google, cascades data), `GET /google/picker-config`.
- OAuth spans/metrics; setup guides for Atlassian and Google; Part 05 UAT.

## [0.4.0] — Part 04: Observability & telemetry
### Added
- Tracing layer (`app/telemetry/tracing.py`): OTel-style traces and nested spans with
  timing, status, errors, sanitised attributes and events; pluggable sinks.
- Per-user persisted traces (`traces`, `trace_spans`; migration `0002`, RLS) and review API
  `GET /api/telemetry/traces[/{id}]` returning a waterfall-ready span tree.
- `sync_jobs.trace_id` to link each sync run to its trace.
- Structured logging: `LOG_FORMAT=json`, `request_id`/`trace_id` on every line.
- `RequestContextMiddleware`: `X-Request-ID` propagation, access log by route template
  (no query strings), HTTP metrics.
- Prometheus `/metrics` (token-protected; disabled in production without a token) with HTTP,
  span, OAuth refresh, sync, LLM-token and retrieval metrics.
- `docs/observability.md`, ADR-006, Part 04 UAT.

## [0.3.0] — Part 03: Accounts, sessions & CSRF
### Added
- Register / verify-email / login / logout / me endpoints (`/api/auth/*`).
- argon2id password hashing, timing-equalised login, generic error messages.
- Server-side sessions: random cookie token, SHA-256 stored, rotation on login,
  sliding `last_seen_at`, expiry and revocation.
- Cookies: `tg_session` HttpOnly + SameSite=Lax (+ Secure), `tg_csrf` for the
  synchronizer CSRF token (HMAC of session token); Origin check on unsafe methods.
- Account lockout after 5 failures (15 min) and per-IP rate limits (auth + global API).
- E-mail verification (SMTP, or logged link in development), one-time tokens.
- Security headers middleware, restricted CORS, audit events.
### Fixed
- `configure_logging` no longer removes other root handlers.

## [0.2.0] — Part 02: Database & isolation
### Added
- SQLAlchemy models + hand-written Alembic migration `0001` for auth, integrations,
  graph (entities, aliases, relationships), chunks (pgvector + generated tsvector), jobs, chat.
- Row-Level Security on all 10 user-data tables keyed on `app.current_user_id`;
  `user_session()` re-applies the context on every transaction.
- Composite `(id, user_id)` foreign keys so no edge/chunk/alias can cross users.
- Least-privilege `teamwork_app` role (`db/init/01-app-role.sh`), `SECURITY DEFINER`
  job-claim / stale-requeue functions for the worker.
- `/health/ready` (DB check, no details leaked).
- DB integration test-suite (schema drift, RLS, cross-user FKs, cascades, job claiming).
- `docs/architecture.md`, `docs/decisions.md` (ADR-001…005), Part 02 UAT.

## [0.1.0] — Part 01: Foundation
### Added
- Repository layout, `.gitignore` covering secrets/dumps/logs, documented `.env.example`.
- Conda environment (`backend/environment.yml`) and `Makefile` shortcuts.
- Typed settings with production safety checks (no placeholder secrets, HTTPS, secure cookies).
- Log redaction filter for tokens, auth codes, client secrets, bearer headers.
- `/health/live` probe; API docs hidden in production.
- Git workflow guide and UAT framework with Part 01 checklist.
