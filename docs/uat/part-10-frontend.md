# UAT — Part 10: Web application

**Scope:** the browser UI for every capability: sign-up/in, dashboard, sources & connections, import,
search, assistant, graph explorer, entity detail, telemetry viewer.
**Spec:** §5.7 (pages), §7 (demo script), §10.3 (login, no shared accounts), §10.8 (no tokens in the
browser), plus the telemetry review requirement.

## Setup

```bash
# terminal 1 – API (backend/)      uvicorn app.main:app --port 8000
# terminal 2 – worker (backend/)   python -m app.worker
# terminal 3 – web (frontend/)     npm run dev        → http://localhost:3000
```

(Part 11 replaces this with a single `docker compose up --build`.)

## Criteria

| ID | Priority | Given / When / Then |
|----|----------|---------------------|
| UAT-10-01 | Must | **Given** I am signed out, **when** I open any page, **then** I am sent to the sign-in page, and after signing in I return to the page I asked for. |
| UAT-10-02 | Must | **Given** the register page, **then** I can create an account (password ≥ 10 characters); errors (duplicate e-mail, weak password) are shown in plain language. |
| UAT-10-03 | Must | **Given** Sources, **when** I import the six Northwind files with "Mark as synthetic" ticked, **then** the source shows *Synthetic sample data*, its status changes queued → syncing → ready without reloading, and the job summary shows counts plus a "View trace" link. |
| UAT-10-04 | Must | **Given** the dashboard, **then** it shows counts per entity type (3 projects, 10 work items, 4 documents, 1 meeting, 6 people), sources with status, and recent jobs with trace links. |
| UAT-10-05 | Must | **Given** Search, **when** I search "API integration" or "APP-101", **then** results show type, title, status, source, synthetic label, snippet and how each was matched; "How was this ranked?" opens the search trace. |
| UAT-10-06 | Must | **Given** the Graph page, **when** I click "Project Apollo", **then** its work items, documents and lead appear around it; clicking a node shows details; double-clicking re-centres; 2-hop mode shows more. |
| UAT-10-07 | Must | **Given** the Assistant, **when** I ask the demo question, **then** the answer shows citation chips; clicking a chip highlights its citation card; each card opens the entity and the original source. |
| UAT-10-08 | Must | **Given** an unanswerable question, **then** the assistant shows "Insufficient evidence" with no citation cards. |
| UAT-10-09 | Must | **Given** an entity page, **then** it shows type, status, source link, relationships (with direction) and attributes. |
| UAT-10-10 | Must | **Given** Telemetry, **then** I can filter traces by kind/status and open a trace to see a waterfall of every step with timing, status and attributes. |
| UAT-10-11 | Must | **Given** "Connect Jira Cloud" / "Connect Google Drive", **then** I go to the provider's consent page and come back with a success or a readable error banner; without server credentials the buttons are disabled and explain why. |
| UAT-10-12 | Must | **Given** a Jira source, "Choose projects" lists my projects with checkboxes; saving starts a sync. **Given** a Drive source, "Choose files" opens the Google Picker; picked items appear in the list and can be removed. |
| UAT-10-13 | Must | **Given** browser dev tools → Network/Application, **then** no response or storage contains an OAuth access/refresh token or client secret; the session cookie is HttpOnly. |
| UAT-10-14 | Should | **Given** a connection that needs re-authorisation, **then** it is shown in red with a "Reconnect" button. |
| UAT-10-15 | Should | **Given** two browsers signed in as different users, **then** neither sees the other's sources, results, answers, graph or traces (demo step 7). |
