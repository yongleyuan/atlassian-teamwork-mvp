# UAT — Part 02: Database & data isolation

**Scope:** schema, migrations, Row-Level Security, cross-user integrity, readiness probe.
**Spec:** §5.3 (data model & constraints), §10.3 (user isolation), §10.6 (health checks).

## Setup

```bash
conda activate teamwork-graph
make test-db-up          # PostgreSQL + pgvector on 127.0.0.1:55432
make test-db             # runs tests/db
```

To inspect manually: `docker exec -it atlassian-testdb-1 psql -U postgres -d teamwork_test`.

## Criteria

| ID | Priority | Given / When / Then |
|----|----------|---------------------|
| UAT-02-01 | Must | **Given** an empty database, **when** migrations run, **then** they succeed and create every table in docs/architecture.md, plus the `vector` and `pg_trgm` extensions. |
| UAT-02-02 | Must | **Given** users A and B each own data, **when** a query runs as A *without any WHERE clause*, **then** only A's rows come back. (`test_user_sees_only_own_rows_even_without_filters`) |
| UAT-02-03 | Must | **Given** a DB connection with no user context, **when** user-data tables are queried, **then** zero rows are returned. |
| UAT-02-04 | Must | **Given** user A, **when** A tries to insert, update or delete a row belonging to B, **then** the insert is rejected and the update/delete affects 0 rows. |
| UAT-02-05 | Must | **Given** entities of A and B, **when** anyone (even the admin role) tries to create a relationship or chunk linking them, **then** the database rejects it. |
| UAT-02-06 | Must | **Given** the app role `teamwork_app`, **when** I check `pg_roles`, **then** it is neither superuser nor `BYPASSRLS`. |
| UAT-02-07 | Must | **Given** a data source with entities and chunks, **when** the source is deleted, **then** its entities and chunks are removed too. |
| UAT-02-08 | Must | **Given** the API is running, **when** the database is down, **then** `/health/ready` returns 503 with `{"database": false}` and no connection string or error text. |
| UAT-02-09 | Should | **Given** queued jobs for two users, **when** the worker claims jobs, **then** it gets both, each tagged with its owner, and never the same job twice. |
| UAT-02-10 | Should | **Given** ORM models and migrations, **when** the schema test runs, **then** no drift is reported. |
