---
title: Connecting your Google account for BigQuery
summary: Connect your own Google account once, so BigQuery shows you exactly what your account may see.
section: Working with data
order: 15
requires: bigquery_passthrough
---

On this instance, {{ brand }} reads some or all BigQuery tables with each
person's own Google account rather than one shared account. For those tables
you see exactly what your Google account may see in BigQuery: the same rows
and the same masked columns. This applies everywhere you use {{ brand }}: the
web chat, the CLI, and any connected AI tool. Your administrator decides which
tables read as you; other tables keep using the shared account.

## Connect your account

If you sign in to {{ brand }} with Google, you are connected automatically:
the Google sign-in screen also asks for access to BigQuery. Leave that box
ticked. If you untick it, you are still signed in, and you can connect later
from [Settings › Connections](/settings/connections).

If you sign in another way, such as your company's single sign-on,
{{ brand }} takes you to Google's consent screen right after you sign in.
Allow access with the Google account that matches your {{ brand }} sign-in;
if your company signs in to Google through the same single sign-on, you are
usually not asked for a password again. If you decline within ten minutes, you
still land where you were going; later, you land on Settings › Connections. Either
way you can connect later.

You need a Google account with the same email address as your {{ brand }}
account; {{ brand }} refuses any other. If you do not have one, ask your
administrator: signing in to {{ brand }} through your company's single
sign-on does not create it.

If you skipped that step, or need to reconnect:

1. Open [Settings › Connections](/settings/connections).
2. Click the **Google (BigQuery)** card, then **Connect Google account** in
   its details.
3. Sign in with the Google account that matches your {{ brand }} sign-in, and
   allow access. Keep the BigQuery box ticked: if Google does not grant
   BigQuery access, nothing is stored and the page asks you to connect again.

Its details then show **Connected** and the account you used. Until you
connect, BigQuery questions are answered with a message that asks you to
connect and gives you a link to do it.

If the card shows **Sign-in expired**, click **Reconnect**. A connection ends when
your organization's Google settings end it or when you remove {{ brand }}'s
access in your Google account. A long query never ends it: {{ brand }}
renews your access while the query runs.

## What changes when BigQuery reads as you

- **Some columns may be protected.** If you ask for every column and one of
  them is protected for you in BigQuery, the answer names that column. Ask
  again without it.
- **Results are not saved on your computer.** Snapshots and downloads of
  BigQuery tables that read as you are not available. Each question runs in BigQuery. Copies
  of BigQuery data already on your computer are removed the next time
  `agnes pull` runs, and it tells you which ones. A snapshot it cannot trace
  to a table is moved to a new folder under
  `user/snapshots/.passthrough-quarantine/` instead. That happens on the
  first pull after BigQuery starts reading as you, again if it stopped and
  started again, and when more tables start reading as you; each time it
  moves only snapshots made since the last move. Nothing there is
  queried or listed. To keep a snapshot that came from another source, move
  its `.parquet` and `.meta.json` files back into `user/snapshots/` and run
  `agnes pull`; to discard them, delete the folder.
- **One source per question.** A single query cannot combine BigQuery tables
  that read as you with other data, or with BigQuery tables that use the
  shared account. Ask about each part on its own.
- **Some conversations cannot read as you.** These cannot read BigQuery with
  your account:
  - a conversation started through an agent's API key;
  - a conversation an automation started, such as a webhook or an artifact
    watch;
  - a Slack channel thread, even one you started: everyone in the channel reads it;
  - a conversation someone else has taken over, joined or been invited to;
  - a conversation with an agent someone else owns and shared with you,
    because its owner can read it, including work that conversation hands to
    one of your own agents.

  Start a new conversation of your own, or ask in a direct message.
- **A conversation that read BigQuery as you becomes private.** From its
  first such answer on, only you can open, continue or share it: an invite
  or a join is refused, an agent's owner cannot read it, an administrator
  viewing {{ brand }} as you neither sees it in your conversation list nor can
  open it, its run history keeps no summary of
  the answer, and it is left out of conversation exports. It can hand work
  only to your own agents: asking someone else's agent from it is refused,
  so start a new conversation for that. Agent memory is the exception: a note your own agent writes from
  the rows can reach the agent's other users, so keep data out of notes on
  agents you share. An administrator can still read the conversation,
  including the rows you were shown, in the admin session viewer, and every
  such read is recorded in the audit log.
- **Name tables the way the catalog lists them.** A question over tables that
  use the shared account must use the table names `agnes catalog` shows, not
  BigQuery paths such as `dataset.table` or `` `project.dataset.table` ``. A
  single column or alias in backticks, such as `` `group` ``, is fine. Write an
  array field as `UNNEST(alias.field)`.
- **Some stored results pause.** A shared artifact's data or a synced table
  built with the shared account from tables that now read as each person is
  not shown until it is rebuilt. A query whose run failed with no earlier
  result shows its own error, such as a timeout, unless that run read tables
  that now read as each person.
- **Big queries are capped.** A query that would scan more than your
  organization's limit is stopped. Narrow it with a date range or a filter.
- **What you saw stays in your history.** Answers in your chats keep the rows
  you were shown, even if your BigQuery access changes later.

## From the command line

```bash
agnes sources status               # connected, expired or not connected
agnes sources connect bigquery     # opens the Google sign-in and waits
agnes sources disconnect bigquery  # removes the connection
```

Disconnecting deletes the stored connection and withdraws it at Google.

## Tips

- For access to a BigQuery table, ask whoever manages BigQuery permissions in
  your organization: on this instance BigQuery decides what you can read.
- If a question about a table you can read in BigQuery is refused, check
  [Settings › Connections](/settings/connections) first. An expired connection is the most
  common cause.
