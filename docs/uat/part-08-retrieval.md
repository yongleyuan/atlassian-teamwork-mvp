# UAT — Part 08: Indexing, hybrid search & graph

**Scope:** chunking/embedding of every entity, hybrid search (full-text + vector + key lookup, RRF),
search filters, graph neighbourhoods, entity detail, dashboard stats, the Recall@5 quality gate.
**Spec:** §5.5 (search/graph/entity APIs), §5.6 (hybrid RAG offline/online steps 1–5),
§6.2 (Recall@5 ≥ 0.80, search P95 < 2 s, zero leakage), §6.3 TC-03, TC-04, TC-06.

## Setup

Import `sample_data/northwind` (synthetic) as in Part 06 and let the worker finish.

## Criteria

| ID | Priority | Given / When / Then |
|----|----------|---------------------|
| UAT-08-01 | Must | **Given** an import, **then** every entity (incl. people) has chunks for the active embedding model, and a work item's chunk begins with a header such as `[WorkItem] … | Status: … | Assignee: … | Blocked by: …`. |
| UAT-08-02 | Must | **Given** I search `APP-101`, **then** that work item is the first result (TC-04). |
| UAT-08-03 | Must | **Given** I search `API integration`, **then** "API Integration Plan" is in the top 3 with a snippet around the matching text. |
| UAT-08-04 | Must | **Given** filters (type = Document, project = ORI), **then** results respect them; an unknown type returns 422. |
| UAT-08-05 | Must | **Given** Project Apollo, **when** I open its graph at depth 1, **then** I see its work items, documents and lead (Alice Chen); depth 2 also reaches assignees of those items (TC-03). |
| UAT-08-06 | Must | **Given** an entity, **when** I open its detail, **then** I see attributes, source link, and incoming/outgoing relationships with titles. |
| UAT-08-07 | Must | **Given** user B, **then** B's searches for `PayBridge` / `APP-101` return nothing from A, and A's entity/graph URLs return 404 for B (TC-06). |
| UAT-08-08 | Must | **Given** the labelled set (`backend/app/evaluation/dataset.json`, 20 questions), **when** I run `make eval`, **then** Recall@5 ≥ 0.80 (current: 0.975 with offline hash embeddings). |
| UAT-08-09 | Must | **Given** any search, **then** its `trace_id` opens a trace with `search.keyword`, `search.vector`, `search.key_lookup`, `search.fuse` (candidate counts, top entities with scores and the channels that found them). |
| UAT-08-10 | Should | **Given** ≈1,000 entities, **then** non-LLM search P95 < 2 s (watch `span_duration_seconds{name="search.query"}` on `/metrics`). |
| UAT-08-11 | Should | **Given** a Chinese query such as `保留`, **then** matching Chinese documents are found (trigram fallback). |
| UAT-08-12 | Should | **Given** I re-assign a work item and re-sync, **then** both the item and the old/new assignees are re-indexed (their headers update); unchanged entities are not re-embedded. |
