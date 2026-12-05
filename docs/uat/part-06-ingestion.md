# UAT — Part 06: Ingestion pipeline & local import

**Scope:** upload JSON/CSV/Markdown, sync jobs and the worker, normalisation into the unified model,
identity resolution, relationships, idempotency, deletions, job status/errors, sync traces.
**Spec:** §4.2 (import status, failure records, re-import), §5.2, §5.3, §6.2 (completeness,
idempotency, relationship integrity), §6.3 TC-01, TC-02, TC-08, §7 (synthetic labelling).
**Data:** `sample_data/northwind/` (synthetic). **Formats:** [docs/data-formats.md](../data-formats.md).

## Setup

API + worker against the test DB (UI arrives in Part 10):

```bash
# terminal 1 (backend/)
DATABASE_URL=postgresql+psycopg://teamwork_app:app-test-password@localhost:55432/teamwork_test uvicorn app.main:app --port 8000
# terminal 2 (backend/)
DATABASE_URL=postgresql+psycopg://teamwork_app:app-test-password@localhost:55432/teamwork_test WORKER_HEARTBEAT_FILE=/tmp/tg-worker python -m app.worker
```

## Criteria

| ID | Priority | Given / When / Then |
|----|----------|---------------------|
| UAT-06-01 | Must | **Given** the 6 Northwind files, **when** I import them marked synthetic, **then** the job succeeds and reports exactly 3 Projects, 10 WorkItems, 4 Documents, 1 Meeting (TC-01) and the source shows `is_synthetic: true`. |
| UAT-06-02 | Must | **Given** a completed import, **when** I sync the same source again, **then** `created = 0`, `unchanged = 18` and entity/relationship counts do not change (TC-02). |
| UAT-06-03 | Must | **Given** I change one Markdown file and re-upload it, **then** the job reports `updated = 1` and everything else unchanged. |
| UAT-06-04 | Must | **Given** I delete a file from the source, **then** the next job removes its entities, their chunks and relationships, and people no longer referenced anywhere (TC-08). |
| UAT-06-05 | Must | **Given** the import, **then** `APP-102 BLOCKS APP-101`, `APP-101 ASSIGNED_TO David Kim`, `APP-101 BELONGS_TO Project Apollo`, `Project Apollo OWNED_BY Alice Chen` and `APP-102 RECORDED_IN` the weekly sync exist. |
| UAT-06-06 | Must | **Given** attendees listed only by e-mail, **then** they merge with the named people from the JSON — exactly 6 Person entities exist. |
| UAT-06-07 | Must | **Given** a file with one invalid item and one unparsable file, **then** the job succeeds as *partial*, lists both problems in `item_errors`, and data previously imported from the unparsable file is **kept**. |
| UAT-06-08 | Must | **Given** a job fails (e.g. connector error), **then** the job shows `failed` with a readable error, the source shows `error`, and a later sync can succeed. |
| UAT-06-09 | Must | **Given** user B, **then** B cannot see, sync or upload into user A's source or read A's jobs (404). |
| UAT-06-10 | Must | **Given** any finished job, **then** it exposes a `trace_id`; the trace shows every stage (`sync.fetch` with one `sync.fetch.file` per file, `sync.upsert_entities` with created/updated/unchanged counts, `sync.aliases`, `sync.resolve_people`, `sync.relationships`, `sync.mentions`, `sync.mirror_delete`, `sync.gc_people`, `sync.index`) with durations. |
| UAT-06-11 | Should | **Given** a document in a *different* source mentioning `APP-105` in its text, **then** a `MENTIONS` edge links it to the work item. |
| UAT-06-12 | Should | **Given** I press Sync twice quickly, **then** only one job is queued (the second call returns the existing job). |
| UAT-06-13 | Should | **Given** a worker is killed mid-job, **then** within ~10 minutes housekeeping re-queues the job (max 3 attempts) and another worker completes it. |
| UAT-06-14 | Should | **Given** an `.exe` upload or a file over the size limit, **then** I get 415 / 413 and nothing is stored. |
