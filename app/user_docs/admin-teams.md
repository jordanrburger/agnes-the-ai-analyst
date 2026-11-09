---
title: "Admin guide: setting up the Microsoft Teams bot"
summary: What to create in your Microsoft tenant for the Teams bot, and where to enter its app ID, tenant ID, app type and app password in {{ brand }}.
section: For admins
order: 30
audience: admin
requires: teams_bot
---

The Teams bot lets people chat with {{ brand }} in a 1:1 conversation in
Microsoft Teams. A person first links their Teams account to their {{ brand }}
account with the link the bot sends them; after that, what they write to the
bot is answered like a Slack direct message, with the same chat access rules.
Sending `new` starts a conversation from scratch. Approvals and questions the
agent needs answered are not shown in Teams; the bot sends a link to continue
the chat on the web.

Every {{ brand }} instance uses its own bot, registered in your own Microsoft
tenant. Nothing is shared with other instances.

## What to create in Azure

In the Azure portal, someone who can create app registrations in your
Microsoft Entra tenant creates:

1. **An app registration**, single tenant unless people from other tenants
   must reach the bot. No Microsoft Graph permissions are needed. Create a
   client secret for it and copy the value right away; it is shown only once.
2. **An Azure Bot** that uses this app registration (the same single or multi
   tenant type), with the **Microsoft Teams** channel turned on. Its
   **messaging endpoint** is the address the Teams card in {{ brand }} shows,
   ending in `/api/teams/messages`.

Microsoft must be able to reach that address from the internet. When
{{ brand }} runs on your own servers without a public address, publish only
that one path, for example through your reverse proxy; every request on it is
checked for Microsoft's signature. {{ brand }} itself must reach
`login.botframework.com`, `login.microsoftonline.com` and
`smba.trafficmanager.net` to check those requests and to answer.

The bot answers only in 1:1 chats. With a single tenant app it answers only
people of your tenant; a request from another tenant is ignored.

## What to enter in {{ brand }}

Open [Instance settings](/admin/server-config/integrations):

- **Teams app ID**: the app registration's Application (client) ID.
- **Teams tenant ID**: the Directory (tenant) ID.
- **Teams app type**: single tenant or multi tenant, the same as the app
  registration.
- **App password**, on the **Microsoft Teams bot** card: the client secret.
  It is kept only in the vault and never shown again.

The card also has **Copy messaging endpoint**. Changes apply without a
restart. The same is available as `agnes admin teams-secret status`, `set`
and `clear`.

## How people link their Teams account

The bot serves only people who linked their Teams account to their
{{ brand }} account. Someone who writes to it for the first time, or adds it
in Teams, gets a link that works once and for 10 minutes; they open it while
signed in to {{ brand }}, check that the Teams account shown is theirs and
confirm. Someone who asks for more than three links in 10 minutes is asked to
use the newest one. Each
{{ brand }} account has one linked Teams account; linking again replaces it.
Linking needs the Postgres database.
