---
title: Connect Grok Bot with your company sign-in
summary: Add {{ brand }} to Grok Bot through your company's sign-in page, so the Bot works as you with the tools your admin allows and no token to paste.
section: Using {{ brand }} in your tools
order: 26
requires: mcp_edge_identity
---

When your admin has put your company's sign-in in front of {{ brand }} for cloud
agents, Grok Bot can reach {{ brand }} as you. You sign in once with your company
account. There is no personal token to create or paste, so there is no token the Bot
could leak.

## Before you start

- You need an active {{ brand }} account with the same email address your company
  sign-in uses. If you have never signed in to {{ brand }}, do that once first.
- Ask your admin for the connector address. It is a separate address in front of
  {{ brand }} and ends in `/api/mcp/http`.

## Connect

1. In Grok Bot, add an MCP connector with the address your admin gave you.
2. Grok Bot opens your company's sign-in page. Sign in as usual, including any
   multi-factor approval.
3. Ask the Bot to run the `whoami` tool. It answers with your name and email
   address. That shows the connection works as you. If the Bot does not have
   `whoami`, ask your admin to add it to the tools allowed for cloud agents.

Start a new conversation after you connect, so the Bot sees the {{ brand }} tools
from the start.

## What the Bot can and cannot do

- **It works as you.** It sees only the data you are allowed to see.
- **It uses the tools your admin allows.** Your admin can limit this
  connection to a list of tools, often ones that only read, for example
  finding tables, running read-only queries, and reading documentation and
  artifacts. A tool that is not on the list is closed for this connection,
  even if you are an admin.
- **It can change things if your admin allows that.** Without a list, or with
  tools that change things on it, the Bot has the same tools as any other way
  you connect to {{ brand }}: it can change things, as you, and an admin's Bot
  gets admin tools too.
- **Outside services only when your admin allows them.** A tool that your
  admin connected from another service works only if your admin allowed it for
  this connection and you have access to it. If that service signs in as you,
  connect it in [Settings › Connections](/settings/connections) first.
- **Every call is recorded.** {{ brand }} writes each call to its audit log under
  your account.

## If something does not work

| What you see | What it means | What to do |
|---|---|---|
| `Authentication required` | The connector received a request without your company sign-in. | Reconnect the connector and sign in again. Follow these steps if the message also suggests using a token. |
| `invalid_edge_assertion` | {{ brand }} rejected the sign-in proof, for example because it expired. | Reconnect and sign in again. If it keeps happening, tell your admin. |
| `no_active_account` | {{ brand }} has no active account with your sign-in email. | Sign in to {{ brand }} once, or ask your admin to check your account. |
| `This tool is not available to this client` | The tool is not on the list your admin allows for cloud agents. | Ask your admin whether it can be added. |

## Tips

- Ask the Bot to list its {{ brand }} tools when you start. The list shows exactly
  what this connection allows.
- To use your {{ brand }} skills in the Bot as well, see
  [Your skills in Grok Bot](/documentation/grok-bot-skills).
- For other ways to connect your tools, see
  [Connect your tools](/documentation/connect-your-tools).
