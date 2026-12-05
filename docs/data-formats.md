# Local import formats (JSON, CSV, Markdown)

Local import is the offline development/demo channel (report §4.2, §4.4). Real data comes
from the Jira and Google Drive connectors. Mark demo uploads as **synthetic** so the UI
labels them.

Limits: up to 20 files per upload, `MAX_UPLOAD_BYTES` (10 MB default) each. Re-uploading a
file with the same name replaces it; deleting a file removes everything it produced on the
next sync.

## People

Anywhere a person is expected you may write:

| Form | Example |
|------|---------|
| e-mail | `"alice@northwind.example"` |
| name | `"Alice Chen"` |
| name + e-mail | `"Alice Chen <alice@northwind.example>"` |
| object | `{"name": "Alice Chen", "email": "alice@northwind.example"}` |

People are merged across files and sources by e-mail, then provider account id, then
normalised name (see ADR-005).

## JSON (`.json`)

```json
{
  "people":     [{"name": "Alice Chen", "email": "alice@x.example"}],
  "projects":   [{"key": "APP", "name": "Project Apollo", "description": "...", "lead": "Alice Chen", "status": "Active", "url": ""}],
  "work_items": [{
      "key": "APP-101", "title": "Integrate payment gateway API", "description": "...",
      "status": "In Progress", "priority": "High", "type": "Story", "project": "APP",
      "assignee": "david@x.example", "reporter": "Alice Chen",
      "blocks": ["APP-104"], "blocked_by": ["APP-102"], "related": ["APP-103"], "parent": "APP-100",
      "labels": ["payments"], "due_date": "2026-12-19", "url": ""
  }],
  "documents":  [{"id": "api-plan", "title": "API Integration Plan", "content": "...", "project": "APP",
                  "author": "Alice Chen", "related": ["APP-101"], "url": ""}],
  "meetings":   [{"id": "sync-11-20", "title": "Apollo Weekly Sync", "date": "2026-11-20", "notes": "...",
                  "project": "APP", "attendees": ["alice@x.example"], "related": ["APP-102"]}]
}
```

Required: `key` for projects and work items; `id` or `title` for documents and meetings.
Invalid items are reported in the job's `item_errors` and skipped; the rest of the file imports.

## CSV (`.csv`) — work items

Header row required; at least `key` and `title` (or `summary`). Optional columns:
`status, priority, type, project, description, assignee, assignee_name, assignee_email,
reporter, reporter_name, reporter_email, blocks, blocked_by, related, parent, labels, due_date, url`.
List columns use `;` or `,` separators. UTF-8 only.

## Markdown (`.md`, `.markdown`, `.txt`) — documents and meetings

Optional front matter:

```markdown
---
title: Apollo Weekly Sync — 2026-11-20
type: meeting            # or "document" (default). Titles containing meeting/minutes/retro/会议 imply meeting.
id: apollo-sync-1120     # default: file name without extension
project: APP
author: Alice Chen <alice@x.example>
date: 2026-11-20
related: [APP-101, APP-102]
attendees:
  - alice@x.example
  - david@x.example
---
Body text. Issue keys such as APP-104 in the body are linked automatically.
```

## What becomes what

| Input | Entity | Relationships |
|-------|--------|---------------|
| project | `Project` | `OWNED_BY` lead |
| work item | `WorkItem` | `BELONGS_TO` project / parent, `ASSIGNED_TO`, `CREATED_BY`, `BLOCKS`, `RELATED_TO` |
| document | `Document` | `BELONGS_TO` project, `CREATED_BY` author, `REFERENCES` related/mentioned keys |
| meeting | `Meeting` | `BELONGS_TO` project, `RELATED_TO` attendees, work item `RECORDED_IN` meeting |
| any text mentioning a key / Drive URL | — | `MENTIONS` (cross-source, if no explicit edge exists) |
