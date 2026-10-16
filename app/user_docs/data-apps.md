---
title: Data apps
summary: Host a small web app — a dashboard, a form, an internal tool — next to your data, built with {{ brand }}'s help and shared with the people who need it.
section: Building with Agnes
order: 40
requires: data_apps
---

## What a data app is

A data app is a web application that {{ brand }} hosts for you, right next to
the data: an interactive dashboard, a survey or intake form, a small
internal tool. It lives at its own stable address, sits behind the same
sign-in as the rest of {{ brand }}, and opens only for the people you share
it with.

Use a data app when a one-off answer in chat is not enough — when people
need to come back to something, click through it, filter it or enter data
into it. For a document people read and comment on, an
[artifact](/documentation/artifacts) is usually the simpler choice.

Apps are also listed next to your other resources: open
[Library](/library) to find the apps you own and the ones shared with you.
Opening one's row shows its detail page, where you open the app and, as its
owner, deploy, stop it, read its logs and change who can see it.

## Who can build one

Anyone can **use** an app that has been shared with them. **Building**
(creating, deploying and changing hosted apps) is a separate permission that
your admins grant; admins have it automatically. If {{ brand }} tells you
that you are not allowed to create an app, ask an admin for data-app
authoring access.

## Building an app with {{ brand }}

The easiest way is to ask for it in [chat](/chat). {{ brand }} writes the
code, starts the app and shows you a live preview inside the conversation.

1. **Describe what you want.** Be specific about the data, the audience and
   the interactions:

   > Build a dashboard of weekly active customers by region from our
   > customer activity data, with a date-range filter and a table of the
   > top 20 accounts underneath.

2. **Look at the preview.** {{ brand }} works on a draft copy and opens it
   in a preview pane in the conversation. The first start can take a little while as the app
   installs what it needs.
3. **Ask for changes** in plain language ("make the chart a stacked bar",
   "add a CSV download") until it looks right.
4. **Publish.** When you are happy, tell it to publish — nothing is
   published until you say so. {{ brand }} then moves the draft to the live
   app and asks **who should see it**.

You can come back to the same conversation, or a new one, later and ask for
further changes; the draft-then-publish loop is the same every time.

## Sharing an app

You choose who can open an app: only you, specific groups, or everyone. As
the owner, change it from the app's detail page (reached from its row in
the [Library](/library)), or ask {{ brand }} in chat.

Decide how the app **reads data** before you share it widely:

| Mode | What viewers see |
|---|---|
| **Owner** (default) | Data fetched with *your* access. Sharing the app publishes whatever it shows, even to people who could not query that data themselves. |
| **Viewer** | Each person sees only what they are allowed to see — and never more than you. Available on instances that support it. |

If an app shows data not everyone should see, switch it to **Viewer** before
you share it with a broad group. For the same reason, {{ brand }} may ask
you to confirm before sharing an owner-mode app widely. Changing the mode
restarts the app. A draft inherits its parent app's data identity when it is created and follows later changes to it.

If an admin adds a row-level access rule to a table after an owner-mode app has been shared, the admin is warned and the change is audited, but the app keeps running unchanged until you switch it. A linked app, which {{ brand }} does not run, is flagged too, and what its viewers see depends on the identity the app itself uses to query {{ brand }}.

When the data packages an app is built on carry row-level access rules,
the confirmation names those packages. In owner mode every viewer then sees
the rows *you* are allowed to see, not their own. Choose **Viewer** when the
app is a per-person report ("your team's numbers"). Stay in **Owner** when
the app deliberately shows everyone the same view, such as a comparison of
all teams side by side, because Viewer would quietly show some people fewer
rows than the chart is meant to compare. {{ brand }} only tells you about the
rules; it never switches the mode for you. When you confirm, {{ brand }}
records the confirmation, with the packages it named, in the audit log. An app
that runs outside {{ brand }} has no mode you can switch, so for it the
confirmation only names the packages.

Where BigQuery reads as each person (see
[Connecting your Google account for BigQuery](/documentation/connect-bigquery-account)), a
Viewer app reads BigQuery with the viewer's own Google account. The app never
receives that account's credentials, only the rows: an app's code gets
exactly the rows the person viewing it may read, so publish Viewer apps only
from authors you trust. An admin viewing {{ brand }} as someone else cannot
open such an app's data in that person's name.

## Collecting data: app-owned tables

