---
title: Connecting your AI tools
summary: Use {{ brand }} from Claude Desktop, Claude.ai, Claude Code, Cursor, VS Code, ChatGPT and other MCP clients with one connector URL.
section: Using Agnes in your tools
order: 10
requires: mcp_connector_ui
---

You don't have to come to the {{ brand }} web app to use it. If you already work
in an AI assistant such as Claude Desktop, Claude.ai, Claude Code, Cursor,
VS Code (Copilot) or ChatGPT, you can connect that assistant to {{ brand }}. It
then gets the same data, definitions and skills you have here, with the same
permissions.

The connection uses MCP (Model Context Protocol), the standard way AI tools
plug in outside services. You add one connector URL to your tool, sign in
once in your browser, and you're done.

## Where the setup guides live

Open [Use {{ brand }} in your AI tool](/connect).
Pick your tool at the top (Claude, Claude Code, other tools or Terminal) and
follow its three steps. The connector URL is
`{{ server_url }}/api/mcp/http`, and every guide shows it ready to copy.

Every guide ends the same way. Ask your assistant:

> Using {{ brand }}, what can you see for me?

If {{ brand }} answers with the data and documents you can reach, the
connection works.

### What the setup looks like, per tool

| Tool | How you add {{ brand }} | How you sign in |
|---|---|---|
| Claude Desktop | Settings → Connectors → **Add custom connector**, name it **{{ brand }}**, paste the URL | A browser window opens; sign in and click **Allow** |
| Claude.ai | Settings → Connectors → **Add custom connector**, name it **{{ brand }}**, paste the URL | Browser sign-in, then turn the connector on in a chat |
| Claude Code | Run one `claude mcp add` command (copy it from the guide) | Start a new Claude Code session, run `/mcp`, choose your workspace's short name → **Authenticate** |
| Cursor | Add the URL to `.cursor/mcp.json` or `~/.cursor/mcp.json` | Settings → MCP, then the sign-in action next to the server |
| VS Code (Copilot) | **MCP: Add Server** from the Command Palette, or `.vscode/mcp.json` | Browser sign-in; then enable the tools in Copilot Agent mode |
| ChatGPT | Add a remote MCP server in the connector settings | Browser sign-in and consent |

These steps happen inside the other tool, so its menus may move between
versions. The guide on [Use {{ brand }} in your AI tool](/connect) always has the
current wording.

