# Teamwork Graph Lite

A lightweight, independent take on the *Rovo + Teamwork Graph* idea described in
[the research & MVP design report](docs/spec/). It connects **Jira Cloud** and **Google Drive**
(only the files you pick) and normalizes everything into one graph of
`Person / Project / WorkItem / Document / Meeting` entities and relationships. On top of that it
offers **graph browsing, hybrid search (full-text + vector), and AI answers that cite their sources**.
Every step is traced, so any sync, search or answer can be reviewed later.

> Independent implementation based on public documentation; not affiliated with Atlassian.
> Read-only by design: it never writes to Jira or Drive. Multi-user: each user's data is private.

## Quick start (Docker, one command)

```bash
cp .env.example .env
# Replace the placeholder secrets in .env:
python3 -c "import secrets;print('SESSION_SECRET='+secrets.token_urlsafe(48))"
python3 -c "import base64,os;print('TOKEN_ENCRYPTION_KEY='+base64.urlsafe_b64encode(os.urandom(32)).decode())"
#   …and set POSTGRES_ADMIN_PASSWORD / POSTGRES_APP_PASSWORD to random values.
docker compose up --build
```

Open **http://localhost:3000**, create an account, then go to **Sources** and either:

- **Import files.** Choose the files in `sample_data/northwind/` and tick *Mark as synthetic*. This
  works offline with no keys.
- **Connect Jira Cloud / Google Drive.** This needs OAuth apps; follow
  [Jira setup](docs/setup/atlassian-oauth.md) and [Google setup](docs/setup/google-oauth.md).

Then try **Search** (`APP-101`, `API integration`), **Assistant**
("What is blocking the payment gateway integration?"), **Graph** and **Telemetry**.

> ⚠️ `docker compose down -v` deletes the database volume, which holds every account, connection and
> synced document. Use `make backup` first. Plain `docker compose down` keeps the data.

AI is optional. By default answers are produced offline (an *extractive* mode that quotes cited
evidence). To use Claude or any OpenAI-compatible model, see [AI providers](docs/setup/ai-providers.md).

## What is inside

| Capability | Where |
|------------|-------|
| Accounts, sessions, CSRF, lockout, e-mail verification | `backend/app/api/auth.py`, `services/auth.py` |
| Per-user isolation: RLS + composite FKs + least-privilege DB role | `alembic/versions/0001_*`, ADR-001 |
| Jira Cloud OAuth 3LO and Google OAuth (`drive.file` + Picker), encrypted tokens, concurrency-safe refresh | `services/oauth.py`, `integrations/providers.py`, `crypto.py` |
| Connectors and local import (JSON/CSV/Markdown) | `connectors/`, `ingest/local_files.py` |
| Normalization, identity resolution, relationships, safe deletes | `ingest/pipeline.py` |
| Background sync worker | `worker/`, `ingest/runner.py` |
| Chunking, embeddings, hybrid search (RRF), graph API | `index/`, `search/`, `api/explore.py` |
| Cited AI answers with refusal on missing evidence | `chat/orchestrator.py`, `ai/` |
| Step-level telemetry (traces, JSON logs, Prometheus) | `telemetry/`, [docs/observability.md](docs/observability.md) |
| Web UI | `frontend/` (Next.js, React Flow) |
| Deployment, backups, restore drill | `docker-compose.yml`, `scripts/`, [docs/deployment.md](docs/deployment.md) |

Quality gates: about 300 backend tests (unit + PostgreSQL integration), frontend unit tests, and a
retrieval evaluation (**Recall@5 = 0.975** on 20 labelled questions; target 0.80).

## Development

```bash
conda env create -f backend/environment.yml     # Python env (conda)
conda activate teamwork-graph
make test-unit                                  # fast backend unit tests
make test-db                                    # throwaway pgvector container + DB/integration tests
make test                                       # everything, with coverage
make eval                                       # retrieval quality report (Recall@5)
make lint
cd frontend && npm install && npm test          # frontend unit tests
```

To run without Docker (three terminals), first run the migrations with `DATABASE_ADMIN_URL` set:
`cd backend && alembic upgrade head`. Then start `uvicorn app.main:app --port 8000`,
`python -m app.worker`, and `cd frontend && npm run dev`.

## Repository layout

```
backend/            FastAPI API + sync worker (Python, conda env `teamwork-graph`)
  app/              application code          alembic/   migrations
  tests/            pytest (unit + tests/db integration)
frontend/           Next.js + React + TypeScript UI (vitest)
db/init/            first-start DB script (least-privilege role)
sample_data/        SYNTHETIC demo dataset (Northwind Labs)
scripts/            backup / restore / restore drill
docs/
  spec/             original design report (requirements source)
  architecture.md   how it is built       decisions.md   ADRs
  observability.md  traces, logs, metrics deployment.md  run, share, back up
  data-formats.md   import formats        setup/         Jira, Google, AI credentials
  uat/              user-acceptance checklists per part; demo-script.md
```

## Documentation

- [Architecture](docs/architecture.md) · [Decision records](docs/decisions.md)
- [Observability & telemetry](docs/observability.md)
- [Deployment & operations](docs/deployment.md)
- [Local import formats](docs/data-formats.md) · [Synthetic sample data](sample_data/README.md)
- Credentials: [Jira Cloud OAuth](docs/setup/atlassian-oauth.md) · [Google OAuth + Picker](docs/setup/google-oauth.md) · [AI providers](docs/setup/ai-providers.md)
- [UAT checklists](docs/uat/README.md) · [Demo script](docs/uat/demo-script.md)
- [Git workflow](docs/git-workflow.md) · [Changelog](CHANGELOG.md)