A form or survey app can save what people submit into its own tables.
Rows are only ever added, never changed or deleted, and every row is
stamped with when it was submitted and by whom. The app's owner (and
admins) can then query the collected rows like any other table — in chat,
or with `agnes query`. Ask {{ brand }} to set this up when you build the app
("save each response to a table").

A table cannot be deleted while it is a member of a data package: the delete
is refused and names the packages you can see. Ask a package manager to remove
the table from those packages first, then delete it.

## Sleeping and waking

An app that nobody has used for a while goes to sleep to free up resources.
The next visit wakes it: you see a short "starting" page, and the app loads
by itself once it is ready, running the version you last published. Keep
anything that must last — such as submitted answers — in app-owned tables
(above), not inside the app itself.

An always-on internal app, or an internal app using pause mode, restarts briefly
about once a year to renew its credentials. A pause-mode app loses its in-memory
state during that restart. A draft, an external-repo app, or an app whose live branch has a commit
that was never deployed must be redeployed within a year or its data access stops. Existing credentials keep working until
they are replaced.

## Linking an app that runs elsewhere

You can also list an app that is hosted somewhere else — a BI report, a
static site, an existing internal tool — so it appears in the Library with a
description and the same sharing controls. {{ brand }} hosts nothing for a
linked app; it only records where it lives and who may find it.

When a connected MCP server lists apps of its own, an admin can catalog all
of them at once on [Linked apps](/admin/linked-apps): choose the server, read
its app list (and, if {{ brand }} guessed the wrong columns, name which ones
carry the app id, URL and name), turn off the apps that should stay out, pick
the groups that get the rest, and publish them to the Library. Reading the
list catalogs the apps but shares nothing; only the groups you grant see
them. Reading again later keeps the apps you turned off turned off.

## Best practices

- **Start from a question, not a layout.** "Which regions are falling
  behind this quarter?" leads to a better app than "a dashboard with four
  charts".
- **Keep it small.** One app, one job. Several focused apps are easier to
  build, share and maintain than one that does everything.
- **Use the organization's definitions.** Ask {{ brand }} to use the
  canonical metric definitions (see
  [Metrics, definitions and the glossary](/documentation/metrics-and-definitions))
  so the app agrees with every other report.
- **Check the numbers in the preview** against a figure you already trust
  before you publish.
- **Think about who sees what** before sharing: owner mode publishes your
  view of the data.
- **Never put passwords or keys in the app.** If an app needs to reach
  another system, ask your admin how that should be done.

## For technical users: CLI

```bash
agnes app list                                  # apps you can see
agnes app show <slug>                           # state, address, what it is built on
agnes app open <slug>                           # print the app's address
agnes app create <slug> "Regional dashboard"    # create a hosted app (needs authoring access)
agnes app deploy <slug>                         # deploy the latest commit
agnes app deploy <slug> --wait                  # ...and wait until the app is serving
agnes app logs <slug>
agnes app stop <slug>
agnes app share <slug> --group Sales            # replaces the whole audience
agnes app share <slug> --private
agnes app set-identity <slug> viewer            # or: owner
agnes app link <slug> "Sales BI report" --url https://bi.example.com/report
agnes app tables list <slug>                    # the app's own tables
```

`agnes app deploy` reports what actually happened. **running** means the app
passed its health check and is serving. **deploying** means it is still
coming up — a first deploy installs and builds, which takes a minute or two —
so add `--wait` to block until it serves. An app that was never deployed
shows **not deployed**. If the app's container exits during
the deploy, the command fails and the app shows the state **error**; read
`agnes app logs <slug>` to see why.

`agnes app share` sets the **complete** list of groups each time, so name
every group that should keep access. A hosted app's code lives in a git
repository {{ brand }} keeps for it; `agnes app git-credential <slug>` gives
you a URL with an embedded push credential valid for 24 hours and limited
to this app's repository. A local agnes MCP server signed in with a personal
access token, and the browser, also return an embedded credential; one minted
by a personal access token is revoked with that token.

Inside the {{ brand }} chat sandbox git goes through a credential-free relay,
so no push credential is handed to the conversation. An MCP client connected
through OAuth (a connector) gets a repository URL without an embedded
credential; a client configured with a personal access token gets the 24-hour
credential instead. Git asks for credentials: the username can be anything,
and the password is your Agnes personal access token, optionally stored in
your git credential helper. You can also run `agnes app git-credential <slug>`
in a terminal. Never paste your token into chat.
