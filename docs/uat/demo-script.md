# MVP demo script (report §7, updated for §10)

Two clearly separated paths, as the report requires:

- **Path A: synthetic sample data.** Runs offline, no keys needed. Everything is labelled
  *Synthetic sample data*.
- **Path B: real integration.** Uses an authorised **test** Jira Cloud site and Drive files the
  presenter explicitly picks. Never mix the two in one account.

Duration: about 15 minutes. Prerequisite: `docker compose up --build` is running (README).

## Path A: synthetic data (≈ 10 min)

| # | Action | Expected / talking point |
|---|--------|--------------------------|
| 1 | Register `demo-a@example.com`, then open **Sources → Import files**. Pick the 6 files in `sample_data/northwind/`, tick *Mark as synthetic*, click **Import**. | Status goes queued → syncing → ready. "Synthetic sample data" badge. |
| 2 | Show the job summary: **+18 new**, then **View trace**. | Waterfall: fetch (one step per file) → upsert → aliases → people resolution → relationships → mentions → mirror delete → index. "Every step is reviewable." |
| 3 | **Dashboard**. | 3 projects, 10 work items, 4 documents, 1 meeting, 6 people (attendees merged by e-mail). |
| 4 | **Graph → Project Apollo**, then switch to 2 hops. | Work items, the plan, the weekly sync and Alice Chen (lead) around the project; assignees at 2 hops. Click APP-102 → *Centre graph here*. |
| 5 | **Search** "API integration", then "APP-101". | The plan ranks in the top 3; APP-101 is pinned first. Point to "matched by keyword + vector". Open **How was this ranked?** |
| 6 | **Assistant**: "What is blocking the payment gateway integration?" | The answer cites APP-102 (vendor sandbox credentials, Legal DPA) and the plan. |
| 7 | Click each citation chip, then open the entity and the source. | Every citation resolves to evidence (report §7 step 6). |
| 8 | Ask "What is the recipe for chocolate cake?" | "Insufficient evidence", no citations, no invented answer. |
| 9 | **Show reasoning steps** on the first answer. | chat.analyze → retrieve (keyword/vector/fuse) → graph_expand → assemble (S1…S8) → generate → validate_citations. |
| 10 | In a private browser window, register `demo-b@example.com` and ask the same question; search "PayBridge". | B sees nothing of A's data: independent user isolation (report §7 step 7, §10.3). |

## Path B: real integration (≈ 5 min)

Requires the OAuth apps from `docs/setup/` and a **test** Jira site and Drive account.
For a longer version with seed content and 16 checkable cases, see [real-data-demo.md](real-data-demo.md).

| # | Action | Expected |
|---|--------|----------|
| 1 | In a fresh account, go to **Sources → Connect Jira Cloud** and approve. | Consent screen lists only read scopes; back on Sources with "Jira connected". |
| 2 | **Choose projects**, pick one test project, then **Save & sync**. | Issues appear as WorkItems with real links to Jira. |
| 3 | **Connect Google Drive**, then **Choose files**, pick 1–2 docs that mention a Jira key. | Only the picked files are imported; MENTIONS edges link them to the issues. |
| 4 | Ask a question about the test project. | Citations open the real Jira issue / Google Doc. |
| 5 | Remove a picked file, then **Disconnect** Google. | Its data disappears; the token is revoked at Google. |

## Talking points

- Scope is read-only. No writes to Jira, Drive or Slack (report §4.3).
- Answers come only from retrieved evidence. Citation ids are validated server-side.
- Isolation is enforced by the database itself (RLS), not just the UI.
- Telemetry turns every run into an auditable trace.
