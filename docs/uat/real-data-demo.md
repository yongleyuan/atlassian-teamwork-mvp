# Real-data demo cases (Jira Cloud + Google Drive)

This guide shows what the app can do using **your own** Jira Cloud site and Google Drive. It extends
Path B of the [demo script](demo-script.md). It has two parts:

1. **Seed content.** About 20 minutes, done once. You create a small, realistic project in Jira and
   a few Google Docs. Because you know exactly what is in them, every expected result below can be
   checked.
2. **Demo cases.** 16 cases, each with steps, the expected result and the talking point. Run them
   in order. Later cases build on earlier ones.

Prerequisites:
- The credentials from the README checklist are in `.env`.
- `docker compose up -d --wait` is running.
- You have created a fresh app account (for example `demo-real@example.com`) at http://localhost:3000.
  Don't use the account that holds the synthetic Northwind data.

> Use a **test** Jira site and test Drive files. Don't use real customer data.

---

## Part 1: seed content

### 1.1 Jira: project "Orion Mobile App" (key `ORN`)

In your Jira Cloud site, go to **Projects → Create project → Scrum → Team-managed**. Name it
`Orion Mobile App` and set the key to **`ORN`**. Create the issues **in this order** so the keys
match the ones used below.

> New to Jira? [Appendix A](#appendix-a-jira-step-by-step) walks through every click, from creating
> a free site to linking issues. It also has a CSV shortcut. Newer Jira versions call issues
> **work items**; the two terms mean the same thing.

| Key | Type | Summary | Details to fill in |
|-----|------|---------|--------------------|
| ORN-1 | Epic | Offline mode | Description: *Let users keep working without a network connection.* |
| ORN-2 | Task | Design local sync database schema | Parent: ORN-1. Status: **Done**. Description: *Schema for the local SQLite cache: one table per entity plus a change log.* |
| ORN-3 | Task | Implement background sync service | Parent: ORN-1. Status: **In Progress**. Assignee: you. Description: *Sync changes from the local SQLite cache to the server every 15 minutes. Conflict resolution follows the Orion Offline Mode Design document.* |
| ORN-4 | Task | Obtain push notification certificate from Apple | Priority: **High**. Status: To Do. Description: *Waiting on the security team to approve the new Apple developer account. Without the certificate the sync service cannot wake the app in the background.* Comment: *Security review is scheduled for Friday.* |
| ORN-5 | Bug | App crashes when switching to airplane mode | Priority: **Highest**. Description: *The app crashes when the network drops during a sync. Reproducible on iOS 18.* |
| ORN-6 | Task | Write release notes for version 2.0 | Due date: any date next week. Description: *Summarise offline mode and the crash fixes for the 2.0 release.* |

Then add the **issue links**. Open the issue and choose **Link issue**:
- ORN-4 **blocks** ORN-3
- ORN-5 **relates to** ORN-3

Optional: invite a second user to the site (the free plan allows 10) and assign ORN-4 or ORN-5 to
them. The graph then has more than one person.

### 1.2 Google Drive: four Google Docs

Create these in **My Drive**. Put the first three in a folder named `Orion demo`. Leave the fourth
**outside** the folder: it is the control file and you will **not** pick it.

Step-by-step instructions are in [Appendix B](#appendix-b-google-drive-step-by-step).

**Doc A, `Orion Offline Mode Design`**
```
Orion Offline Mode Design

Goal: users can create and edit tasks without a network connection. Tracked in ORN-1.

Sync: the background sync service (ORN-3) uploads the local change log every 15 minutes.

Conflict resolution: last writer wins, except for payment records, which always keep the
server copy.

Known risk: the crash when switching to airplane mode (ORN-5) must be fixed before 2.0.
```

**Doc B, `Orion weekly sync 2026-12-04`.** The word "sync" in the title makes it a *Meeting*.
```
Orion weekly sync, 4 December 2026
Attendees: Product, Mobile team, Security

Decision: the 2.0 release is delayed by one week until ORN-4 is resolved.
Decision: payment records always keep the server copy during conflicts.

Action items:
- Security team to finish the Apple developer account review by Friday (ORN-4).
- Mobile team to add a crash test for airplane mode (ORN-5).
```

**Doc C, `Orion 2.0 release checklist`**
```
Orion 2.0 release checklist
1. Offline mode complete (ORN-1)
2. Airplane mode crash fixed (ORN-5)
3. Release notes written (ORN-6)
4. App Store screenshots updated
```

**Doc D, `Orion budget (private)`.** Keep it **outside** the folder and **never pick it**.
```
The Orion marketing budget for next year is 42,000 dollars.
```

Finally, cross-link the two sources: copy Doc A's URL (**Share → Copy link**) and add it as a
**comment on ORN-5** in Jira, for example *"See design: <link>"*.

---

## Part 2: demo cases

UI paths refer to the left navigation of the app. Every sync, search and answer creates a
**trace**. Open it with **View trace** or from **Telemetry**.

### Connect and import

**Case 1: Connect Jira (read-only consent)**
- **Steps:** Go to **Sources → Connect Jira Cloud** and approve.
- **Expected:**
  - Atlassian's consent screen lists only read access (`read:jira-work`, `read:jira-user`, your profile).
  - You come back to Sources with the Jira connection *active* and one source per Jira site.
- **Talking point:** read-only by design. Tokens are stored encrypted on the server and never reach
  the browser.

**Case 2: Choose a project and sync**
- **Steps:**
  1. On the Jira source, click **Choose projects** and tick **ORN** only.
  2. Click **Save & sync**.
  3. When it finishes, click **View trace**.
- **Expected:**
  - The job ends *ready* with about **7 new** entities: 1 project and 6 work items. People (you and
    any invited user) are counted separately.
  - The trace waterfall shows these steps in order: `fetch`, `upsert`, `aliases`, people resolution,
    `relationships`, `mentions`, `mirror delete`, `index`.
- **Talking point:** every sync is auditable step by step, including timings and counts.

**Case 3: Connect Google Drive and pick only some files**
- **Steps:**
  1. Go to **Connect Google Drive** and approve.
  2. On the Drive source, click **Choose files**.
  3. In the Google Picker, select **Doc A, Doc B and Doc C** but **not** Doc D, then confirm.
     The selection is saved and a sync starts automatically.
- **Expected:**
  - Google's consent screen asks only for *"see, edit, create and delete only the specific Google
    Drive files you use with this app"* (`drive.file`).
  - The sync ends with **3 new** entities: 2 Documents and 1 **Meeting** (Doc B).
- **Talking point:** the app can only ever read files you explicitly picked.

### Search

**Case 4: Issue-key lookup**
- **Steps:** Go to **Search** and search for `ORN-4`.
- **Expected:** "Obtain push notification certificate from Apple" is **pinned first**. The documents
  that mention ORN-4 (Doc B) follow.

**Case 5: Search by meaning, across sources**
- **Steps:** Search for `conflict resolution payment records`. Then open **How was this ranked?**
- **Expected:**
  - Doc A and Doc B rank at the top, ORN-3 near them.
  - The explanation shows which channels matched each result (keyword, vector) and the fused rank.
- **Talking point:** hybrid search combines full-text and vector similarity, then fuses the
  rankings (RRF).

**Case 6: Unpicked files are invisible (privacy check)**
- **Steps:** Search for `marketing budget 42,000`.
- **Expected:** **No results.** Doc D exists in your Drive, but the app never read it.

### Knowledge graph

**Case 7: Project neighbourhood**
- **Steps:** Go to **Graph**, select **Orion Mobile App**, then switch to **2 hops**.
- **Expected:**
  - The project is connected to ORN-1…ORN-6 (`BELONGS_TO`), and ORN-2 and ORN-3 to the epic ORN-1.
  - **ORN-4 → ORN-3** is labelled `BLOCKS`, and ORN-5 is `RELATED_TO` ORN-3.
  - You are connected as assignee/reporter.
  - At 2 hops, Docs A–C appear through `MENTIONS` edges.

**Case 8: Cross-source edges**
- **Steps:** Click **ORN-5**, then **Centre graph here**.
- **Expected:**
  - Doc A, Doc B and Doc C all link to ORN-5 because their text mentions it.
  - ORN-5 also links **to** Doc A because its comment contains Doc A's URL.
- **Talking point:** Jira and Drive content is joined in one graph by issue keys and links, with
  no manual tagging.

**Case 9: Entity detail and source link**
- **Steps:** Open **ORN-4** (entity detail), then click **Open in source**.
- **Expected:**
  - The detail page shows status, priority *High*, the comment, and the relationships (blocks ORN-3,
    mentioned by Doc B).
  - The link opens the real issue in Jira.

### AI assistant (cited answers)

Without an AI key the answers are *extractive*: they quote cited evidence. With `LLM_PROVIDER=anthropic`
they are written answers. Both are always cited.

**Case 10: Blocker question**
- **Steps:** Go to **Assistant** and ask: *"What is blocking the background sync service?"*
- **Expected:**
  - The answer names **ORN-4** (Apple push notification certificate, waiting on the security
    team's approval).
  - It cites `[S#]` chips for ORN-4 and ORN-3, and usually the meeting notes.
- **Then:** click each chip. Every chip opens the cited evidence, which links back to Jira or Drive.

**Case 11: Question that needs both sources**
- **Steps:** Ask: *"Why was the 2.0 release delayed and what is still open?"*
- **Expected:**
  - The answer cites **Doc B** (delay decision, waiting for ORN-4) together with the **Jira** issues
    ORN-4 and ORN-5 (and possibly Doc C).
  - **Show reasoning steps** lists `analyze → retrieve → graph_expand → assemble → generate →
    validate_citations`.

**Case 12: Refusal when evidence is missing**
- **Steps:** Ask: *"What is the Orion marketing budget?"*
- **Expected:**
  - "Insufficient evidence", with no citations and no invented number.
  - The real answer exists only in Doc D, which you didn't pick.
- **Talking point:** the app answers only from your synced, permitted data.

### Keeping in sync

**Case 13: Incremental update**
- **Steps:**
  1. In Jira, move **ORN-4** to *Done* and add a comment: *"Certificate received."*
  2. In Doc A, add a line: *"Conflicts are logged for support review."*
  3. Back in the app, click **Sync now** on both sources. Then ask again: *"What is blocking the
     background sync service?"*
- **Expected:**
  - The Jira job reports **1 updated** and the rest *unchanged*. The Drive job reports **1 updated**
    (Doc A) and skips the unchanged files based on `modifiedTime`.
  - The new answer reflects that ORN-4 is done and the certificate was received.
- **Talking point:** only changed items are re-processed and re-indexed (content hashes).

**Case 14: De-select removes data immediately**
- **Steps:**
  1. On the Drive source, in the list of selected files, click **Remove** next to **Doc C**.
  2. Search for `App Store screenshots`.
- **Expected:**
  - Doc C and its edges disappear from search and the graph right away.
  - The file in Google Drive is untouched (the app is read-only).

### Security and accounts

**Case 15: User isolation**
- **Steps:**
  1. Open a private browser window and register a second account.
  2. Search for `ORN-4` and ask *"What is blocking the background sync service?"*
- **Expected:** No results and "Insufficient evidence". The second account sees none of the first
  account's data until it connects its own sources.
- **Talking point:** the database enforces isolation itself (row-level security), not just the UI.

**Case 16: Disconnect and revoke**
- **Steps:**
  1. Back in the first account, click **Sources → Disconnect** on Google Drive and confirm.
  2. Open https://myaccount.google.com/permissions.
- **Expected:**
  - All Drive-derived entities (Docs A and B) disappear. Jira data stays.
  - At Google, the app no longer has access because the token was revoked.
  - **Telemetry** still shows every earlier sync, search and answer for review.

### Optional: re-authorisation

Revoke the app at https://myaccount.google.com/permissions *without* disconnecting in the app, then
click **Sync now**. The connection switches to *reauth required* and shows a **Reconnect** button.
It does not loop on retries. The same happens on its own after 7 days while the Google app is in
*Testing* mode.

---

## Recording results

To use these cases as formal UAT evidence, record Pass / Fail / note for each case in
`docs/uat/results/<date>-real-data.md`. The criteria they cover are in
[part-05](part-05-oauth.md), [part-07](part-07-connectors.md), [part-08](part-08-retrieval.md),
[part-09](part-09-assistant.md) and [part-10](part-10-frontend.md).

Notes on variation with real data:
- Jira Cloud often hides e-mail addresses. A Jira person and a Google person are then merged by
  display name, but only if the two names match exactly.
- The exact `[S#]` numbering and ranking positions can shift slightly. What matters is that the
  expected items appear and every citation resolves.

---

## Appendix A: Jira step by step

Allow about 15 minutes. Jira's UI changes from time to time. If a label below differs slightly,
look for the closest match.

### A.1 Get a free Jira Cloud site (skip if you have one)

1. Open https://www.atlassian.com/software/jira/free and click **Get it free**.
2. Sign up with an e-mail address (a test address is fine) and verify it.
3. When asked for a **site name**, choose something like `orion-demo`. Your site becomes
   `https://orion-demo.atlassian.net`.
4. Skip the "invite teammates" and template questions, or pick anything. You create the real
   project in the next step.

You are the **site admin**. That matters for the CSV import (A.3) and for approving the app's
OAuth consent.

### A.2 Create the project

1. In the top bar, go to **Projects → Create project**.
2. Choose **Software development → Scrum → Use template**.
3. Choose **Team-managed**.
4. Set the name to `Orion Mobile App`. Click the **Key** field and change it to `ORN`.
5. Click **Create project**. You land on the project's board.

If Jira added sample work items to the project, delete them, or use a fresh project. Otherwise the
numbering will not start at ORN-1. If your keys still end up different, that's fine: substitute
your actual keys wherever ORN-n appears in the Google Docs text.

### A.3 Create the six issues

**Option 1: by hand (recommended, about 8 minutes)**

For each row of the table in [1.1](#11-jira-project-orion-mobile-app-key-orn), **in order**:

1. Click **+ Create** in the top bar. Check that **Project** shows *Orion Mobile App*.
2. Set the **Work type** (Issue type) to *Epic*, *Task* or *Bug*.
3. Paste the **Summary** and the **Description** text from the table.
4. Click **Create**.

You set the remaining fields in A.4 once all six exist.

**Option 2: CSV import (shortcut)**

[`seed/orion-jira-import.csv`](seed/orion-jira-import.csv) contains the six rows: summary, type,
priority and description.

1. Click the gear icon **⚙ → System**. In the sidebar, under *Import and export*, choose
   **External system import → CSV**.
2. Upload `orion-jira-import.csv` and click **Next**.
3. Choose **Orion Mobile App** as the project. Keep the default delimiter (comma) and click **Next**.
4. Map the columns: *Summary → Summary*, *Issue Type → Issue Type* (or *Work type*),
   *Priority → Priority*, *Description → Description*. Click **Next**, then **Begin import**.
5. Open the project and check that ORN-1 is the epic. Rows are imported top to bottom.

Jira's CSV import **cannot set epic parents in team-managed projects**, and links and comments
need extra columns. Set those by hand in A.4. It only takes a few minutes. If the importer
refuses the team-managed project, use Option 1.

### A.4 Set parents, status, assignee, priority, due date, comments and links

Open each issue by clicking its key (for example **ORN-2**) on the board or in the backlog. The
issue view has the description and activity on the left and a **Details** panel on the right.

| Field | Where to set it |
|-------|-----------------|
| **Parent** (ORN-2 and ORN-3 → ORN-1) | At the top of the issue (breadcrumb area), click **Add parent** and choose *ORN-1 Offline mode*. Some layouts show a **Parent** field in Details instead. |
| **Status** (ORN-2 *Done*, ORN-3 *In Progress*) | Click the status button next to the title area (it shows *To Do ▾*) and choose the new status. Dragging the card across board columns also works. |
| **Assignee** (ORN-3 → you) | Details → **Assignee** → *Assign to me*. |
| **Priority** (ORN-4 *High*, ORN-5 *Highest*) | Details → **Priority**. |
| **Due date** (ORN-6) | Details → **Due date**. |
| **Comment** (ORN-4) | Scroll to **Activity** at the bottom, click *Add a comment…*, paste *Security review is scheduled for Friday.* and click **Save**. |

If **Priority** or **Due date** is not in the Details panel, the project's work type does not show
it yet:
1. Go to **Project settings → Work types** (or *Issue types*) and select *Task* (or *Bug*).
2. Drag **Priority** or **Due date** from the field list on the right into the layout.
3. Click **Save changes** and repeat for the other type if needed.

**Links:**
1. Open **ORN-4**. Under the title, click the **🔗 Link** button (or **••• → Link work item**).
2. Choose **blocks**, type `ORN-3`, select it and click **Link**.
3. Open **ORN-5** and repeat with **relates to** and `ORN-3`.
4. Check: ORN-3 now lists *is blocked by ORN-4* and *relates to ORN-5* under **Linked work items**.

**After Appendix B,** come back to **ORN-5** and add a comment: *See design:* followed by the Doc A
link.

### A.5 Quick check

Open the **Backlog** (or **List**). You should see ORN-1 to ORN-6 with the right types. ORN-2 and
ORN-3 show *Offline mode* as their epic, ORN-2 is Done and ORN-3 is In Progress.

## Appendix B: Google Drive step by step

Allow about 5 minutes. Use the Google account you added as a **test user** on the OAuth consent
screen; only that account can connect.

### B.1 Create the folder

1. Open https://drive.google.com and make sure you are in **My Drive**.
2. Click **+ New → New folder**, type `Orion demo` and click **Create**.

### B.2 Create Docs A–C inside the folder

Double-click **Orion demo** to open it, then for each of Doc A, Doc B and Doc C:

1. Click **+ New → Google Docs → Blank document**. The new doc opens in a tab and is saved in the
   folder you are in.
2. Click the title **Untitled document** at the top left and type the exact title, for example
   `Orion Offline Mode Design`. Press Enter.
3. Copy the text from the matching block in [1.2](#12-google-drive-four-google-docs) and paste
   it into the body. Edit → *Paste without formatting* (⌘⇧V / Ctrl+Shift+V) keeps it clean.
4. Close the tab. Docs save automatically.

The exact titles matter:
- Doc B's title contains **sync**, so the app files it as a *Meeting*.
- The case expectations refer to the docs by title.

### B.3 Create Doc D outside the folder

1. Go back to **My Drive** (left sidebar).
2. Create **+ New → Google Docs → Blank document** here, **not** inside *Orion demo*.
3. Title it `Orion budget (private)` and paste its one line.

### B.4 Copy Doc A's link for Jira

1. Open **Orion Offline Mode Design** and click **Share → Copy link**. The browser address-bar URL
   (`https://docs.google.com/document/d/…/edit`) works just as well.
2. Paste it into the comment on **ORN-5** (see A.4).

You don't need to change sharing settings. The app reads the file with your own permission.

### B.5 Quick check

- **My Drive** contains the `Orion demo` folder and `Orion budget (private)`.
- `Orion demo` contains exactly three docs:
  - Orion Offline Mode Design
  - Orion weekly sync 2026-12-04
  - Orion 2.0 release checklist

### B.6 Picking the files in the app (used in Case 3)

When the Google Picker opens from **Choose files**:

1. Open the **Orion demo** folder.
2. Select the three docs. Hold ⌘ (macOS) or Ctrl to select more than one.
3. Click **Select**.

Never select *Orion budget (private)*. Case 6 and Case 12 rely on the app never having seen it.
