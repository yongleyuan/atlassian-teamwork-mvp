# UAT — Part 11: Deployment, persistence & backups

**Scope:** one-command local start, health checks and start order, persistence across restarts,
backup / restore / restore drill, configuration and secret handling.
**Spec:** §5.8, §10.1, §10.2, §10.5, §10.6, §10.8 bullets 1–2 and 8. **Guide:** [docs/deployment.md](../deployment.md).

## Criteria

| ID | Priority | Given / When / Then |
|----|----------|---------------------|
| UAT-11-01 | Must | **Given** a clean machine with Docker and a fresh clone, **when** I copy `.env.example` to `.env`, set the secrets as the README describes and run `docker compose up --build`, **then** `db`, `api`, `worker` and `web` all report *healthy* in `docker compose ps`, and `migrate` exits 0. |
| UAT-11-02 | Must | **Given** the stack, **then** <http://localhost:3000> shows the sign-in page, `GET localhost:8000/health/ready` returns `{"status":"ok",…}`, and PostgreSQL is **not** reachable from the host. |
| UAT-11-03 | Must | **Given** `.env` with a missing `SESSION_SECRET` or DB password, **then** `docker compose up` stops with a message naming the variable. |
| UAT-11-04 | Must | **Given** I created an account, connected/imported data and asked questions, **when** I run `docker compose restart` (and also `down` + `up`), **then** account, connections, synced data, search index and traces are all still there. |
| UAT-11-05 | Must | **Given** data, **when** I run `make backup`, **then** a non-empty dump appears in `backups/` (mode 600); with `BACKUP_GPG_RECIPIENT` it is encrypted. |
| UAT-11-06 | Must | **Given** a backup, **when** I run `./scripts/restore-drill.sh <dump>`, **then** it restores into a new temporary volume, prints matching row counts and the restore time, and removes the temporary container/volume. |
| UAT-11-07 | Must | **Given** a backup and changed data, **when** I run `make restore FILE=<dump>` and confirm, **then** the data returns to the backup state and the app works afterwards. |
| UAT-11-08 | Must | **Given** `git ls-files`, **then** no `.env`, dump, backup or key file is tracked; `.env.example` has only placeholders. |
| UAT-11-09 | Must | **Given** `APP_ENV=production` with `COOKIE_SECURE=false` or `http://` URLs, **then** the api container exits at start with an explanatory error. |
| UAT-11-10 | Should | **Given** the worker process hangs or dies, **then** its health turns unhealthy within ~2 minutes and Docker restarts it; queued jobs are processed after restart. |
| UAT-11-11 | Should | **Given** `docker compose exec api id` / `exec web id`, **then** neither runs as root. |
| UAT-11-12 | Should | **Given** the README, **then** it warns that `docker compose down -v` deletes all data. |
