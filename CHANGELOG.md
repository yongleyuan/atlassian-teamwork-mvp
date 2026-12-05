# Changelog

All notable changes are documented here. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow SemVer
(`0.x` = pre-release MVP, one minor version per implementation part).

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
