# Set up Google OAuth 2.0 + Picker (Drive, `drive.file`)

Time: ~15 minutes. You need a Google account and access to the Google Cloud console.

The app reads **only the Drive files and folders you explicitly pick** in the Google Picker.
It uses the `drive.file` scope (per-file access), never full-Drive scopes:

| Scope | Why |
|-------|-----|
| `https://www.googleapis.com/auth/drive.file` | read the files you pick |
| `openid`, `email` | label the connection with your Google e-mail |

## 1. Create a project and enable APIs

1. <https://console.cloud.google.com/> → project selector → **New project** (e.g. `teamwork-graph-lite`).
2. **APIs & Services → Library**: enable **Google Drive API** and **Google Picker API**.

## 2. Configure the consent screen

1. **APIs & Services → OAuth consent screen** (shown as *Google Auth Platform* in newer consoles).
2. User type **External** → app name, support e-mail, developer e-mail.
3. **Data access / Scopes**: add `.../auth/drive.file`, `openid`, `.../auth/userinfo.email`.
4. **Audience / Test users**: add your own Gmail address and every UAT tester's address.
   While the app is in *Testing*, only these accounts can connect.

> **Testing-mode caveat:** Google expires refresh tokens of *External + Testing* apps after
> **7 days**. The app detects this (`invalid_grant`) and shows **Re-authorisation required**;
> click Reconnect. Publishing the app removes the limit (requires Google's verification for
> production use).

## 3. Create the OAuth client (server side)

1. **APIs & Services → Credentials → Create credentials → OAuth client ID**.
2. Application type **Web application**.
3. **Authorized JavaScript origins** (used by the Picker in the browser):
   - `http://localhost:3000` (hosted: `https://<your-domain>`)
4. **Authorized redirect URIs** (must match exactly):
   - `http://localhost:8000/api/integrations/google/callback`
   - hosted: `https://<your-domain>/api/integrations/google/callback`
5. Create → copy **Client ID** and **Client secret**.

## 4. Create the browser API key (for the Picker)

1. **Credentials → Create credentials → API key**.
2. **Edit API key**:
   - Application restrictions → **Websites** → `http://localhost:3000/*` (and your hosted origin).
   - API restrictions → **Restrict key** → **Google Picker API** only.

This key is public by nature (it ships to the browser); the restrictions are what protect it.

## 5. Find the project number

**IAM & Admin → Settings** (or the project dashboard) → **Project number**. This is `GOOGLE_APP_ID`.
It lets files picked in the Picker be opened by this app's server-side token.

## 6. Fill in `.env`

```dotenv
GOOGLE_CLIENT_ID=<...>.apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=<...>
GOOGLE_REDIRECT_URI=http://localhost:8000/api/integrations/google/callback
GOOGLE_API_KEY=<browser API key>
GOOGLE_APP_ID=<project number>
```

## How the Picker works without exposing server tokens

Report §10.4 forbids sending provider tokens to the frontend. The Picker, however, needs an
OAuth token in the browser. Resolution:

1. The server holds its own refresh/access token (from the OAuth callback), encrypted.
2. The browser asks Google Identity Services for its **own** short-lived `drive.file` token,
   used only to show the Picker. It is never sent to our server.
3. Picking a file grants *this app* (same Cloud project, identified by `GOOGLE_APP_ID`)
   access to that file for this user. The server's token can then read exactly those files.
4. The browser sends only the selected **file ids** to the API; the server verifies each one
   with its own token before saving the selection.

## 7. Verify

Restart the API → **Sources → Connect Google Drive** → consent → back on Sources →
**Choose files** opens the Picker → selected files appear under the Drive source.

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| `Error 400: redirect_uri_mismatch` | Redirect URI in step 3 ≠ `GOOGLE_REDIRECT_URI`. |
| `Error 403: access_denied` (app not verified) | Add your account under **Test users** (step 2.4). |
| Picker shows "The API developer key is invalid" | Check `GOOGLE_API_KEY` restrictions include your origin and the Picker API. |
| Files from a picked *folder* are missing | `drive.file` may not cover every child of a picked folder; pick the files directly. |
| Re-authorisation required after a week | Testing-mode 7-day refresh-token limit (see step 2). |

Revoke access any time at <https://myaccount.google.com/permissions>; disconnecting in the app
also calls Google's revoke endpoint.
