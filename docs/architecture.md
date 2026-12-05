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

*Sections on OAuth, ingestion, retrieval and AI are added as those parts land.*
