# Teamwork Graph Lite

A lightweight, independent take on the *Rovo + Teamwork Graph* idea described in
[the research & MVP design report](docs/spec/): connect **Jira Cloud** and **Google Drive**
(user-picked files only), normalize everything into one graph of
`Person / Project / WorkItem / Document / Meeting` entities and relationships, then offer
**graph browsing, hybrid (full-text + vector) search, and AI answers that cite their sources**.

> Independent implementation based on public documentation. Not affiliated with Atlassian.
> Read-only by design: it never writes back to Jira or Drive.

## Status

Built part by part; see [CHANGELOG.md](CHANGELOG.md) and the UAT checklists in
[docs/uat/](docs/uat/README.md).

## Repository layout

```
backend/            FastAPI API + sync worker (Python, conda env `teamwork-graph`)
  app/              application code
  alembic/          database migrations
  tests/            pytest suite (unit + DB integration)
frontend/           Next.js + React + TypeScript UI
docs/
  spec/             the original design report (source of truth for requirements)
  architecture.md   how the system is built and why
  setup/            step-by-step guides for Jira / Google / AI provider credentials
  uat/              user-acceptance checklists, one per part
scripts/            backup / restore helpers
```

## Quick start (development)

```bash
conda env create -f backend/environment.yml
conda activate teamwork-graph
make test-unit            # fast unit tests, no database required
make test-db              # starts a throwaway pgvector container, runs DB tests
cd frontend && npm install && npm test   # frontend unit tests
```

Further sections (database, full stack, OAuth set-up) are added as the corresponding parts land.

## Documentation

- [Architecture](docs/architecture.md) · [Decision records](docs/decisions.md)
- [Observability & telemetry](docs/observability.md)
- [Local import formats](docs/data-formats.md) · [Synthetic sample data](sample_data/README.md)
- Credentials: [Jira Cloud OAuth](docs/setup/atlassian-oauth.md) · [Google OAuth + Picker](docs/setup/google-oauth.md) · [AI providers](docs/setup/ai-providers.md)
- [Git workflow & versioning](docs/git-workflow.md)
- [UAT](docs/uat/README.md)
