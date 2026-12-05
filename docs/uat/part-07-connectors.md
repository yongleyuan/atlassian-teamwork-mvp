# UAT — Part 07: Jira Cloud & Google Drive connectors

**Scope:** choosing Jira projects / Drive files, syncing real data read-only, mapping into the graph,
de-selection, failure handling, cross-source links.
**Spec:** §4.2 (real Jira Cloud + Drive selected files, read-only), §4.4, §5.2, §10.3 (verify resources
belong to the user), §10.8 (Drive strictly limited to Picker selection; no reads after revocation).
**Prerequisites:** Part 05 connections. Real-data runs need the credentials from `docs/setup/`; all
criteria are also covered by automated tests with mocked provider APIs
(`tests/db/test_connectors_sync.py`).

## Criteria

| ID | Priority | Given / When / Then |
|----|----------|---------------------|
| UAT-07-01 | Must | **Given** a connected Jira site, **when** I open its project list, **then** I see exactly the projects my Jira account can browse. |
| UAT-07-02 | Must | **Given** I select projects (including a made-up key), **then** only real, accessible keys are saved; the fake key is listed as rejected; a sync is queued automatically. |
| UAT-07-03 | Must | **Given** the sync finishes, **then** each project becomes a Project, each issue a WorkItem with status/priority/type/labels, the Jira link opens the issue, and assignee/reporter/lead/parent/"blocks"/other links appear as relationships. |
| UAT-07-04 | Must | **Given** a project with more than 100 issues, **then** all issues are imported (pagination) and the trace shows one `page` event per page. |
| UAT-07-05 | Must | **Given** I de-select a project, **then** its data disappears immediately and later syncs make no further requests for it. |
| UAT-07-06 | Must | **Given** I pick files and a folder in the Google Picker, **then** only those ids (and the folder's accessible children) are saved; an id I did not pick is rejected. |
| UAT-07-07 | Must | **Given** a Drive sync, **then** Google Docs/Slides text, Sheets CSV, plain text, PDF and DOCX content become searchable Documents (titles containing "meeting/minutes/…" become Meetings), owned by the file owner. |
| UAT-07-08 | Must | **Given** nothing changed in Drive, **when** I re-sync, **then** no file content is downloaded again (`stats.reused`). |
| UAT-07-09 | Must | **Given** a picked file is deleted or un-shared, **then** the next sync reports it under `item_errors` and keeps the previously imported copy until I de-select it. |
| UAT-07-10 | Must | **Given** the provider revoked my access (`invalid_grant`), **then** the sync fails with "Re-authorisation required" and the connection shows that state. |
| UAT-07-11 | Must | **Given** user B, **then** B cannot list, select or sync resources of A's sources (404). |
| UAT-07-12 | Should | **Given** a Drive document that mentions `APP-101`, **then** after both sources sync it is linked to the Jira issue with `MENTIONS`. |
| UAT-07-13 | Should | **Given** the provider rate-limits (429), **then** the sync waits (honouring `Retry-After`) and continues; retries are visible as `retry` events in the trace. |
