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
Answers with tables or charts arrive as cards with real tables and chart
images, and suggested follow-up questions show as buttons that ask the question
when clicked.
Sending `new` starts a conversation from scratch. Approvals and questions the
agent needs answered are not shown in Teams; the bot sends a link to continue
the chat on the web.

Every {{ brand }} instance uses its own bot, registered in your own Microsoft
tenant. Nothing is shared with other instances.

What people see and do is in [Chatting with {{ brand }} in Microsoft Teams](/documentation/teams).

## What Microsoft requires

- The app registration and the Azure Bot live in the Microsoft tenant where
  people use Teams. Microsoft now creates new Azure Bots as single tenant, so
  a new bot serves only that tenant.
- People who chat with the bot need a Teams licence in that tenant.
- Your Teams admin must allow custom apps for your organization, so the
  Teams app package (see *Install the bot in Teams*) can be uploaded.

## What to create in Azure

In the Azure portal, someone who can create app registrations in your
Microsoft Entra tenant creates:

1. **An app registration**, single tenant. No Microsoft Graph permissions
   are needed. Create a client secret for it and copy the value right away;
   it is shown only once.
2. **An Azure Bot** that uses this app registration, single tenant as well,
   with the **Microsoft Teams** channel turned on. An older multi tenant bot
   still works; set **Teams app type** to multi tenant for it. Its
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

## Install the bot in Teams

Teams shows the bot to people only once its Teams app package is installed
in your organization. The package is a zip file with three files at its
root, not in a folder:

- `manifest.json`, described below.
- `color.png`: the full color icon, 192 x 192 pixels.
- `outline.png`: the outline icon, 32 x 32 pixels, a white glyph on a
  transparent background.

The fields that matter in `manifest.json`:

- `id`: a new GUID of your own for the Teams app package. It is not the bot's ID.
  Keep it when you publish a new version.
- `bots[0].botId`: the app registration's Application (client) ID, the same
  value as **Teams app ID** in {{ brand }}.
- `bots[0].scopes`: only `personal`. The bot answers only in 1:1 chats.
- `bots[0].supportsFiles`: `false`. The bot does not take files.
- `validDomains`: the host name of this {{ brand }} instance, without
  `https://`, so the links the bot sends open without a warning.
- `name`, `description` and `developer`: what people see in Teams. The
  `developer` URLs must be `https` addresses; your own website, privacy
  statement and terms of use work.
- `version`: raise it each time you upload a changed package.

A minimal `manifest.json`, with placeholders in angle brackets:

```json
{
  "$schema": "https://developer.microsoft.com/en-us/json-schemas/teams/v1.17/MicrosoftTeams.schema.json",
  "manifestVersion": "1.17",
  "version": "1.0.0",
  "id": "<new GUID for the Teams app package>",
  "developer": {
    "name": "<your organization>",
    "websiteUrl": "https://<your website>",
    "privacyUrl": "https://<your privacy statement>",
    "termsOfUseUrl": "https://<your terms of use>"
  },
  "name": { "short": "<bot name>", "full": "<bot name>" },
  "description": {
    "short": "<one line about the bot>",
    "full": "<a few sentences about what people can ask it>"
  },
  "icons": { "color": "color.png", "outline": "outline.png" },
  "accentColor": "#FFFFFF",
  "bots": [
    {
      "botId": "<Application (client) ID of the app registration>",
      "scopes": ["personal"],
      "supportsFiles": false,
      "isNotificationOnly": false
    }
  ],
  "validDomains": ["<host name of this instance>"]
}
```

Zip the three files and upload the zip in one of these places:

- **Teams admin center** → **Teams apps** → **Manage apps** → **Upload new
  app**.
- **Microsoft 365 admin center** → **Settings** → **Integrated apps** →
  **Upload custom apps**.

Either way the app lands in your organization's app catalog. People then
find it in Teams under **Apps** → **Built for your org**, or you deploy it to
them with a Teams app setup policy. In a brand new Microsoft 365 tenant, the
admin center can show that it is setting up your new app management
experience; uploads stay disabled until it finishes, which can take about 30
minutes.

## Troubleshooting

**The bot does not answer at all.** Check, in order:

1. The `teams_bot` switch is on.
2. **Teams app ID**, **Teams tenant ID** and **Teams app type** in
   [Instance settings](/admin/server-config/integrations) match the app
   registration, and `agnes admin teams-secret status` shows an app password.
3. The Azure Bot's messaging endpoint is the one the Teams card shows, and
   Microsoft can reach it from the internet. On a deployment with separate
   replicas, it must reach a replica that runs chat; an API-only replica
   answers that chat is unavailable.
4. {{ brand }} can reach `login.botframework.com`,
   `login.microsoftonline.com` and `smba.trafficmanager.net`.
5. The person writes from the tenant the bot serves. Messages from another
   tenant are ignored.

**"Your Teams account has no display name".** The bot looks up the person's
Teams profile to show their name on the link page. This message means that
lookup returned no name. Check the person's profile in Microsoft Entra, then
ask them to message the bot again.

**The first answer takes several seconds.** The first message of a
conversation starts the chat sandbox. Later answers in the same conversation
come faster.

**The bot ignores a group chat or a channel.** This is by design. The bot
answers only in 1:1 chats, and the Teams app package installs it with the
`personal` scope only.
