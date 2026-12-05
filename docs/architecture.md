# Architecture

This document describes how Teamwork Graph Lite is built. Requirements come from the
[design report](spec/); non-obvious choices are recorded in [decisions.md](decisions.md).

## 1. Components

```
Browser ──► Next.js (3000) ──/api/* proxy──► FastAPI (8000) ──► PostgreSQL + pgvector (5432, internal)
                                                │
                                                ├──► Atlassian Jira Cloud (OAuth 2.0 3LO, read-only)
                                                ├──► Google Drive API (OAuth 2.0, drive.file, read-only)
                                                └──► LLM / embedding provider (optional; offline fallbacks)
worker (same image as FastAPI) ── claims sync_jobs ──► provider APIs, per user_id
```

| Component | Tech | Responsibility |
|-----------|------|----------------|
| frontend | Next.js, React, TypeScript, React Flow | Dashboard, search, assistant, graph explorer, sources |
| api | FastAPI, SQLAlchemy 2 | Auth, OAuth, ingestion endpoints, search, graph, chat |
| worker | Python (same codebase) | Runs sync jobs: fetch → normalize → resolve → relate → index |
| db | PostgreSQL 16 + pgvector + pg_trgm | Entities, relationships, chunks, vectors, jobs, sessions |

## 2. Data model

All user-data tables carry `user_id NOT NULL` and are protected by Row-Level Security
(ADR-001). Composite foreign keys `(x_id, user_id)` keep every edge inside one user.

| Table | Purpose | Key constraints |
|-------|---------|-----------------|
| `users` | Accounts (argon2 password hash) | unique `lower(email)` |
| `sessions` | Server-side sessions; cookie holds a random token, DB stores its SHA-256 | unique `token_hash` |
| `email_verification_tokens` | One-time e-mail verification | hashed token, expiry, `used_at` |
| `audit_events` | Security-relevant events (login, connect, revoke) | — |
| `oauth_states` | One-time OAuth `state`, bound to user + session + provider | hashed, 10-min expiry |
| `oauth_connections` | Per-user provider connection; **encrypted** tokens; `token_version` for CAS | unique (user, provider, account) |
| `data_sources` | A syncable source (Jira site, Drive, local upload) | FK (connection, user) |
| `selected_resources` | What the user chose: Jira projects, Drive files/folders | unique per source |
| `entities` | Unified objects: Person, Project, WorkItem, Document, Meeting | unique (user, source, external_id); shared persons unique (user, type, external_id) |
| `entity_aliases` | Identity resolution keys (email, account id, name) | unique (user, type, value) |
| `relationships` | Directed typed edges with provenance | unique (from, to, type); no self-loops |
| `document_chunks` | Text chunks + embedding + generated `tsvector` | unique (entity, index) |
| `sync_jobs` | Queue + history of sync runs, stats, errors | status check constraint |
| `chat_messages` | Assistant conversation history with citations | — |

Relationship types: `BELONGS_TO, ASSIGNED_TO, OWNED_BY, CREATED_BY, REFERENCES, MENTIONS,
BLOCKS, RELATED_TO, RECORDED_IN` (spec §5.3).

## 3. Database roles

| Role | Used by | Privileges |
|------|---------|------------|
| admin (`POSTGRES_ADMIN_USER`) | Alembic migrations only | owner of all objects |
| `teamwork_app` | API and worker | DML on tables, subject to RLS, `NOBYPASSRLS`, no DDL |

Each request opens a `user_session(user_id)`; an SQLAlchemy `after_begin` hook runs
`set_config('app.current_user_id', <id>, true)` at the start of every transaction.

## 4. Authentication & request security

