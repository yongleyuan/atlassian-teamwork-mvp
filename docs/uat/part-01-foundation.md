# UAT — Part 01: Foundation

**Scope:** repository layout, secrets hygiene, configuration safety, log redaction, liveness probe.
**Spec:** report §10.5 (environment & secrets), §10.7 (hardening), §10.6 (health checks).

## Setup

```bash
conda env create -f backend/environment.yml   # once
conda activate teamwork-graph
cd backend && uvicorn app.main:app --port 8000
```

## Criteria

| ID | Priority | Given / When / Then |
|----|----------|---------------------|
| UAT-01-01 | Must | **Given** a fresh clone, **when** I list tracked files (`git ls-files`), **then** there is a `.env.example` but no `.env`, key, dump, or log file. |
| UAT-01-02 | Must | **Given** `.env.example`, **when** I read it, **then** every secret is an obviously invalid placeholder and each variable is documented. |
| UAT-01-03 | Must | **Given** I create `.env` and run `git status`, **then** `.env` is not shown as untracked (it is ignored). |
| UAT-01-04 | Must | **Given** the backend is running, **when** I open `http://localhost:8000/health/live`, **then** I get `{"status":"ok"}` and nothing else. |
| UAT-01-05 | Must | **Given** `APP_ENV=production` with placeholder `SESSION_SECRET` or `COOKIE_SECURE=false`, **when** I start the backend, **then** it refuses to start and names the offending setting. |
| UAT-01-06 | Must | **Given** `APP_ENV=production`, **when** I open `/docs`, **then** I get 404 (API explorer is hidden). |
| UAT-01-07 | Should | **Given** the backend logs a message containing `access_token`, `code=` or `Bearer …`, **then** the value appears as `[REDACTED]` in the console. (Covered by `tests/test_logging_redaction.py`.) |
| UAT-01-08 | Should | **Given** `conda activate teamwork-graph`, **when** I run `make test-unit`, **then** all tests pass. |
