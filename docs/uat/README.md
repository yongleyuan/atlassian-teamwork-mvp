# User Acceptance Testing (UAT)

Each implementation part ships with a UAT checklist written from the user's point of view.
Unit and integration tests prove the code does what the developer intended; UAT proves the
product does what the **specification** (docs/spec, report §4, §6, §10.8) promised.

| Part | Checklist | Spec sections |
|------|-----------|---------------|
| 01 Foundation | [part-01-foundation.md](part-01-foundation.md) | §10.5, §10.7 |
| 02 Database & isolation | [part-02-database.md](part-02-database.md) | §5.3, §10.3, §10.6 |
| 03 Accounts, sessions & CSRF | [part-03-auth.md](part-03-auth.md) | §10.3, §10.7 |
| 04 Observability & telemetry | [part-04-observability.md](part-04-observability.md) | §10.7 + telemetry requirement |
| 05 OAuth connections | [part-05-oauth.md](part-05-oauth.md) | §10.4, §10.8 |
| 06 Ingestion & local import | [part-06-ingestion.md](part-06-ingestion.md) | §4.2, §5.2–5.3, §6.2–6.3 |
| 07 Jira & Drive connectors | [part-07-connectors.md](part-07-connectors.md) | §4.2, §4.4, §10.3, §10.8 |
| 08 Indexing, search & graph | [part-08-retrieval.md](part-08-retrieval.md) | §5.5, §5.6, §6.2, TC-03/04/06 |
| 09 AI assistant | [part-09-assistant.md](part-09-assistant.md) | §4.2, §5.6, §6.2, TC-05/06/07 |
| 10 Web application | [part-10-frontend.md](part-10-frontend.md) | §5.7, §7, §10.3, §10.8 |
| 11 Deployment & backups | [part-11-deployment.md](part-11-deployment.md) | §5.8, §10.1–10.2, §10.5–10.6, §10.8 |

End-to-end walkthrough for stakeholders: [demo-script.md](demo-script.md).
Demo cases with your own Jira Cloud site and Google Drive, including seed content: [real-data-demo.md](real-data-demo.md).

## How to run a UAT session

1. Start from a clean checkout of the tagged release you are accepting (e.g. `git checkout v0.1.0`).
2. Follow the *Setup* block of the checklist.
3. For every criterion record **Pass / Fail / Blocked**, the tester, date and a note.
   Copy the result table into `docs/uat/results/<date>-<part>.md` (or your tracker).
4. A part is accepted when every **Must** criterion passes. **Should** criteria may be waived
   with a written reason.

## Criterion format

Each criterion uses *Given / When / Then* and has a stable ID (`UAT-<part>-<nn>`) so results
and bug reports can reference it.
