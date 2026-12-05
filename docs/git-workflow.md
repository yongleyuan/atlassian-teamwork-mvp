# Git workflow & versioning

## Branching

- `main` is always green: every commit on `main` passes the backend and frontend test suites.
- Each implementation part is developed on a branch `part/NN-short-name` and merged into
  `main` with `git merge --no-ff`, so every part shows up as a single merge in history
  (`git log --first-parent main` reads like a changelog).
- Each merged part is tagged `v0.N.0` (see [CHANGELOG](../CHANGELOG.md)).

## Commit messages — Conventional Commits

```
<type>(<scope>): <summary in imperative mood>

<body: what and why, wrapped at ~72 chars>
```

Types: `feat`, `fix`, `test`, `docs`, `refactor`, `chore`, `build`, `ci`, `perf`, `security`.
Scopes used in this repo: `backend`, `db`, `auth`, `oauth`, `ingest`, `index`, `search`,
`chat`, `worker`, `frontend`, `deploy`, `docs`, `uat`.

## Before pushing to GitHub

```bash
git remote add origin git@github.com:<you>/teamwork-graph-lite.git
git push -u origin main --tags
```

Never commit `.env`, tokens, database dumps or anything under `backups/` — `.gitignore`
already excludes them. If a secret is ever committed, **rotate it first**, then rewrite
history; rotation is the only real fix once something has been pushed.
