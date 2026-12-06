---
name: connect-this-tool
description: Connect an outside AI tool (Claude Code, Cursor, VS Code/Copilot, Claude Desktop or claude.ai, ChatGPT, or another MCP client) to this {{ brand }} instance, over chat instead of a page of instructions. Use whenever a chat user asks to connect, hook up, or use {{ brand }} from their editor, terminal, IDE, or another AI client, or says an existing connection stopped working.
---

# Connect this tool

The user wants their own AI tool talking to this {{ brand }} instance. Do it as a
conversation: find out which tool, hand them what that tool needs, confirm
it landed.

**This should never take six steps.** If you find yourself building a long
ladder for someone, the connect path itself is wrong — say so plainly and
tell them to raise it, rather than walking them down it.

## The one rule that is not negotiable

**Never let a token into this conversation.** Do not ask for one, do not
echo one, do not accept one. If the user pastes something that looks like a
token, tell them immediately:

> That token is now in this conversation's transcript. Go to **/mcp-connect**
> and click Generate again — that revokes the one you just pasted and issues
> a fresh one. Put the new one straight into your editor config, not here.

Then carry on. The token travels from the browser page to their config file
and never through you. This is also why every snippet below puts it in an
`Authorization` header and never in a URL — a token in a query string lands
in proxy logs and browser history.

## The two ways a client connects

Which one depends on what the client lets the person enter.

**A client that signs in (OAuth).** Claude Desktop, claude.ai and ChatGPT add
{{ brand }} as a connector from one URL and then open a sign-in window:

- **The connector URL**: this instance's origin plus `/api/mcp/http`, the
  same URL the connector picker at **/home#connect** shows.
- **No token.** The person signs in to {{ brand }} in the window the client opens;
  the client registers itself, so there is no client id or secret to enter.

**A client that takes a header.** Claude Code, Cursor and VS Code read a
config with a custom header. They can also use the connector URL and sign
in, as the guides at **/home#connect** show; the header is the path this
skill walks, and the one for a setup that cannot finish a browser sign-in:

1. **The endpoint**: this instance's origin plus `/api/mcp/sse`, over SSE.
2. **An `Authorization: Bearer <token>` header**, using a token they generate
   at **/mcp-connect** (shown once; generating again revokes the previous one).

**A client that asks for an OAuth Client ID and Client Secret**, such as
Gemini Enterprise, connects once someone registers it with {{ brand }} by hand. See
*Gemini, and clients that want a Client ID* below; do not hand such a client
the header recipe, it has nowhere to put it.

## Step 1 — ask which tool

Ask, and keep it open: "Which tool are you connecting: Claude Code, Cursor,
VS Code, Claude Desktop, ChatGPT, something else?" Do not assume Claude. If
they name something not listed here, that is fine: go to *Any other MCP
client* below. If they name Gemini, go to *Gemini, and clients that want a
Client ID* below.

**Claude Desktop, claude.ai or ChatGPT**: these reach this instance from
their vendor's cloud. First have them open **/home?tool=<id>#connect** with
`claude-desktop`, `claude-ai` or `chatgpt` as `<id>`; if the guide that
opens is not for their tool, this instance is not reachable from there, so
offer Claude Code, Cursor or VS Code instead and stop here. Otherwise skip
Step 2. Give them
`<BASE_URL>/api/mcp/http` as the connector URL, or send them to
**/home#connect**, which shows it and has the steps for their tool.
`<BASE_URL>` is this instance's public origin, as Step 3 says: if you are
unsure of it, ask them to read it out of their browser's address bar. They
add it as a custom connector in the client and sign in to {{ brand }} when the
client asks. No token is involved, so there is nothing to generate and
nothing to paste. On a Claude Team or Enterprise plan only a workspace admin
can add a custom connector; if the button is greyed out, that is why, and
the admin may already have added {{ brand }} for everyone. Then go to Step 4.

## Step 2 — send them for a token

Point them at **/mcp-connect** in the browser and tell them to click
**Generate connector token**, then come back and say "got it". Do not ask
them to show it to you.

## Step 3 — give them the config for their tool

Substitute this instance's own origin for `<BASE_URL>` — if you are unsure
what it is, ask them to read it out of their browser's address bar rather
than guessing. `<TOKEN>` is theirs to paste; leave it literal.

**Claude Code** — one command, then restart. The server only appears after a
restart; `/mcp` verifies it.

```
claude mcp add --transport sse agnes <BASE_URL>/api/mcp/sse \
  --header "Authorization: Bearer <TOKEN>"
```

**Cursor** — `~/.cursor/mcp.json`

```json
{
  "mcpServers": {
    "agnes": {
      "url": "<BASE_URL>/api/mcp/sse",
      "headers": { "Authorization": "Bearer <TOKEN>" }
    }
  }
}
```

**VS Code / Copilot** — `.vscode/mcp.json` in the workspace root

