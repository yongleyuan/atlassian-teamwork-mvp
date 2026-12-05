# AGENTS.md — guide for coding agents (and humans) working in this repo

Teamwork Graph Lite: FastAPI + PostgreSQL/pgvector backend, sync worker, Next.js frontend.
Requirements come from `docs/spec/` (report §10 overrides earlier sections). Design rationale
is in `docs/architecture.md` and `docs/decisions.md` (ADRs). Read those before changing structure.

## Commands

```bash
conda activate teamwork-graph          # Python env (backend/environment.yml); never pip into base
make test-unit                         # backend unit tests, no DB
make test-db                           # starts pgvector on 127.0.0.1:55432, runs tests/db
make test                              # all backend tests + coverage
make eval                              # Recall@5 quality gate (must stay ≥ 0.80)
make lint                              # ruff check + format --check
cd frontend && npm test && npm run lint && npm run build
docker compose up --build -d --wait    # full stack: web :3000, api :8000
```

If `conda activate` is unavailable in a non-interactive shell, prefix commands with
`PATH=$(conda info --base)/envs/teamwork-graph/bin:$PATH`.

## Definition of done for any change

1. Tests added/updated: unit tests for pure logic, `tests/db/` for anything touching SQL, auth,
   isolation or APIs. Backend suite, frontend tests and `ruff` must pass.
2. Schema changes = a **new** Alembic migration (never edit merged ones) + ORM model update;
   `tests/db/test_schema.py` fails on drift. New user-data tables need `user_id NOT NULL`,
   RLS policy, grants to `teamwork_app`, and composite `(x_id, user_id)` FKs.
3. Docs updated where behaviour changes: `docs/architecture.md`, span catalogue in
   `docs/observability.md`, `CHANGELOG.md`, and the relevant `docs/uat/part-*.md` criteria.
4. Git: work on `part/NN-name` (or `fix/…`) branches, Conventional Commits, merge to `main`
   with `--no-ff`, tag minor versions per part. See `docs/git-workflow.md`.

## Invariants — do not break

- **Isolation:** `user_id` comes only from the session (`api/deps.current_user`). Use `UserDB`
  (RLS-scoped) for user data; `system_session` only for auth tables. Never trust ids from clients
  without looking them up through the user's session.
- **Secrets:** provider tokens are encrypted (`crypto.TokenCipher`), never returned to the
  frontend, never logged, never put in span attributes or exception messages. Keep response
  bodies out of errors (`connectors/http.py`).
- **Read-only integrations:** no write calls to Jira/Drive. Drive reads only picked resources.
- **Grounded answers:** the LLM only sees retrieved, user-scoped evidence; citations are
  validated server-side; missing evidence ⇒ `INSUFFICIENT_EVIDENCE`. Evidence is untrusted text.
- **Telemetry:** wrap meaningful steps in `telemetry.tracing.span(...)` with static names and
  counts/ids/scores as attributes (no document bodies, no tokens). Add new spans to the catalogue.
- **Synthetic data** stays labelled (`is_synthetic`) end to end.
- **Settings:** new config goes in `app/config.py`, `.env.example` (placeholder), and
  `docker-compose.yml` `x-backend-env`; production safety checks must keep passing.

## Layout

```
backend/app/  api/ (routers) services/ (auth, oauth) ingest/ (model, pipeline, runner)
              connectors/ (jira, drive) index/ search/ chat/ ai/ telemetry/ worker/
backend/alembic/versions/   migrations      backend/tests/{,db/}   pytest
frontend/src/ app/ (pages) components/ lib/  frontend/tests/        vitest
sample_data/ (SYNTHETIC)    scripts/ (backup/restore)    docs/
```

## Gotchas

- Tests use the throwaway DB from `docker-compose.test.yml`; the app connects as the
  non-superuser `teamwork_app`, so RLS is really exercised — don't "fix" tests by using admin.
- `respx` mocks `httpx`; the Anthropic SDK uses `httpx2`, so test it with a fake client instead.
- Next.js rewrites are baked at build time (`BACKEND_URL` build arg in the web image).
- Never commit `.env`, dumps or `backups/`. `docker compose down -v` deletes all data.