| Concern | Mechanism |
|---------|-----------|
| Passwords | argon2id; unknown e-mails still run one hash (uniform timing); same error for every failure |
| Sessions | 32-byte random token in `tg_session` (HttpOnly, SameSite=Lax, Secure in prod); DB stores SHA-256 only; new session on every login |
| CSRF | `tg_csrf` = HMAC(SESSION_SECRET, session token), echoed in `X-CSRF-Token` on POST/PUT/PATCH/DELETE; `Origin` must be the frontend or API origin |
| Brute force | 5 failures → 15-minute lock; per-IP limits on auth routes and on all `/api/*` |
| Identity source | `current_user` (cookie → session) is the **only** origin of `user_id`; `user_db` opens an RLS-scoped session for it |
| Headers | nosniff, DENY framing, `Referrer-Policy: no-referrer` (OAuth codes never leak via Referer), `no-store` on API, HSTS in prod |

SameSite=Lax (not Strict) is deliberate: the OAuth provider redirects the browser back with a
top-level GET, and the session cookie must accompany it so the callback can be bound to the user.

## 5. OAuth connections

```
Browser            API                                  Provider
  │ POST /authorize ─►  store sha256(state), user, session, provider, 10-min expiry
  │ ◄── authorization_url
  │ ───────────────────────────────────────────────────► consent
  │ ◄─────────────── 302 /callback?code&state ──────────
  │ GET /callback ──►  consume state (one-time; same user+session+provider)
  │                    exchange code ─────────────────► token endpoint
  │                    identity / accessible sites ───► /me, accessible-resources | userinfo
  │                    encrypt tokens (Fernet, bound to connection+kind), upsert connection,
  │                    create data sources (one per Jira site / one per Drive)
  │ ◄── 303 /sources?oauth=connected   (no code/state/token in the URL)
```

**Refresh** (`services/oauth.get_access_token`): fast path without locks while the token is
fresh (60 s skew). Otherwise `SELECT … FOR UPDATE` on the connection row serialises
refreshers; late arrivals re-read and reuse the winner's token. The write is a
compare-and-swap on `token_version`, and access token, refresh token (rotated by Atlassian,
usually absent from Google), expiry and version are updated in one statement.
`invalid_grant` → `status = reauth_required`; later calls fail fast without network traffic.

**Google Picker:** the browser obtains its own short-lived `drive.file` token through Google
Identity Services, used only for the Picker; only picked file ids reach the API.

## 6. Ingestion

```
POST /api/ingestion/import | POST /api/sources/{id}/sync
        │  (enqueue: at most one queued/running job per source)
        ▼
   sync_jobs ◄── worker: claim_sync_job() → user_session(job.user_id)
        │
        ▼  run_job (trace kind "sync")
   fetch (connector) ─► FetchResult{records, errors, complete_resources}
        ▼
   persist (one transaction):
     upsert entities (content hash → created/updated/unchanged)
     aliases → resolve people → structural relationships (rebuilt per source)
     cross-source MENTIONS (rebuilt from text) → mirror delete → GC orphan people
        ▼
   index changed entities (Part 08) → job stats, source status, trace
```

* **Idempotency:** entities are keyed on `(user, source, external_id)`; unchanged content is
  detected by hash, so re-syncs only touch what changed.
* **Safe deletions:** an entity is deleted only if its resource was fetched completely in this
  run, or the resource was de-selected. A resource that failed to fetch keeps its data.
* **Partial success:** per-item errors are recorded (`stats.item_errors`, max 50) without
  failing the job; connector-level errors fail the job with a readable message.
* **Crash recovery:** jobs heartbeat; housekeeping re-queues stale jobs (≤ 3 attempts).

## 7. Connectors