```json
{
  "servers": {
    "agnes": {
      "type": "sse",
      "url": "<BASE_URL>/api/mcp/sse",
      "headers": { "Authorization": "Bearer <TOKEN>" }
    }
  }
}
```

**Any other MCP client**: first find out what its "add server" form asks
for.

- **A URL and a custom header** (a JSON config file, or a dialog with a
  headers field): give them the endpoint, the transport (SSE) and the header.
  Say plainly that you do not know that tool's exact file path rather than
  inventing one, and offer the shape above as the thing to translate.
- **Only a URL, then a sign-in**: give them `<BASE_URL>/api/mcp/http` with no
  token, as for Claude Desktop.
- **An OAuth Client ID and Client Secret**: see *Gemini, and clients that
  want a Client ID* below.

## Gemini, and clients that want a Client ID

Ask which product they mean and what its connector form asks for, and answer
from that. Do not offer the header recipe to a client with no header field,
and do not invent a setting or a config path.

- **Gemini Enterprise** (a custom MCP server data store, set up in Google
  Cloud, whose form asks for a Client ID and Client Secret): it can connect.
  Whoever manages Gemini Enterprise for their company registers it with {{ brand }}
  once and enters the two values in that form; after that each person signs
  in with their own {{ brand }} account. It reaches this instance from Google's
  cloud, so first check that
  **/documentation/connect-cloud-assistants#gemini-enterprise** opens; if it
  does not, this instance is not reachable from there: say so and stop.
  Otherwise send them there: it has the one-off command and every field of
  the form. Do not retype the command from memory.
- **Another client that asks for a Client ID and Client Secret**: the same
  one-off registration can work, but only when that client's callback
  address is allowed on this instance, which is an admin setting; see *When
  it does not work*. Say you have not confirmed that client, point to the
  Gemini Enterprise page as the pattern, and do not promise it works.
- **Only a URL, then a sign-in**: give them `<BASE_URL>/api/mcp/http` with no
  token, as for Claude Desktop. If the sign-in is refused because the
  redirect is not allowed, that is an admin setting; see *When it does not
  work*.
- **The Gemini app** (gemini.google.com) is not Gemini Enterprise. Google
  offers custom connectors in it only to personal Google accounts in the US,
  so a work account cannot add {{ brand }} there.

When it cannot connect, offer a client that works: Claude Code, Cursor or
VS Code, or, where their **/home?tool=<id>#connect** guide opens, Claude
Desktop, claude.ai or ChatGPT with the connector URL.

## Step 4 — confirm it actually landed

This is the step that makes it a conversation rather than a leaflet.

**A client that signs in** leaves no token for you to look at. Ask them to
have the client list its {{ brand }} tools (or run one); tools showing up is the
proof. If the sign-in window never opened or failed, ask for the exact error.

**A client that takes a header**: a token records when it was last used, so
you can check instead of asking them to trust it:

```
agnes tokens list
```

Look at `last_used_at` on their newest token. If it has a recent timestamp,
their client has authenticated — tell them, and stop. If it is still `-`,
the client has not called yet: have them restart it (Claude Code in
particular only picks the server up on restart) and check once more.

Never report success off the config alone. A config that was written and a
client that connected are different facts.

## When it does not work

Ask for the exact error and take it from there. The failures worth knowing:

- **Nothing appears in the client.** Almost always a restart — Claude Code
  and most editors read MCP config at launch.
- **401 / unauthorized with a token.** The token is wrong, or it was revoked
  by a later Generate click. Have them generate once more and replace it,
  remembering the old one dies the moment a new one is made.
- **401 / unauthorized on a client that signs in.** The sign-in expired or
  was never finished. Have them remove the connector, add it again with the
  connector URL and sign in once more.
- **Sign-in refused: redirect not allowed.** The client's callback is not on
  this instance's list. An admin adds it to `mcp.oauth_redirect_uri_allowlist`
  in the instance settings; this is not something to work around.
- **"MCP endpoint not found" on `/api/mcp/http`.** This instance does not
  serve the sign-in connector. Use a client that takes a header, with the
  `/api/mcp/sse` endpoint and a token from **/mcp-connect**.
- **Connection refused or a TLS error.** Wrong `<BASE_URL>`, or the instance
  is not reachable from their network. Have them open that URL in a browser
  first — if the page does not load, the editor was never the problem.
- **Connected, but no tools.** They authenticated but have no grants. This is
  an access question, not a connection one: point them at an admin.

Never work around a TLS error by disabling verification. If someone suggests
`-k`, `NODE_TLS_REJECT_UNAUTHORIZED=0`, or similar, refuse — that hides the
real fault and ships a broken trust chain.

## After it works

Tell them what they can now do from that tool, briefly — query registered
tables, search the library, read the fact graph — and that `/mcp` (or their
client's equivalent) lists exactly which tools their grants give them. If
that list is emptier than they expected, that is grants, not connection.
