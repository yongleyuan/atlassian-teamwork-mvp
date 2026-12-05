# Deployment & operations

Two delivery modes (report §10.1):

| Mode | Who it is for | What you get |
|------|---------------|--------------|
| **Local hand-over** | One tester on their own computer | `docker compose up --build`; data in a local volume; OAuth callbacks on `localhost` |
| **Online sharing** | Several people via one URL | Containers behind HTTPS in a controlled cloud environment, plus DNS, fixed production OAuth callbacks, secret manager, private DB, backups, monitoring, support |

Docker Compose packages the app. It does **not** by itself provide a public service, TLS,
sign-in hardening or operations; those come from the hosting environment described below.

## 1. Local hand-over (one command)

Prerequisites: Docker Desktop (or Docker Engine + Compose v2).

```bash
cp .env.example .env
# generate real secrets:
python3 -c "import secrets;print('SESSION_SECRET='+secrets.token_urlsafe(48))"
python3 -c "import base64,os;print('TOKEN_ENCRYPTION_KEY='+base64.urlsafe_b64encode(os.urandom(32)).decode())"
# also replace POSTGRES_ADMIN_PASSWORD / POSTGRES_APP_PASSWORD, then optionally add OAuth + AI keys
docker compose up --build
```

Open <http://localhost:3000>, create an account, and either connect Jira/Drive (Sources) or
import `sample_data/northwind/` marked *synthetic*.

Startup order is enforced by health checks:

```
db (pg_isready) ─healthy─► migrate (alembic upgrade head, exits 0) ─► api (/health/ready) ─healthy─► web
                                                                   └► worker (heartbeat file)
```

| Service | Port | Health |
|---------|------|--------|
| `web` | 127.0.0.1:3000 | GET `/login` |
| `api` | 127.0.0.1:8000 | GET `/health/ready` (DB reachable); `/health/live` for liveness |
| `worker` | — | `/tmp/worker-alive` touched every loop, unhealthy if > 2 min old |
| `db` | internal network only | `pg_isready` |

`docker compose ps` shows health; `docker compose logs -f api worker` streams JSON logs with
`request_id` / `trace_id`.

**Data persistence.** PostgreSQL lives in the named volume `teamwork-graph-lite_pgdata`.
`docker compose down` / restarts keep it. **`docker compose down -v` deletes the volume and
every account, connection and synced document.** Back up first.

## 2. Backups and restore (report §10.6)

| Task | Command |
|------|---------|
| Backup | `make backup` → `backups/teamwork-<timestamp>.dump` (custom format). Set `BACKUP_GPG_RECIPIENT` to encrypt. |
| Restore (replaces data) | `make restore FILE=backups/<file>.dump` — stops api/worker, `pg_restore --clean`, re-applies migrations/grants, restarts |
| Restore drill | `./scripts/restore-drill.sh backups/<file>.dump` — restores into a **new temporary volume**, compares row counts with the live DB, reports restore time |

Recommended targets for a pilot: **RPO 24 h** (nightly backup via cron/launchd running
`make backup`), **RTO 1 h**. Run the drill monthly and after schema changes.
Dumps contain encrypted provider tokens: keep backups encrypted and **separate from
`TOKEN_ENCRYPTION_KEY`** (a stolen dump without the key reveals no tokens).

## 3. Online sharing (production checklist)

Required before inviting other people (report §10.1, §10.7):

- [ ] **HTTPS** termination at a reverse proxy / managed ingress; HSTS (the API adds it when `APP_ENV=production`).
- [ ] `APP_ENV=production`, `COOKIE_SECURE=true`, `APP_BASE_URL=https://…`, `FRONTEND_ORIGIN=https://…`
      — the API refuses to start with placeholder secrets or non-HTTPS URLs.
- [ ] **Separate OAuth apps** for production with fixed HTTPS callbacks:
      `https://<domain>/api/integrations/jira/callback`, `…/google/callback`.
- [ ] Secrets from a **secret manager / KMS** (not a `.env` on disk); rotate `TOKEN_ENCRYPTION_KEY` by
      prepending a new key (`TOKEN_ENCRYPTION_KEY=new,old`).
- [ ] **Managed PostgreSQL** with pgvector, private network only, TLS, automated backups + point-in-time recovery.
- [ ] `EMAIL_VERIFICATION_REQUIRED=true` with SMTP configured; no shared demo accounts.
- [ ] `METRICS_TOKEN` set and Prometheus scraping `/metrics`; alerts on `span_duration_seconds{status="error"}`,
      `sync_jobs_total{status="failed"}`, API 5xx rate, worker health, DB storage, backup age.
- [ ] Rate limits: the in-process limiter is per API instance — with several replicas add limits at the proxy.
- [ ] Container images pinned and scanned (e.g. `docker scout cves`, Trivy); dependency updates (Dependabot).
- [ ] Data retention: `TELEMETRY_RETENTION_DAYS`, account deletion procedure, OAuth revocation, incident runbook
      for leaked secrets (rotate → revoke sessions → re-encrypt).

### Example: Caddy in front of the stack (single VM pilot)

```caddyfile
app.example.com {
  encode gzip
  reverse_proxy /api/integrations/*/callback api:8000   # OAuth callbacks straight to the API
  reverse_proxy web:3000                                  # everything else via Next.js (which proxies /api)
}
```

With a proxy in front, change the compose port bindings to the internal network only, set
`ATLASSIAN_REDIRECT_URI` / `GOOGLE_REDIRECT_URI` to the `https://app.example.com/...` URLs, and run
uvicorn's `--forwarded-allow-ips` with the proxy's address instead of `*`.

## 4. Hardening already built in

| Area | Measure |
|------|---------|
| Containers | non-root users (`mambauser`, `node`), no DB port published, `restart: unless-stopped` |
| Database | least-privilege `teamwork_app` role, Row-Level Security, composite FKs (ADR-001) |
| HTTP | security headers + CSP, `no-store` on API, restricted CORS, Origin + CSRF checks, rate limits |
| Auth | argon2id, lockout, server-side sessions, HttpOnly/SameSite/Secure cookies |
| Secrets | Fernet-encrypted tokens bound to their connection; redaction filter on all logs; tokens never sent to the browser |
| Observability | JSON logs, request ids, per-user traces, Prometheus metrics, audit events |
