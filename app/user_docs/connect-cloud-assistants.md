---
title: Connecting Claude Desktop, Claude.ai, ChatGPT and Gemini Enterprise
summary: Add {{ brand }} as a connector to an assistant that runs in its vendor's cloud.
section: Using Agnes in your tools
order: 11
requires: mcp_connector_ui
---

These assistants reach {{ brand }} from their vendor's cloud, not from your
computer. The connector URL, the sign-in and what your assistant can do are the
same as in [Connecting your AI tools](/documentation/connect-your-tools).

| Tool | How you add {{ brand }} | How you sign in |
|---|---|---|
| Claude Desktop | Settings → Connectors → **Add custom connector**, name it **{{ brand }}**, paste the URL | A browser window opens; sign in and click **Allow** |
| Claude.ai | Settings → Connectors → **Add custom connector**, name it **{{ brand }}**, paste the URL | Browser sign-in, then turn the connector on in a chat |
| ChatGPT | Add a remote MCP server in the connector settings | Browser sign-in and consent |

**Claude.ai and Claude Desktop on Team or Enterprise plans:** only a workspace
admin can add a custom connector, so the button is greyed out for everyone
else. That is expected. Check your Connectors list first, because an admin may
already have added {{ brand }} for the whole workspace. If it isn't there, the
Claude.ai and Claude Desktop guides have a **Copy request for your admin**
button with a ready-made message you can send.

**Claude Desktop Cowork users:** each plugin's page has **Download for Cowork**.
It gives you a zip file of that plugin, which you can upload as a personal
plugin in Cowork. For live
data, use the connector.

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
