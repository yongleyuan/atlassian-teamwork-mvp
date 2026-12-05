# Architecture Decision Records

Short records of decisions that are not obvious from the code. Newest last.
Status values: *Accepted*, *Superseded by ADR-n*.

---

## ADR-001 — Per-user isolation replaces the `entity_acl` model
**Status:** Accepted · **Spec:** §5.3, §5.4, §6.3 TC-06, §10.3

The report contains two permission models: an `entity_acl` table with
USER/GROUP/ORG principals (§5.3/5.4, written for a shared-data demo), and the
later §10.3 rule that *every* user-data row carries a non-null `user_id` and
each user only sees data they authorised themselves. §10 explicitly supersedes
the earlier text.

**Decision.** Implement §10.3. There is no `entity_acl` and no `org_id`. Each
user connects their own Jira/Google accounts; everything synced is private to
that user. The "low-privilege user" checks in TC-06 / demo step 7 become
"a second, independent user" checks.

**Enforcement, three layers deep:**
1. Application code always filters by the `user_id` taken from the verified session.
2. PostgreSQL Row-Level Security on every user-data table, keyed on the
   transaction-local setting `app.current_user_id`. The app connects as
   `teamwork_app`, which is not the table owner and has `NOBYPASSRLS`.
3. Composite foreign keys `(entity_id, user_id)` make it impossible — even for
   a privileged writer — to create a relationship, chunk or alias that links
   two users' data.

**Consequence.** Team-level sharing (group ACLs mirrored from Jira/Drive) is a
later phase (report §8, stage 3).

---

## ADR-002 — PostgreSQL for everything (relational, graph, full-text, vectors)
**Status:** Accepted · **Spec:** §5.1

Entities/relationships as adjacency tables, `tsvector` + `pg_trgm` for keyword
search, `pgvector` for embeddings. One database to back up, secure (RLS) and
operate. At MVP scale (~1,000s of entities per user) recursive SQL is ample;
a dedicated graph DB would add operations cost without measurable benefit.

---

## ADR-003 — Dimension-less vector column, model recorded per chunk
**Status:** Accepted · **Spec:** §5.4 note, §8 risk "embedding model change"

`document_chunks.embedding` is declared as `vector` (no fixed dimension) and
each row stores `embedding_model`. Every vector query filters on the active
model, so switching models never mixes incompatible vectors; a re-index job
regenerates embeddings. Trade-off: no ANN index (an HNSW index needs a fixed
dimension). Exact scan is fast at MVP scale; adding a typed column + HNSW index
per model is a contained future migration.

---

## ADR-004 — Worker uses two SECURITY DEFINER functions for cross-user operations
**Status:** Accepted · **Spec:** §10.3 "background jobs filtered by user_id"

The worker connects as the same RLS-restricted role as the API. To pick the
next job of *any* user it calls `claim_sync_job(worker)`, and to recover
crashed jobs `requeue_stale_sync_jobs(...)`. Both are owned by the admin role,
return only `(job_id, user_id)` / a count, and are the only cross-user code
paths. After claiming, the worker opens a `user_session(job.user_id)`, so all
sync work runs under that user's RLS context.

---

## ADR-005 — Shared Person entities resolved through an alias table
**Status:** Accepted · **Spec:** §5.2 Entity Resolver

The same human appears as a Jira account (often without e-mail) and a Google
Drive owner (with e-mail). Persons are stored as *user-level shared* entities
(`source_id IS NULL`) and looked up through `entity_aliases`
(`email`, `jira_account`, `google_user`, `name`). Resolution order: e-mail →
provider account id → normalised display name. Name matching can merge two
different people who share a name; the provenance records which rule fired so
it is auditable. Orphaned persons are garbage-collected after each sync.

---

## ADR-006 — Built-in tracing with OTel-compatible shape instead of the OTel SDK
**Status:** Accepted · **Requirement:** step-level telemetry for later review

Reviewers need to open *one specific* past run (an answer, a sync) and see each intermediate
step. That calls for traces stored durably, scoped to the user who owns the underlying data,
and queryable from the app itself — not only in an external APM.

**Decision.** A small in-house tracer (`app/telemetry/tracing.py`) with OpenTelemetry
vocabulary (trace/span ids, parent links, status, attributes, events). Finished traces go to
a `TraceSink`; the default `DatabaseSink` writes them to RLS-protected tables. Every span
also feeds a Prometheus histogram, so aggregate dashboards come for free.

**Why not the OTel SDK now?** It adds a collector to deploy and does not, by itself, give
per-user, in-app trace review with RLS. Because ids and structure match OTel, an
`OtlpSink` can be added later without touching call sites.

**Privacy.** Attribute sanitisation (secret-like keys redacted, size caps) is enforced in the
tracer itself, so a careless call site cannot persist a token.
