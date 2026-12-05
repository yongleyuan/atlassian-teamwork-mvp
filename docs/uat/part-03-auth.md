# UAT — Part 03: Accounts, sessions & CSRF

**Scope:** sign-up, e-mail verification, sign-in/out, session cookies, CSRF, brute-force protection.
**Spec:** §10.3 (login, Secure/HttpOnly/SameSite cookies, CSRF, no shared demo accounts),
§10.7 (rate limiting, brute-force protection).

## Setup

API only (the UI arrives in Part 08). Use the interactive docs at `http://localhost:8000/docs`
or `curl`. Start the API against the test DB:

```bash
conda activate teamwork-graph && make test-db-up
# in backend/:
DATABASE_URL=postgresql+psycopg://teamwork_app:app-test-password@localhost:55432/teamwork_test \
  uvicorn app.main:app --port 8000
```

`make test-db` must have run once to create `teamwork_test`.

## Criteria

| ID | Priority | Given / When / Then |
|----|----------|---------------------|
| UAT-03-01 | Must | **Given** no account, **when** I register with a valid e-mail and a password of ≥ 10 characters, **then** I get 201 and can sign in. |
| UAT-03-02 | Must | **Given** an account `bob@example.com`, **when** someone registers `BOB@example.com`, **then** they get 409 (e-mails are case-insensitive). |
| UAT-03-03 | Must | **Given** a wrong password *or* an unknown e-mail, **when** I sign in, **then** both cases return the same 401 message (no account enumeration). |
| UAT-03-04 | Must | **Given** 5 failed sign-ins, **when** I try the correct password, **then** I get 429 "Too many failed attempts" for 15 minutes. |
| UAT-03-05 | Must | **Given** more than `LOGIN_RATE_LIMIT_PER_MINUTE` auth calls from one IP within a minute, **then** further calls get 429 with `Retry-After`. |
| UAT-03-06 | Must | **Given** a successful sign-in, **when** I inspect `Set-Cookie`, **then** `tg_session` is `HttpOnly; SameSite=Lax` (and `Secure` when `COOKIE_SECURE=true`), and `tg_csrf` is readable by JS. |
| UAT-03-07 | Must | **Given** I am signed in, **when** I send a POST without `X-CSRF-Token`, with a wrong token, or with a foreign `Origin`, **then** I get 403 and nothing changes. |
| UAT-03-08 | Must | **Given** I sign out, **when** I reuse the old cookie, **then** I get 401. |
| UAT-03-09 | Must | **Given** `EMAIL_VERIFICATION_REQUIRED=true`, **when** I register and sign in before verifying, **then** I get 403; after opening the link (logged in dev, e-mailed with SMTP) I can sign in; the link works only once. |
| UAT-03-10 | Must | **Given** database access, **when** I look at `sessions`, **then** only SHA-256 hashes are stored, never the cookie value; `users.password_hash` is argon2id. |
| UAT-03-11 | Should | **Given** any `/api/*` response, **then** it carries `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`. |
| UAT-03-12 | Should | **Given** sign-ins, failures, lockouts and sign-outs, **then** each is recorded in `audit_events`. |