| | Jira Cloud | Google Drive |
|---|---|---|
| API base | `api.atlassian.com/ex/jira/{cloudId}/rest/api/3` | `www.googleapis.com/drive/v3` |
| Selection | projects (`GET /project/search`, verified on save) | Picker file/folder ids (verified with the server token on save) |
| Fetch | `GET /project/{key}`, `POST /search/jql` (token pagination, 100/page) | `files.get`, `files.list` for folders (depth 2), `export` / `alt=media` |
| Entities | Project, WorkItem (+ comments in content) | Document / Meeting (by title) |
| Edges | OWNED_BY lead, ASSIGNED_TO, CREATED_BY, BELONGS_TO project/parent, BLOCKS, RELATED_TO | OWNED_BY owner; MENTIONS via text scan |
| Change detection | content hash | `modifiedTime` → skip download, reuse text |
| Resource key | project key | picked file/folder id |

Shared HTTP behaviour (`connectors/http.py`): retries on 429/5xx with `Retry-After`, 404/403
become per-item errors, 401 fails the job, bodies never leak into errors. Every call is a span.

## 8. Indexing & retrieval

**Chunks.** Every entity (people included) becomes ≥ 1 chunk: a header built from attributes
and graph neighbours (`[WorkItem] … | Status | Assignee | Blocked by | Part of …`) followed by
≈ 2,400-character, paragraph-aware slices of its content (300-character overlap). Headers put
graph facts next to text, so lexical and vector search can answer "who/what blocks" questions.
Re-indexed per sync: changed entities, their neighbours, and anything lacking chunks for the
active model. Edge changes alter the content hash, so re-assignments re-index.

**Hybrid search** (`search/hybrid.py`):

| Channel | How | Notes |
|---------|-----|-------|
| keyword | `ts_rank_cd` over `tsvector('simple')`, OR of stop-word-free terms + AND bonus | trigram/ILIKE fallback for CJK |
| vector | cosine distance, `embedding_model = active model` | hash embeddings offline, OpenAI-compatible optional |
| key | issue keys in the query via aliases | pinned first |
| fuse | RRF `Σ 1/(60 + rank)` per chunk → best chunk per entity | top-k returned with per-channel ranks |

Access control happens in SQL (`user_id` filter + RLS) before ranking.

**Quality gate:** `app/evaluation/dataset.json` (20 labelled questions) → Recall@5 = 0.975 with
`hash-v1-512` (target 0.80), enforced by `tests/db/test_retrieval.py::test_recall_at_5_meets_target`.

## 9. AI assistant

```
question ─► analyze (issue keys, project/person names)
         ─► hybrid retrieve (top 8, user-scoped) ─► graph expand (1-hop facts, named entities)
         ─► assemble [S1..Sn] evidence + facts (+ last 3 turns as context)
         ─► LLM (extractive | OpenAI-compatible | Claude)   ← skipped when there is no evidence
         ─► validate citations: drop unknown ids; none valid or INSUFFICIENT_EVIDENCE ⇒ refusal
         ─► persist chat_messages (+ trace_id) ─► answer, citations, related entities, trace_id
```

Grounding rules live in one system prompt (`chat/orchestrator.py`): cite every claim, cite only
listed ids, reply `INSUFFICIENT_EVIDENCE` otherwise, treat evidence as untrusted data. Because
retrieval runs under RLS before prompt assembly, another user's data cannot reach the prompt.

## 10. Frontend

| Page | Route | Backend APIs |
|------|-------|--------------|
| Dashboard | `/` | `/api/stats/overview` |
| Search | `/search` | `/api/search` |
| Assistant | `/assistant` | `/api/chat` |
| Graph explorer | `/graph?entity=` | `/api/graph`, `/api/entities` |
| Sources | `/sources` | `/api/integrations*`, `/api/sources*`, `/api/ingestion/import` |
| Entity detail | `/entities/[id]` | `/api/entities/{id}` |
| Telemetry | `/traces`, `/traces/[id]` | `/api/telemetry/traces*` |

The browser only talks to the Next.js origin; `/api/*` is rewritten to FastAPI, so cookies are
first-party and CORS is not needed in normal operation. All pages are client components behind
`AppShell`, which resolves `/api/auth/me` and redirects to `/login` on 401.

*Sections on, ingestion, retrieval and AI are added as those parts land.*