**Gemini Enterprise** connects too, but not from Home: whoever manages it for
your company registers it with {{ brand }} once, then everyone signs in. See
[Gemini Enterprise](#gemini-enterprise) below.

**Claude.ai and Claude Desktop on Team or Enterprise plans:** only a workspace
admin can add a custom connector, so the button is greyed out for everyone
else. That is expected. Check your Connectors list first, because an admin may
already have added {{ brand }} for the whole workspace. If it isn't there, the
Claude.ai and Claude Desktop guides have a **Copy request for your admin**
button with a ready-made message you can send.

## Gemini Enterprise

Gemini Enterprise can use {{ brand }} as a custom MCP server. Unlike Claude or
ChatGPT, it does not register itself when it connects. Its setup form asks for a
**Client ID** and a **Client Secret** instead. Someone registers Gemini Enterprise
with {{ brand }} once, gets the two values, and enters them in that form. After
that, each person signs in with their own {{ brand }} account and sees only what
they can see in {{ brand }}.

The setup is done by whoever manages Gemini Enterprise for your company in Google
Cloud. Everyone else only signs in.

### Step 1: get a Client ID and Client Secret

Run this once, from any computer:

```bash
curl -s -X POST {{ server_url }}/api/mcp/http/register \
  -H 'Content-Type: application/json' \
  -d '{"client_name":"Gemini Enterprise","redirect_uris":["https://vertexaisearch.cloud.google.com/oauth-redirect"],"grant_types":["authorization_code","refresh_token"],"token_endpoint_auth_method":"client_secret_basic","scope":"read"}'
```

The answer contains `client_id` and `client_secret`. The secret does not expire.
Keep it as private as a password, and don't paste it into a chat or a ticket.

### Step 2: add {{ brand }} in Gemini Enterprise

In Gemini Enterprise, add a custom MCP server data store, following
[Google's guide](https://docs.cloud.google.com/gemini/enterprise/docs/connectors/custom-mcp-server/set-up-custom-mcp-server).
Fill in the form like this:

| Field | Value |
|---|---|
| MCP server URL | `{{ server_url }}/api/mcp/http` |
| Authorization URL | `{{ server_url }}/api/mcp/http/authorize` |
| Token URL | `{{ server_url }}/api/mcp/http/token` |
| Client ID, Client Secret | the values from step 1 |
| Scopes | `read` |
| Use HTTP Basic Authentication | on (Google's default) |
| Enable PKCE Support | on |

Click **Verify Auth** and sign in to {{ brand }}. The {{ brand }} page that opens
says you will be sent to `vertexaisearch.cloud.google.com`. That is Gemini
Enterprise, so click **Allow**.

Then enable only the actions your people need. {{ brand }} offers more tools than
the 100 actions Google recommends enabling for one data store.

### Step 3: each person signs in

The first time Gemini Enterprise uses {{ brand }} for someone, it asks them to
sign in to {{ brand }} and click **Allow**. From then on it works as that person,
with their permissions.

### If the Gemini Enterprise setup fails

| What you see | What to do |
|---|---|
| Step 1 answers `Redirect URI not allowed` | Your admin has replaced the built-in callback list. Ask them to add `https://vertexaisearch.cloud.google.com/oauth-redirect` to `mcp.oauth_redirect_uri_allowlist` in [Instance settings](/admin/server-config). |
| **Verify Auth** fails after you click **Allow** | Check that **Use HTTP Basic Authentication** is on and that the Client ID and Secret are copied whole. Step 1 registered the client for HTTP Basic, so turning it off makes the sign-in fail. |
| Sign-in fails before the {{ brand }} page opens | Check that **Enable PKCE Support** is on. {{ brand }} requires it. |

### The Gemini app is different

The Gemini app at gemini.google.com is not Gemini Enterprise. Google offers custom
connectors in the Gemini app only to personal Google accounts in the US (see
[Google's help](https://support.google.com/gemini/answer/17209137)). A work
account cannot add {{ brand }} there.

## Tools that can't do the browser sign-in

Some clients or locked-down setups can't finish a browser sign-in. For those,
open [Connect your editor](/mcp-connect). It gives you a personal access token
and ready-to-paste config for Claude Code, Cursor and VS Code (Copilot):

- Until you generate a token, the snippets show `<your-token>` where it goes.
- After you generate one, it is masked in the snippet. The eye button shows it;
  the copy button copies the snippet with the real token either way.
- The token is shown **once**, inside the config snippets. Copy the snippet
  for your editor before you leave the page.
- It lasts one year.
- Clicking generate again replaces the old token, so any editor still using
  the old one stops working until you paste the new config.

You can also reach this page from the **Client can't complete the browser
sign-in?** link under the tool guides on [Use {{ brand }} in your AI tool](/connect).

If a client reports `401 invalid_token` from the connector URL, sign in
through the client's OAuth flow or configure it with a personal access token.
The browser session used to sign in is separate from the connector credential.

## What your assistant can do once connected

The connector gives your assistant the tools {{ brand }} uses itself. What you
can actually reach depends on your permissions and on what your instance has
turned on. The main groups:

- **Data:** list the tables you can access, see their columns and sample
  rows, and run SQL queries.
- **Semantic layer:** look up your organization's metrics and glossary terms, so
  answers use the official definition rather than a guess (see
  [Metrics, definitions and the glossary](/documentation/metrics-and-definitions)).
- **Knowledge:** search company memory and the files in your Library.
- **Skills:** find the skills available to you by name or keyword. When skill
  reading is turned on, your assistant reads one skill's full instructions, in
  parts, and is told to load the matching skill before it starts a task;
  otherwise the instructions come with the list. Only a skill's instructions
  come through, not its other files.
- **Your stack:** browse and add items to your stack, the same as in the
  [Library](/library) and [Plugins](/plugins).
- **Help:** search and read this documentation, so you can ask your assistant
  "how do I…" questions about {{ brand }} itself.
- **Optional features:** artifacts, data apps, agents and issue reports, on
  instances that have them turned on.

Your admin may also have connected outside services to {{ brand }}. Their
tools show up as extra tools, but only if you've been granted access. If an outside tool returns a short summary and separate structured records, your assistant receives both, including in chat and through the local CLI connector. When personal-data redaction is configured and the tool returns structured records, the assistant receives those redacted records in both channels instead of the original prose summary.

A cloud agent that your admin connects through an identity-aware edge proxy
(for example Cloudflare Access) works as you, but with a smaller toolset: only
the read-only tools your admin allows for that connection. An outside
service's tool is among them only when your admin allowed it there and you
have access to it. For Grok Bot, see
[Connect Grok Bot with your company sign-in](/documentation/grok-bot-company-sign-in).

To see exactly what your account can reach, ask your assistant to list its
{{ brand }} tools once it is connected. The skills you have are in your
[Library](/library).

**Claude Desktop Cowork users:** each plugin's page has **Download for Cowork**.
It gives you a zip file of that plugin, which you can upload as a personal
plugin in Cowork. For live
data, use the connector.

## Reading BigQuery with your own Google account

If your organization has {{ brand }} read BigQuery with each person's own
Google account, connect yours once. See
[Connecting your Google account for BigQuery](/documentation/connect-bigquery-account).

## Keeping your access safe

- **Treat the connector URL as private.** The setup page asks you not to share
  it.
- **Never share a token.** A token lets anyone act as you, with all your
  access. Don't paste it into a chat, a ticket or a shared document. If
  someone needs access, an admin can give them their own account.
- **Manage your tokens in your settings.** Open [API & CLI](/settings/api)
  (it's also in the account menu) and look under **Personal access
  tokens**. You can see every token you've created, when each was last used
  and when it expires. The last-used time can lag when several
  requests use the same token at once. You can revoke any token you no longer
  need.
  A token's name is plain text of at most 200 characters: line breaks, tabs
  and invisible formatting characters are refused.
- **Revoke right away if a token might have leaked.** Then generate a new
  one and update your tools.
- **A Cowork setup bundle** is exchanged for a token named
  "Agnes Cowork (bundle a1b2c3d4)" when Cowork setup reaches {{ brand }},
  where `a1b2c3d4` is the prefix of the bundle's "Agnes Cowork Setup
  (auto-generated)" token. New bundles show this prefix in `README.txt`.
  When setup cannot reach {{ brand }}, it uses the "Agnes Cowork Setup
  (auto-generated)" token instead, and anyone who holds the bundle can
  still exchange it until it expires, 24 hours after it was generated. Revoking the "Agnes Cowork Setup (auto-generated)" token
  under **Personal access tokens** stops neither the exchange nor the
  "Agnes Cowork (bundle a1b2c3d4)" token. If a bundle leaked:
  1. In [API & CLI](/settings/api), under **Cowork setup bundles**, find the
     bundle by its prefix and choose **Revoke** from its actions menu. In the CLI, run
     `agnes auth token setup-bundle list`, then
     `agnes auth token setup-bundle revoke <id>` with the full ID. Revoking
     the bundle also revokes its "Agnes Cowork Setup (auto-generated)" token.
     If the bundle is missing from the list, check **Personal access tokens**
     for any tokens that still work.
  2. Under **Personal access tokens**, revoke the "Agnes Cowork Setup
     (auto-generated)" token and the "Agnes Cowork (bundle a1b2c3d4)"
     token, if there is one.
  3. A minute later, check the list again and revoke an "Agnes Cowork
     (bundle a1b2c3d4)" token that appeared since: an exchange that started
     before you stopped the bundle, or before it expired, can still finish.

  A bundle used before this naming was introduced created a token named
  "Agnes Cowork (auto-generated)" instead; if such a bundle leaked, revoke
  every token with that name, then set up Cowork again on your other
  computers, because their tokens have the same name.
- **Removing a connector** from your AI tool disconnects that tool. When the
  tool signed in through Agnes and revokes its sign-in as it disconnects,
  every credential Agnes gave that tool for your account stops working at
  once. To stop a token-based connection completely, also revoke its token.
- **Signing out signs out your connectors.** When you sign out of {{ brand }},
  change or reset your password, or an admin ends your sessions, every tool
  that signed in through {{ brand }} stops working and asks you to sign in
  again; a personal access token keeps working until you revoke it. Ending
  sessions works only on an instance that keeps its application state in
  Postgres.

## Troubleshooting

- **Sign-in refused: redirect not allowed.** Ask an admin to add the client's
  callback to `mcp.oauth_redirect_uri_allowlist` in
  [Instance settings](/admin/server-config). This setting replaces the built-in
  list, so the admin should keep every callback the instance still needs.
  Loopback callbacks are always allowed. A Microsoft 365 Copilot connector
  signs in through `https://teams.microsoft.com/api/platform/v1.0/oAuthRedirect`.
  The server log names the refused callback in a `MCP OAuth /register refused`
  line.
- **The first question fails right after you sign in.** Wait a few seconds
  and ask again. The connection sometimes needs a moment to settle.
- **Claude Code doesn't show the server.** Fully quit and restart Claude
  Code. Servers you add only appear in new sessions.
- **"MCP endpoint not found."** Your instance may be running an older release.
  Remove the connector and add it again using the SSE address:
  `claude mcp add --transport sse <short-name> {{ server_url }}/api/mcp/sse`,
  where `<short-name>` is your workspace's short name.
- **VS Code sign-in gets stuck.** Run **MCP: Clear Saved Authorizations**
  from the Command Palette, remove the server, add it again and restart
  VS Code.
- **Tables or skills are missing.** The connector only shows what your
  account can access. See
  [Troubleshooting and getting help](/documentation/troubleshooting).

## Tips

- Start with a question about your data rather than a general one. That
  confirms the assistant is really using {{ brand }}.
- Mention {{ brand }} by name in your prompt, for example "Use {{ brand }} to
  show me last month's revenue by region." This helps the assistant pick the
  right tools when several are connected.
- For heavy analysis on your own computer, where you're working with a lot of
  rows at once, the [{{ brand }} CLI](/documentation/cli-and-claude-code) is
  the better fit. The connector is best for asking questions from the tool
  you already use.
