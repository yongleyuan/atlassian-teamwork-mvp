# Set up Jira Cloud OAuth 2.0 (3LO)

Time: ~10 minutes. You need an Atlassian account and a Jira Cloud site. A free site
(up to 10 users) works: <https://www.atlassian.com/software/jira/free>.

The app only ever **reads** from Jira. It requests exactly these scopes:

| Scope | Why |
|-------|-----|
| `read:jira-work` | projects, issues, comments, issue links |
| `read:jira-user` | names of assignees/reporters (to build Person nodes) |
| `read:me` | your Atlassian account id/e-mail (to label the connection) |
| `offline_access` | a refresh token, so syncs work without re-login every hour |

## 1. Create the app

1. Open the developer console: <https://developer.atlassian.com/console/myapps/>.
2. **Create → OAuth 2.0 integration**. Name it e.g. `Teamwork Graph Lite (local)`, accept the terms.

## 2. Add permissions (scopes)

1. In the app, open **Permissions**.
2. Next to **Jira API** click **Add**, then **Configure** → **Edit Scopes** (classic scopes) →
   tick `read:jira-work` and `read:jira-user` → **Save**.
3. Next to **User identity API** click **Add** (this grants `read:me`).

`offline_access` is requested at sign-in time; no console setting is needed.

## 3. Set the callback URL

1. Open **Authorization** → **OAuth 2.0 (3LO)** → **Configure**.
2. Callback URL — must match **exactly** (scheme, host, port, path):
   - Local: `http://localhost:8000/api/integrations/jira/callback`
   - Hosted: `https://<your-domain>/api/integrations/jira/callback`

   Tip: create **two apps** (local and hosted), each with its own callback and secret.
   `localhost` always means the visitor's *own* computer, so a local callback can never
   serve other people (report §10.1).

## 4. Copy credentials into `.env`

Open **Settings** in the app and copy:

```dotenv
ATLASSIAN_CLIENT_ID=<Client ID>
ATLASSIAN_CLIENT_SECRET=<Secret>
ATLASSIAN_REDIRECT_URI=http://localhost:8000/api/integrations/jira/callback
```

Never commit `.env`. Rotate the secret in the console if it ever leaks.

## 5. Let other people connect (optional)

A new app is **private**: only its owner can authorise it. To test with a second user
(UAT multi-user isolation), open **Distribution → Edit → Sharing**, fill in the
vendor/privacy fields and save. Each person then connects their *own* Jira account
from the app's Sources page.

## 6. Verify

1. Restart the API so it reads the new variables.
2. In the app go to **Sources → Connect Jira**. You will see Atlassian's consent screen listing
   the read scopes above. Pick your site and accept.
3. You land back on **Sources** with "Jira connected"; one data source appears per Jira site.

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| "redirect_uri is not registered" | The callback in step 3 and `ATLASSIAN_REDIRECT_URI` differ (check trailing slash, port, http/https). |
| Back on Sources with `reason=invalid_state` / `state_expired` | Start again from the Connect button; each attempt is valid for 10 minutes, once. |
| Connection shows **Re-authorisation required** | The refresh token was revoked or expired (Atlassian rotates them). Click **Reconnect**. |
| "Jira OAuth is not configured on this server" | `ATLASSIAN_CLIENT_ID`/`SECRET` are empty in the API's environment. |

To revoke access entirely: <https://id.atlassian.com/manage-profile/apps> → find the app → **Remove access**
(Atlassian offers no API for apps to revoke 3LO grants, so disconnecting in our UI deletes the
tokens locally and you remove the grant there).
