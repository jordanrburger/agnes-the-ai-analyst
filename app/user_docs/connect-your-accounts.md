---
title: Connecting your accounts
summary: Connect your own Gmail, calendar, GitHub and other accounts so {{ brand }} can help you with them, using your own account.
section: Getting started
order: 35
---

[Settings › Connections](/settings/connections) lists the connections your administrator
offers you, such as Gmail, Google Calendar, GitHub, Linear, Slack or Keboola.
When you connect one, {{ brand }} works in that service as you: it sees what
your own account sees there, and nothing more.

## Reports kept ready with your sign-in

A report where each reader sees their own numbers can keep yours ready when you
ask it to (*Keep my numbers ready*, see the Artifacts guide). {{ brand }} then
uses your sign-in each working-day morning to compute them. The list of those
reports is on [Reports kept ready with this sign-in](/me/prepared-numbers), with
**Stop keeping ready** for one and **Stop for all reports**. Disconnecting a connection switches off
every report that uses it and deletes the numbers kept for you.

## Find a connection

Each connection is a card with its logo, its category and a sentence about
what it gives you. Search by name, filter by category, or switch between
**All**, **Connected** and **Needs you**. Cards are sorted by how many people
use them, the most used first; **Display** sorts them by name instead.

**Used by N colleagues** counts the people on this {{ brand }} who have the
connection set up, with a bar comparing it to the others. Names are never
shown. When fewer than three people use a connection, the card says **Be one
of the first to try it** instead of a number, so nobody can be picked out. The
three most used connections carry a **Popular** badge.

A card also says **View only** or **Can make changes**. View only means
{{ brand }} can read but not change anything in that service. Can make changes
means it may also create or update things there when you ask. Both follow
what your administrator enabled.

## Connect

Most connections use your own sign-in: **Connect** on the card sends you to
the service's sign-in page for one click of approval and brings you back.

A connection that needs a pasted token shows **Set up** instead. It opens the
connection's details, where you paste a token you create in that service;
the details list the steps. Your token is encrypted and used only for your
own requests. Admins cannot see it.

Click any card to open its details. They tell you:

- **What {{ brand }} can do** with the connection, based on what your
  administrator enabled, and what it cannot do when the access is view only.
- An example question to try.
- Under **Your connection**, whether you are signed in, with the buttons to
  connect, test or disconnect.
- Under **Technical details**, the sign-in method and the connection's
  internal name.

Once connected, **Try in chat** opens a chat with the example question filled
in, ready for you to send.

Keboola appears as one card, **Keboola projects**, even when your company uses
several Keboola regions. The card says how many projects you have connected,
and its details list each region, so you connect the ones where you have
projects.

### Stripe

Choose **Connect** and sign in to Stripe. On Stripe's consent page, select
the accounts or sandboxes you want to make available and their permissions.
For testing, select only a sandbox. The connection uses your own Stripe
account and the tools your administrator enabled in {{ brand }}.

You can ask about customers, subscriptions, invoices and payments. Some
analytics tools need additional Stripe access. If your administrator offers
a token connection instead, it requires a Stripe **Agent API key**; this is
a separate alternative to signing in with OAuth.

To withdraw Stripe's authorization as well as disconnecting in {{ brand }},
revoke the connection under **OAuth sessions** in your Stripe user settings.

### Intercom

Your administrator must have the connection's callback URL approved by
Intercom before you can sign in. Choose **Intercom (US)** for a US workspace
or **Intercom (EU)** for an EU workspace. These catalog choices connect to
the corresponding regional server. AU workspaces are not supported.

Choose **Connect** and check that the consent page names the application you
expect and returns to your {{ brand }} instance. Intercom then asks you to
authorize its MCP server. The tools can read conversations, contacts,
companies and articles. With write access, they can add internal notes and
create or update articles. Adding a note can reopen a snoozed conversation.

Fin Operator is a separate capability: sending it messages consumes Operator
credits. Its availability depends on your Intercom workspace and permissions.

### Slack

Paste a Slack message link into chat and ask what the message says. You can
also ask to find a message by keywords. A personal Slack connection uses your
account and workspace permissions. If your administrator has enabled
Slack replies, ask {{ brand }} to reply in the thread. Check the destination and
message on the approval card and confirm each reply before {{ brand }} sends it.

If Slack rejects your sign-in, open the Slack connection and reconnect or
replace your token. If Slack says the connection lacks a permission, ask your
administrator to check which Slack permissions the connection has.

## Sign-in states

A connection is in one of three states:

- **Connected:** {{ brand }} can use it. The card carries a green
  **Connected** mark and no button; click it to open its details.
- **Sign in needed:** you have not connected it yet. The card carries no mark;
  its **Connect** or **Set up** button is the way in.
- **Sign-in expired:** your connection expired or was withdrawn. The card is
  marked and listed under **Needs you**; click **Reconnect**.

**Needs you** lists only connections waiting on you, which are those with an
expired sign-in.

## Notes on a card

Two notes can appear on a card. Neither is something you can fix yourself, so
they are not listed under **Needs you**:

- **Setup incomplete:** you are connected, but your administrator has not
  enabled anything {{ brand }} may do with the connection yet. Ask your
  administrator.
- **No longer available to you:** you still have a connection, but it is no
  longer offered to you. You can remove it from its details.

## Disconnect

Open the connection's details. A connection that uses your own sign-in shows
**Disconnect**; a connection with a pasted token shows **Remove**.
{{ brand }} stops using it and deletes it. To withdraw access completely, also
remove it in the service itself, for example in your Google or GitHub account
settings.
