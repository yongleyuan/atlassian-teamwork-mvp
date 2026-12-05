# UAT — Part 05: OAuth connections (Jira Cloud & Google)

**Scope:** connect / reconnect / disconnect providers, state handling, encrypted tokens, safe refresh.
**Spec:** §10.4 (per-user tokens, encryption, rotation, serialised refresh, state), §10.8 bullets 4–6.
**Prerequisites:** credentials per [docs/setup/atlassian-oauth.md](../setup/atlassian-oauth.md) and
[docs/setup/google-oauth.md](../setup/google-oauth.md). Until the UI lands (Part 09), drive the flow
with `/docs` + a browser tab for the provider consent page.

## Criteria

| ID | Priority | Given / When / Then |
|----|----------|---------------------|
| UAT-05-01 | Must | **Given** I am signed in, **when** I start "Connect Jira" and approve on Atlassian, **then** I land on `/sources?oauth=connected&provider=jira` and see one data source per Jira site I granted. |
| UAT-05-02 | Must | **Given** I am signed in, **when** I connect Google, **then** I land on `/sources?oauth=connected&provider=google` and a "Google Drive · my@email" source exists. |
| UAT-05-03 | Must | **Given** the consent screens, **then** Jira shows only read scopes (+ offline access) and Google shows only `drive.file` (+ e-mail) — never full-Drive access. |
| UAT-05-04 | Must | **Given** a used or 10-minute-old authorisation link, **when** I complete it, **then** I am returned with `reason=state_reused` / `state_expired` and no connection is created. |
| UAT-05-05 | Must | **Given** user B, **when** B opens a callback URL generated for user A, **then** B gets `reason=invalid_state` and A's account is not linked to B. |
| UAT-05-06 | Must | **Given** I deny consent at the provider, **then** I return with `reason=access_denied` and nothing is stored. |
| UAT-05-07 | Must | **Given** a connection, **when** I inspect browser network responses, `GET /api/integrations`, the redirect URLs, logs and traces, **then** no access token, refresh token, authorisation code or client secret appears anywhere. |
| UAT-05-08 | Must | **Given** database access, **then** `oauth_connections.access_token_enc` / `refresh_token_enc` are ciphertext; copying one row's ciphertext into another row makes it undecryptable. |
| UAT-05-09 | Must | **Given** an expired access token and many simultaneous requests, **then** exactly one refresh call reaches the provider and all requests use the new token (automated: `test_concurrent_refresh_is_serialised`). |
| UAT-05-10 | Must | **Given** Atlassian rotates the refresh token, **then** the new refresh token is stored and the next refresh uses it. |
| UAT-05-11 | Must | **Given** I revoke the app at the provider (or Google testing-mode 7-day expiry), **when** a refresh is attempted, **then** the connection shows **Re-authorisation required** and no further refresh calls are made until I reconnect. |
| UAT-05-12 | Must | **Given** I disconnect a connection, **then** its data sources and all synced data disappear, Google's token is revoked, and an `integration.disconnected` audit event exists. |
| UAT-05-13 | Should | **Given** I reconnect the same provider account, **then** the existing connection is updated (no duplicates) and its sources are kept. |
| UAT-05-14 | Should | **Given** an OAuth callback, **then** `GET /api/telemetry/traces?kind=oauth` shows it with steps `oauth.state.validate → oauth.code.exchange → oauth.identity.fetch → oauth.sources.ensure` and the outcome. |
