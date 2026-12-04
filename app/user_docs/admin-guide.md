---
title: "Admin guide: setting up your instance"
summary: The first-day path for an admin, from connecting a data source to checking what your analysts will see.
section: For admins
order: 10
audience: admin
---

This page gives a new admin an overview of the setup work, in the order it
happens. Each step links to the page where you do it. For people, groups
and permissions in depth, see [Admin guide: people, groups and
access](/documentation/admin-access).

## Start at the admin overview

Open the [admin overview](/admin). It shows what needs your attention now,
such as failing syncs, items waiting for review, and the company memory
queues: proposals to review, conflicts, open questions and source gaps. Each
count opens the queue it counts, and **Checks that couldn't run** opens Review
filtered to the proposals whose checks errored. It also has a setup
checklist that tracks the steps below and marks each one done as you go.
The checklist's last step, **Check what they'll see**, is a good way to
confirm the whole chain works. It is done once every earlier step is done and
at least one person who is not an admin can reach a shared package. Gaps such
as a table in no package or a person in no group stay as warnings on their own
steps; they do not keep the checklist open.

The data setup follows one pipeline:

**Connect a source → choose tables → group them into packages → share
packages with groups.**

Anything that stops partway through that chain never reaches anyone. For
example, a table in no package can't be shared, and a package shared with
no group is invisible to analysts.

## 1. Connect a data source

Open [Data sources](/admin/data-sources) and choose **+ Add source**. A
guided flow walks you through four steps: connect, choose tables, bundle
and share. You can stop after any step and come back later. A connection's
name is plain text of at most 200 characters: line breaks, tabs and
invisible formatting characters are refused.

If the button is disabled, the page shows a **Vault key not configured**
notice. Source credentials are stored encrypted, so whoever runs the server
has to set its vault key and restart it before you can add a source.

The flow offers:

| Source | How it works |
|---|---|
| Keboola project | Buckets and tables, as synced copies or live |
| BigQuery | Live queries, no copy |
| Snowflake | Live or materialized, via a SQL warehouse |
| Databricks | Live queries and materialized results, Unity Catalog |
| SharePoint | Documents become Library collections, one per site, library or folder you pick. What to ask IT for, which folders to connect, the read model and the first crawl: [Admin guide: connecting SharePoint](/documentation/admin-sharepoint) |
| Claude Enterprise | Per-person token usage and activity from the Claude Enterprise Analytics API, with a data package where each person sees only their own rows. Setup, the row rule and what the tables hold: [Admin guide: Claude Enterprise usage](/documentation/admin-claude-enterprise-usage) |
| Google Drive | The Google Docs of one shared folder become documents in a Collection, kept current on a schedule. Setup, limits and what is synced: [Admin guide: Google Drive](/documentation/admin-google-drive) |
| Confluence Cloud | Sync pages from one space with a service account or check access for each reader. See [Admin guide: Confluence Cloud](/documentation/admin-confluence). |
| Jira | Real-time updates via webhooks. Site, account, project and refreshed fields in [Instance settings](/admin/server-config), API token and webhook secret in its Jira secrets card |
| CSV and other files | No connector. Upload the file in the [Library](/library) (**Add**, **Upload files**) or from **CSV / files** in **Add data**. A CSV or Excel file becomes a table you can add to a data package |

Each source card on [Data sources](/admin/data-sources) shows the source's
sync status. The **Sync** cell links to the run log. Credentials for data
sources are kept encrypted in [Instance secrets](/admin/datasource-credentials).

The **Source connection** field in the Edit panel of a Keboola table on
[Tables](/admin/tables) says which Keboola project the table is read from. It opens on the
table's own connection; a table registered without one shows **Default Keboola
connection**, the project its sync reads. Pick another connection and save to
move the table to that project on the next sync; pick the default to return to
it. Saving other fields keeps the connection as it is. **Test connection**
checks the connection selected in that window, using the token stored for it;
only the default choice checks the instance-wide token.

The connection of a registered table can be changed outside the page too:
`agnes admin update-table <table> --connection-id <id>` (`--connection-id=`
with no value returns it to the default) and the
`admin_update_table` MCP tool. `agnes admin register-table --connection-id` and
the `connection_id` argument of the `admin_register_table`
MCP tool register a table from a named connection; leave it out for the default.

A failed rebuild of a remote table is shown as an error on [Tables](/admin/tables) and included in the sync run errors and operator alert. This applies to both storage modes. A later successful rebuild clears the table error.

## 2. Register the tables you want

A source can hold thousands of tables. Only the ones you register are
managed and synced, and appear in analysts' catalogs. That keeps sync time,
storage and the catalog under control.

Synced copies are stored as files on the instance's data disk. There is no
per-table or per-source quota: the limit is the free space on that disk. Unless
the `admin_server_resources` switch is turned off, the [admin dashboard](/admin) shows
a **Server resources** card with the data disk (used and free), the size of the
synced copies per source, memory and CPU. The disk is graded the way the
disk guard grades it, against its free-space floor:
the card turns amber when free space is under twice the floor and red when it is
under the floor, and **Data disk almost full** appears under Needs fixing. Ask
whoever runs {{ brand }} to grow the data disk, or unregister tables you no
longer need. `agnes admin resources` prints the same numbers.

You can choose tables in the **+ Add source** flow, or open
[Tables](/admin/tables) to see every registered table. On Tables you can
register more, and set each table's query mode and sync schedule. There are
three kinds of table:

- **Synced copies** (query mode `local` or `materialized`): the server keeps
  a copy on a schedule, and analysts can copy it to their laptops with
  `agnes pull`.
- **Live** (query mode `remote`): every query goes straight to the source
  and nothing is copied. This suits very large tables. On Tables a live
  table reads "Live" in the Sync column, with no sync time, row count or
  size, because nothing is stored. If its last sync failed or was skipped,
  that status shows in place of "Live". A live Keboola table
  is read in full before each query runs, so one with more than the **Largest
  Live Keboola table that can be queried** setting (800,000 rows by default,
  `data_source.keboola.remote_max_rows`, 0 turns it off) is refused with a
  pointer to materialized registration; register such a table as
  materialized with a date window instead.
- **Server only**: a synced table that can be queried but is never copied
  to laptops. A row or column access policy can only be attached to a live
  or server-only table.

A Keboola **Whole table (Storage API export)** (`materialized`) is exported
by Keboola and written to a local parquet file each time it is refreshed, which stays fast for tables of tens of
millions of rows; the Add source flow and the Register panel pick it by
default. **Direct extract
(extension)** (`local`) is for incremental, partitioned and filtered tables; a
plain full refresh there reads the table row by row through the DuckDB Keboola
extension, so registering a large table that way returns a warning. The row
count that triggers it is the `Warn when a large Keboola table is registered as
Direct extract` setting on [Instance settings](/admin/server-config); 0 turns the warning off.

The day settings of an incremental or partitioned table have ranges: the
incremental window from 0 days, the first-sync history from 1 to 36500 days
and the initial-load chunk from 1 day. A value outside them is refused when
you register or edit the table. A value saved before these ranges existed is
kept as it is; if it already made the table's sync fail, the sync keeps
failing until you edit the table.

A partitioned Keboola table keeps its NUMERIC, DECIMAL and NUMBER columns as
floating point, so large values can lose digits. When the `Mark partitioned
Keboola tables whose numbers lose precision` setting on
[Instance settings](/admin/server-config) is on, such a table shows a
**Precision** mark in its sync column, naming the columns. Change the table
to a full refresh or an incremental sync to store them exactly; the mark goes
once the table has synced again.

A table that came from a spreadsheet or CSV uploaded to a collection belongs
to that file. It cannot be unregistered or moved to another source on Tables;
to remove it, delete the file from its collection and the table goes with it.

### Stop a sync that is running

When a sync takes too long or uses too much memory, for example after you
registered a very large table, open [Sync](/admin/sync) and choose **Cancel
sync**, which the page shows while a sync is queued or running. From a
terminal, `agnes admin sync-cancel JOB_ID` cancels that one sync; without a
job id it cancels every queued or running sync. The server notices the cancel within about two minutes with the
default settings; a run that finishes before then is kept. A Keboola extraction
is then stopped; a materialized query, custom connector or table profile that
is already running finishes first, and the rest of the run is skipped. Tables
the run had not reached keep the data of their last finished sync, and the
stopped extraction's temporary database, download folders and half-written
table files are removed (if another sync already holds the extract at that
moment, that sync clears the temporary database instead). One exception: when a sync of every table
on an instance with several Keboola connections is cancelled after the first
connection finished, the tables of the later connections are missing from the
catalog until the next sync brings them back, as after a sync that timed out.

The server starts a new sync on a fixed interval (every 15 minutes by default),
so the same tables will most likely sync again on the next run. To keep a table from syncing, set its sync
schedule to manual on [Tables](/admin/tables). A custom connector mounted on the
server is the exception: it runs whenever any table in the `local` query mode
is due, so stop it in its own configuration. Switching a large table to the
`materialized` query mode with a narrower query makes each sync smaller, but
it still runs on its own schedule.

### Retire a table that another one replaces

When a table is replaced by a new one, retire the old table instead of
unregistering it. Unregistering removes the table, so people who still ask
for it are told it does not exist, with no hint of where the data went. A
retired table stays registered, and every read of it (a query, describe,
sample, snapshot, download, its catalog page, an agent's tools) answers:

> Table 'user' was retired; use 'user_v2' instead. Admin note: moved to the new CRM feed.

The successor is named only to people who can read it. Everyone else is told
the table was retired and can no longer be read, plus your note, so the
refusal never names a successor they cannot see. The refusal comes before
the "not in your stack" check and is the same for everyone who asks for the
table, including people who never had access to it: it tells them the table
exists and was retired, and shows them your note, so keep the note free of
anything sensitive.
Admins keep reading a retired table, so you can compare it with its
successor before you unregister it.

The catalog hides a retired table from everyone but admins, who see it
labelled retired; its successor shows which table it replaces.

To retire a table, open it on [Tables](/admin/tables), turn on **Retired**
in the Retirement section, name the table that replaces it and add a short
note. Turn **Retired** off to restore the table as it was. Retiring needs the
**Retired tables** setting (Settings, Data sources) and a Postgres-backed
instance.

From the CLI (technical):

```bash
agnes admin update-table user --retire --replaced-by user_v2 --retired-note "moved to the new CRM feed"
agnes admin update-table user --unretire
```

## 3. Group tables into data packages

A data package is the thing people receive. You share packages, not
individual tables. Open [Data packages](/admin/data-packages) and choose **New** → **New
package** to create one, then add tables to it and describe it. The page lists
data packages and memory domains together, grouped by kind; **Display** can
group them by sharing instead, and search and **Filter** cover both.

Build packages around a job or a team, for example "Sales pipeline" or
"Finance close". Don't build one package per source. A clear name and
description matter, because analysts see them in their
[Library](/library).

A table that a data app collects (named `app_<app>_<table>`) can be added to a
package like any other table, and shows as **Server only**: members query it on
the server and `agnes pull` does not copy it. The app writes the table, so check
the package again after the app's owner changes the app's tables.

### Quality reports from your own tool (technical)

If you measure package quality with a tool of your own (dbt tests, a data
catalog's score, a script), it can show its result on each package page. The
tool sends one `quality-report/v1` JSON document per package to
`PUT /api/admin/data-packages/{id}/quality-report` with an admin token, or
`agnes admin data-package quality-report-set <package> --file report.json`.
{{ brand }} stores the newest document (one measured earlier than the stored
one is refused) and shows it; it never computes or changes a score. Every
label and sentence comes from your tool and is shown as plain text, links only
when they start with `https://`, and table entries count only for tables that
are in the package. `agnes admin data-package quality-report-delete <package>`
removes a report. Readers see reports only while **Quality reports on data
packages** is on in [Instance settings](/admin/server-config) (off by
default): you can send reports first, check what was stored with
`GET /api/admin/data-packages/{id}` (its `quality_report`), and turn the
setting on when you are ready. The document's fields are listed in the
[API reference](/documentation/api); a component's `share` is a percentage
from 0 to 100 (`60` means 60%), and a value outside that range is refused. Reports are stored in Postgres, so on an
instance on the DuckDB app-state backend sending or removing a report answers
501 and package details carry no report.

### Recipes

A recipe is a ready-made, multi-table SQL query that analysts copy or adapt
in chat. To fix or retire one, open it from the [Library](/library) and
choose **⋯** → **Edit or delete recipe**. There you can change its title,
description, status and SQL, or delete it. A recipe set to any status other
than **Published** is visible to admins only.

## 4. Share packages with groups

On each package, choose which groups get it and how:

- **Optional**: the package appears in members' [Library](/library) and
  they add it themselves.
- **Automatic**: the package lands in members' workspaces on their next
  sync.

With the default settings, members can query the package as soon as you
share it either way; the choice only decides whether a copy is always kept on
their laptop. (An instance that has turned automatic stack membership off is
different — see [Required or available](/documentation/admin-access#required-or-available-automatic-and-optional).) See
[Admin guide: people, groups and access](/documentation/admin-access) for
groups, grants and the **Simulate a person** check.

## 5. Get your people in

If sign-in through your identity provider (Google, Microsoft or Okta) is set
up, an account is created the first time each person signs in. To add someone
yourself, open [People](/admin/users) and choose **+ Invite person**. You
enter their email and optionally send an invitation link, choose
**Continue**, then pick their groups and choose **Invite person**. When there
are more than a handful of groups, a search box above the list narrows it by
group name or description.

The invitation depends on how that person signs in. It links straight to
sign-in, with no password to set, when SSO applies to their address, when Google
or Microsoft sign-in is on and their domain is on the instance's allowed list,
or when password sign-in is off. Otherwise, it asks them to set a password.

When the instance has a list of sign-in domains and the address is outside it,
[People](/admin/users) asks you to confirm before the account is created, and
says how that person will be able to sign in. Only an admin signed in to the web
confirms it: `agnes admin add-user`, a personal access token and an agent
acting for you are refused and pointed here, so nobody outside your
organization gets an account without a person deciding it. Activating a
deactivated account outside those domains works the same way: you do it on
People, and `agnes admin activate` is refused. An instance with no sign-in
domains set asks for no confirmation.

People on those domains who have no password cannot give themselves one: **First
Time? Sign Up** takes them to sign-in, and **Forgot Password?** sends them no link.
Anyone who already has a password keeps it. If Google or Microsoft refuses someone
who should get in, and password sign-in is on, choose **Send reset link** on
[People](/admin/users) so they can set a password. That is not available for an
account managed through Google groups or an address that SSO applies to, so fix
their access at the identity provider instead. A reset link you sent before this
change has to be sent again.

A reset link you send stays valid for 24 hours or until it is used, and it
cancels any earlier reset or sign-in link for that person. On an
instance that keeps its state in Postgres, a reset someone asks for with
**Forgot Password?** sends a link of its own and does not cancel yours; the
first of the two links the person uses sets the password and cancels the other.

Every account joins the **Everyone** group automatically. Everything else
reaches a person only through the groups they belong to.

Who reports to whom and which unit each person is in come from the directory,
an import an admin loads from the HR system and refreshes by hand. It describes
the organization and grants nothing. How to import it, check it and keep it
current: [Admin guide: the directory](/documentation/admin-directory).

### When a person's email changes

A person's address can change (a rename, a move to another identity provider).
These tools keep their chats, files, tokens and access with them. Both need
an instance on Postgres. Run them from the CLI as an admin.

1. **No account under the new address yet.** Before the person's first
   sign-in under the new address, run
   `agnes admin change-email <old address> <new address>`. Everything stored
   under the old address follows, and the first sign-in attaches to the
   original account. `--dry-run` shows what would move and changes nothing.
   The new address must be a plain address (no spaces or control
   characters, exactly one `@`, a domain with a dot); otherwise the rename
   is refused with `invalid_email`. It is also refused with
   `workdir_collision` when another account's address maps to the same chat
   workspace folder, for example `a+b@example.com` and `a_b@example.com`.
2. **An account under the new address already exists** (the person signed in
   before you renamed them). Run
   `agnes admin merge-accounts <duplicate> --into <original> --keep-email merged --dry-run`,
   read the report, then run it again without `--dry-run`. `merged` is the
   usual choice: the surviving account ends with the duplicate's address,
   which is the new one. `survivor` keeps the original's address.

If your identity provider creates a new user for the person instead of
renaming them, run `change-email` with `--relink`. It also removes the
account's linked sign-in identity, its group-sync links and its SharePoint
membership snapshot, so the next sign-in links the new one.

With single sign-on, an account follows the address its identity provider
asserts at sign-in only when nothing is stored under that address yet and the
instance offers no Google, Microsoft or Keboola sign-in (those find the
account by email, so renaming it would split the person in two; the audit log
then records `other_email_sign_in` and you run `change-email` yourself). When
chats, uploads, access lists, workflow people or connection owners already
name it, the account keeps its email and the audit log records
`sso.identity.email_drift` with `address_has_references`; run `change-email`
with `--dry-run` to see what the account would take over, then run it
without `--dry-run` if that is what you want.

What to know before you run them:

- **A merge cannot be undone.** The merged account stays deactivated and
  cannot be reactivated.
- **Running conversations stop.** A rename or a merge stops the person's
  running conversations; the conversations themselves are kept.
- **Brain Score people.** Where the duplicate is a person a Brain Score set
  asks as, the merge takes them out of that set
  (`brain_score_people_archived`): their expected answers were written for
  the duplicate's access, so they do not move. Add the original to the set
  again and write its expected answers.
- **If moving the files fails.** The rename is saved first and the
  person's folders move right after it. When the move fails, the account
  already has the new address and the unfinished move is recorded: the
  person's next sign-in finishes it, or run the same
  `agnes admin change-email <user id> <new address>` again, which then only
  moves the files and says so. Use the account id, because the old address
  no longer finds the account.
- **Computers.** The person's computers mount the renamed workspace folder
  from their next start. A computer that is running keeps the folder it had
  until it stops.
- **Tokens after a merge.** Unless the duplicate was already deactivated
  (see below), the duplicate's personal access tokens, the tokens of its
  agents that moved to the original, and its connected MCP clients keep
  working, as the original account. The duplicate's web
  sessions end, and so do short-lived tokens tied to one of them, such as
  the token of a chat that was running. Every chat, agent and channel
  token issued before the merge to a session of either account
  stops working, the original's own included; the next turn gets a new one. An agent that stayed with the
  duplicate (the report counts it as kept, for example because the original
  already has an agent with the same slug) stays with the deactivated
  account, and its tokens stop working. An MCP access token issued before
  the duplicate's sessions were last ended (a sign-out, a password change or
  reset, or an admin revoking its sessions) is revoked by the merge, so the
  merge does not bring it back; the report counts these in
  `oauth_tokens_revoked`, and the client gets a new one by refreshing.
  To stop one of these after the merge, revoke the credential itself, not
  the original's sessions: a moved personal access token or agent token is
  revoked on its own token row. A moved MCP client keeps working until its
  grant is revoked, which only the client does when you disconnect it there:
  revoking the original's sessions stops it on the REST API but not on the
  streamable MCP transport, and its refresh token can get a new access token.
- **Two personal assistants become one** while the `chief_of_staff` switch
  is on; with it off a merge leaves both assistants as they were. Each
  account's default agent is its personal assistant. When only the duplicate
  has one, it moves to the original whole. When both have one, the
  duplicate's is merged into the original's, and so is an older separate
  personal agent or artifact assistant still bound to either account: their
  conversations, notes, schedules and runs, standing instructions, priorities,
  artifact follows and saved credentials move over, their agent keys are
  revoked, their webhooks are turned off, their open tasks that clash are
  cancelled and they are retired. The ids and slugs of the original's retired
  assistants keep reaching its assistant. The original keeps its About
  section; the duplicate's is kept as a standing instruction. The report names
  the assistant kept (`assistant_kept`) and the ones retired
  (`assistants_retired`) and counts what moved (`assistant_merged`); the dry
  run shows all of it without changing anything.
- **A duplicate that was already deactivated.** A merge never brings back
  what deactivating it ended:
  - It revokes all of the duplicate's tokens (personal access and agent
    tokens, MCP access and refresh tokens, unused setup tokens), counted in
    `deactivated_credentials_revoked`.
  - Its phone numbers are released, not carried over: the merge removes
    each number from the deactivated account (`phone_numbers_released`), so
    a call from it is not recognised as the original, and the person can
    verify the number again on the original. Its phone PIN (locked) and
    pending phone enrolments (expired) stay on the deactivated account.
  - Its rights stay on the deactivated account, so the original gains none
    of them, Admin included: its group memberships; shares of artifacts and
    data apps; chat channel memberships and invitations; workflow approvals
    and tasks assigned to it; workflow deputy roles; the issues it takes part in;
    spending mandates it may spend under or funds; wallet allowances; metric
    ownership; the owned groups it owns, which stay owned by the deactivated
    account; and the places that name its address (other owners' agent
    exchange allow-lists, person bindings in other owners' workflows, source
    connections it owns by address), which keep its placeholder address
    instead of the original's; bindings in its own workflows, which move to
    the original paused, follow the original. Deactivating an account
    already cancels its pending offers to hand an artifact to it or from it;
    the merge cancels any that are still pending. Its own connections to outside
    systems (data-source sign-ins, MCP source tokens and secrets, and its
    computers with the site logins stored on them) stay too; the person
    connects them again on the original. The report and the
    dry run list all of these by type and id (`access_kept`); give the
    original any of them deliberately. Rights kept outside {{ brand }}'s
    database and keyed by the address follow the address by design: with
    `--keep-email merged`, row-level policies that compare the caller's email
    (`eq_caller_email`) and the identity provider's group sync apply to the
    original. Where Admin or another group is synced from your identity
    provider, the original's next sign-in can add synced memberships back: a
    merge does not change group membership at the identity provider.
  - Its agents move to the original but are paused (`agents_paused`); an
    admin or the person resumes them. Its default agent cannot be paused, so
    its schedules and inbound triggers are switched off
    (`default_agent_disabled`) before it moves or merges like any
    duplicate's personal assistant (see below). The same happens to a
    separate assistant still bound to it, and the signing secrets of both
    agents' inbound triggers are revoked, so earlier senders are refused
    until the owner rotates the secret.
  - Its workflows move paused (`workflows_paused`); the person resumes them
    as their owner. Copies of agents that a workflow uses are not paused:
    they run only through their workflow, which is paused.
  - Hosted data apps have no pause, so their scheduled jobs run again as the
    original. Stop the duplicate's apps (`agnes app stop <slug>`) before the
    merge if they should not run.
- **Groups the duplicate brings.** For a duplicate that is still active,
  its group memberships move to the original. The dry run and the report
  list the groups the original gains (`groups_brought`) and mark the
  privileged ones (Admin, Super admin, and groups that grant transcript or
  audit log access); check them before you merge. Owned groups the
  duplicate owns pass to the original, which then manages their members;
  the dry run and the report list them (`owned_groups_brought`).
- **Links to outside identities move to the original, by design**, also
  when the duplicate was deactivated. Its single sign-on identity and its
  Telegram and Teams links move; when both accounts have one, the more
  recently used one ends up on the original. Its Slack link moves unless the
  original already has one. Its Google Chat match stays with the duplicate;
  Google Chat looks the original up again before its next message. Check
  `identity_swaps` and `user_fields` in the dry run before you merge.
- **Reading the merge report.** Per column, the merge report counts the rows
  moved and the rows that stayed on the duplicate: `kept` when the original
  already has an equal row (in a merge the original's wins), `invalid`
  (`kept_invalid`) when moving the row would break a check, foreign key or
  not-null rule. Nothing is deleted, apart from the released phone numbers
  of a duplicate that was already deactivated. The merge report's
  `duration_ms` says how long each phase took (`database`, `files`); a merge
  dry run reports the database phase too, so it times the merge before you
  run it.
- **Workflows.** A workflow that names the person (a bound person or a
  consent) waits until its owner saves it again.
- **Finishing a merge.** When the report says the files step ended
  `partial` (a file could not be moved, or the outcome could not be
  recorded: `merge_record: error:<type>`), repeat the merge with the user ids
  the CLI prints, not the addresses: they changed in the merge. The repeat
  prints the original merge's counts, labelled as such, and the files this
  run moved. If the
  original account was itself merged into a third one since, repeat it into
  that account: the refusal (`account_merged`) names it.
- **Row-level policies.** A policy that compares the caller's email
  (`eq_caller_email`) sees the new address after a rename, so the person
  sees rows that carry the new address and stops seeing rows that carry the
  old one.
- **Single sign-on follows by itself.** With the switch on, an account linked
  to an identity provider takes the email that provider asserts at the next
  sign-in. When another account already holds that address, the account keeps
  its email and the audit log records why; merge the other account into it.
  The identity provider is trusted: when a linked identity starts asserting
  an address that no account holds yet (from an allowed domain), the account
  takes it, and the person who really owns that address is later refused
  with `sso_identity_conflict` at their first sign-in. If that happens,
  correct the address at the identity provider and rename the account back
  (`agnes admin change-email`); do not unlink its identity, or the owner's
  next sign-in would attach to that account by email. Renaming back moves
  everything stored under the contested address to the old one, including
  anything created under it in the meantime.

## 6. Add metrics and definitions

Analysts and the agent look up canonical metric definitions before they
compute anything, so this step pays off quickly.

- **Semantic sources.** Open [Semantic sources](/admin/semantic-sources)
  to register where your semantic model comes from: a git repository, a
  pasted document, or a data-source connection's own native models. Each
  source syncs on its own schedule. A model imported from a source is
  read-only in {{ brand }}; change it at the source. When a sync meets a
  document that fails validation, it prunes nothing: the stored models and
  their data package links and grants stay as they were, the sync result
  and `agnes admin semantic source sync` say "nothing pruned" with the
  reason, and every admin gets a Needs you item in the Inbox that resolves
  itself after the next sync without problems. A model you removed at the
  source stays until then. For a private git
  repository, paste an access token in the **Access token** field of the
  form, or use **Set token** on the source's row later. {{ brand }} keeps it
  encrypted, never shows it again, and uses it for that source's clones;
  **Remove token** deletes it. This needs the setting "Store semantic source
  git tokens in the vault" to be on. Changing the repository's host or
  deleting the source removes the token.
- **Choosing what a source syncs.** When you add a source, **Preview models**
  lists the models it would import without importing anything; **Edit** on a
  source's row shows the same list for a source you already have. Untick a
  model to stop syncing it, or open **Choose what to keep** to leave out
  tables, columns, metrics, relationships or glossary terms of a model you
  keep. Leaving out a table also leaves out the relationships that join it and
  the metrics that read it, and the list shows them. Turn off **Also sync
  models added upstream later** to sync only the models you ticked. What you
  leave out is removed on the next sync and stays out, and the sync result
  names the models it left out. The same form sets how often the scheduled
  sync runs: every hour, every 6 hours (the default), every 12 hours, every
  day, every week, or only when you click **Sync now** (then signing in with
  Keboola does not sync it either). Leaving out every table of a model leaves
  out the model. From the command line:
  `agnes admin semantic source preview <id>` and `agnes admin semantic source
  update <id> --exclude <model> --exclude-object <model>:dataset:<table>
  --interval 24`.
- **Semantic layer health.** [Semantic layer](/admin/semantic-layer) shows
  how complete and healthy the definitions are, for example which sources
  are still missing metrics or a glossary, and whether any sync failed. Tables
  the auto-draft sweep cannot read are covered in [Admin guide: tables the
  auto-draft sweep cannot read](/documentation/admin-semantic-drafter).
- **What analysts see.** [Semantic layer](/semantic-layer) is the page
  everyone uses to read metrics, glossary terms and models.

### Importing metric definitions from YAML (technical)

To load a directory of metric YAML files, use the admin CLI:

```
agnes admin metrics import path/to/metrics/ --dry-run
agnes admin metrics import path/to/metrics/
```

The importer reads `<directory>/<category>/<name>.yml`, one level deep. A
metric with no `category:` of its own takes its directory name. Files in any
other place, such as a top-level `metrics.yml` or a deeper folder, are not
read, and the command lists each one as skipped.

Adding definitions never removes any on its own. If the directory is your
source of truth, `--prune` removes metrics this importer wrote before that
the directory no longer contains. Metrics authored elsewhere are never
touched. Always run `--dry-run` first. `--source-ref <label>` keeps two
directories from pruning each other's metrics.

By default the command goes through the API of the instance you are logged
in to (`agnes auth login`), so it works from your own machine. On the
server host, `--scope local` writes straight into the instance's database
instead. `--scope server` forces the API, and the default `--scope auto`
uses the API whenever a server and token are configured. The same import is
available to the API as `POST /api/admin/metrics/import` with
`mode=directory`.

### Owners and approval (technical)

To mark a metric as verified, give it an owner and approve it under an explicit
contract. Approval needs the Postgres app-state backend.

```
agnes admin metrics owner revenue/mrr owner@example.com
agnes admin metrics approval-preview revenue/mrr
agnes admin metrics approve revenue/mrr --contract contract.json --max-age 86400 --expected-hash <hash>
agnes admin metrics revoke revenue/mrr --reason "definition under review"
```

Only admins assign owners. The owner or an admin can preview, approve and revoke.
`approval-preview` prints a contract prefilled from the metric (its table, its
aggregate expression, its filters as required predicates, its time column and
dimensions) and the hash to pass as `--expected-hash` (the metric-only hash,
`metric_definition_hash` in JSON, which stays valid after you edit the contract). The prefilled predicates
come from the metric's filters, which can omit conditions that the metric's
canonical SQL applies, so compare them with the SQL it prints before approving.
The contract is a JSON file with `table`, `aggregate`, `required_predicates`,
`time_column`, `dimensions` and `grains` (`day`, `week`, `month`; `timezone` is
`UTC`). A definition change after approval lapses it until it is approved again;
an owner may also be removed with `agnes admin metrics owner <id> --remove`.

## 7. Skills, plugins and tools

- [Marketplaces](/admin/marketplaces): register the git repositories of
  Claude Code plugins and skills that the instance ingests. They sync
  nightly, and you can sync one on demand. Grant plugins to groups from
  [Access](/admin/access). A private repository needs an access token: use
  one owned by a shared or bot account rather than a person, read-only on
  that one repository, and record its expiry in the token form (or with
  `agnes admin marketplace set-token <slug> --expires-at YYYY-MM-DD`). The
  Token column then shows who set it and counts down to the expiry, turns
  amber seven days before and red once it has passed, and a sync the host
  rejects says which token to check instead of a bare git error.
  A repository that keeps a separate manifest for Agnes in a folder can be
  read from that folder with `agnes admin marketplace set-manifest-dir <slug>
  <folder>` once the `marketplace_manifest_dir` switch is on; plugin sources
  in it resolve from that folder, as Claude Code resolves them. Pin such a
  marketplace to a release tag.
  A chat copies the plugin files of the person's stack into its session when
  it starts. It does not start if one file is over 16 MiB, the files total
  over 128 MiB, or there are over 10,000 files and folders. A plugin that
  ships a large data file needs higher limits: raise **Largest plugin file in
  a chat** and **Largest plugin content in a chat** (`chat.marketplace_delivery`
  in [Instance settings](/admin/server-config)). Both size limits must fit the
  plugin. A stack with more files and folders needs a higher **Most plugin
  files in a chat**. A save applies to the next chat that starts, without a
  restart.
  When chat runs on the Copilot engine (`chat.harness: copilot`), a plugin
  contributes its skills, its slash commands, its agents, its MCP servers and
  its `PreToolUse`, `PostToolUse`, `PostToolUseFailure`, `UserPromptSubmit`
  and `SessionStart` hooks. {{ brand }} runs those hooks itself, before its
  approval check, so a hook can block a tool call or add context but never
  approve a call that needs the approval card. Its hooks for other events
  (such as `Stop` or `Notification`) are not loaded, and the server log names
  each plugin that ships them when its files are copied into a chat.
- [MCP sources](/admin/mcp-sources): offer external MCP servers and their
  tools to people. **+ Connect an MCP server** opens a builder: describe the
  server in the conversation on the left and it fills in the configuration on
  the right, which you can also edit by hand — **Connection**,
  **Authentication**, **Tools** and **Access**. Name a service from the
  catalog ("connect Notion") or paste its address and the builder fills in the
  transport, address, sign-in method and name from the catalog without asking.
  A service that signs each person in needs no check: choose the groups under
  **Access** (everyone when none) and register it, and people connect
  themselves. **Check connection** reads the
  tools the server offers; read-only tools arrive on, tools that write or are
  not marked arrive off. Groups you add get the read-only tools you turned on;
  tools that write stay admin-only until you allow them per tool on the source
  page. **Register** saves the source and opens its page, or its sign-in page
  for a service that signs people in through OAuth. A service that signs each person in through
  OAuth needs the instance's public URL first: set `public_url` under
  **Server** in [Instance settings](/admin/server-config).
  A server added by URL that signs people in through OAuth is registered
  without a connection check, because it answers only to a signed-in account.
  It is shared with **Everyone** as soon as it is registered: every person on
  the instance, whatever groups they are in, sees it under Settings › Connections,
  can sign in with their own account, and gets its tools as they are added,
  except tools that change data, which stay off until you allow them. Service
  accounts are not included in Everyone. Pick groups before saving to share it
  with those groups instead, or change them later on its edit page. **Register and sign in**
  (or **Save and sign in** when editing) registers its OAuth client and takes
  you to the service's sign-in page. When you come back, Agnes lists its
  tools and gives them to those groups; tools that change data stay off until
  you allow them per tool on the source page. If the client cannot be
  registered automatically, you land on the source page to enter it by hand.
  Google's own MCP servers (Gmail, Google Calendar, Google Chat, Google
  Drive, Google Docs and Google Sheets) cannot register a client
  automatically and accept only a Google OAuth client marked **Use this
  client for an AI-powered agent**, so you enter one by hand, with the
  endpoints and the scopes the server publishes filled in. In Google Cloud,
  create a Web application client with that option on, separate from the
  client people sign in to Agnes with, add the redirect URL shown in the form
  to it, and enable the service's MCP API in the same project. One such
  client can serve all of your Google MCP sources. A source that still uses
  the instance's Google sign-in app says so on its page; enter a separate
  client there with **Enter manually instead**, and people connect again.
  **Connect an MCP server** also opens a catalog of known servers. Pick one
  and press **Connect**: Agnes adds the source (asking first for any value
  its address needs, such as an account name, and for a token if it uses one),
  then **Enable** asks who gets it. The groups start as **Everyone** and
  **Allow write tools** starts off, so people get the tools that only read.
  When you press **Enable**, a server that uses a shared token or none is
  read for its tools right away and the result says how many were found. A
  server that signs each person in with OAuth says "Enabled for <groups>":
  people connect from **My connections** with their own account, and its
  tools appear when the first person signs in. Tools that change data are
  included only if you turned on **Allow write tools**. To tune single tools,
  open the source from the last step. The source's page shows **Member
  Access**, the groups it is enabled for and whether writes are allowed, with
  **Edit** to change them. From the command line, `agnes admin mcp source
  member-access set <source> --group <group id>` (or `--group everyone`)
  does the same, with `--allow-writes` for tools that change data.

  Some catalog servers have an address that differs for each customer:
  Salesforce (your My Domain, in a production or a developer org), Snowflake
  (account, database, schema and server name) and Databricks on AWS (your
  workspace). Their catalog card asks for those parts instead of a fixed
  address, and each part must be a single name: no `https://`, slash, `?`, `#`,
  `@` or spaces, and for a host part no dots. A source created this way shows
  the catalog's name and logo like any other. Salesforce and Snowflake do not
  register an OAuth client automatically: create the client in your own
  Salesforce org (an External Client App) or Snowflake account (a security
  integration) and enter it on the source page.

  When a chat needs a service whose source takes a personal token, its card
  asks the person for one. If you are an admin and the service can sign
  people in with their own account (OAuth), the card also tells you so, with
  **Set up sign-in**. The button opens the source to change, or another
  source at the same address that already signs in with OAuth but still
  needs its **Member Access**. People who are not admins, and admins who
  paused Admin mode, don't see this. Changing a source to sign people in
  with OAuth removes any credential an agent had of its own for it: from
  then on each agent uses its owner's sign-in, so the owner connects once
  under Settings › Connections. Changing a source's URL, or changing it
  from OAuth back to a token, also removes agents' own credentials for it,
  like every other stored credential: the agent's owner sets a new one.

  Each source shows its **Last check** on [MCP sources](/admin/mcp-sources),
  on its own page and in `agnes admin mcp source list` / `show`: whether the
  latest real call to it got through, how long ago that was, and the last
  error (connect, handshake, call or response, with its class, HTTP status
  and a short message with credentials removed). It is a record of the last
  call, not a live health check, so the age is always shown; **Test
  connection** (`agnes admin mcp source test`) makes a fresh one, and says
  "not checked" when the URL policy, a disabled source, a missing sign-in or
  your own sign-in that could not be read just then (try again in a moment)
  stopped it before it dialed. A failure on one person's own sign-in or on an
  agent's own credential does not count against the source. Changing the
  URL, the credential or the OAuth client starts the record afresh. The same
  page names who created the source: the admin who added it or enabled chat
  tools, or the agent that bought it and the person whose wallet paid. When a
  call fails, the agent is told that the connection to that source in Agnes
  failed, not the service behind it. The last check needs Postgres; on an
  instance still on the older storage it reads **Unavailable**.
  An MCP server can send **instructions** when Agnes connects to it, for
  example "ask which deal this chat is about before calling anything else".
  With **MCP Source instructions** turned on in
  [Instance settings](/admin/server-config), Agnes keeps the latest text each
  source sends and shows it in the **Instructions** section of the source's
  page (run **Test connection** to read it the first time). Nothing reaches the
  model until you **Approve** that exact text. From then on the model gets it,
  marked as coming from that source and applying only to its tools, wherever
  the person or agent can use the source's tools: Claude Desktop, Claude Code
  or claude.ai connected to Agnes, web chat and agent runs. A Per-user MCP
  Source's text is whatever its server sent to the last person who connected,
  so read it before approving. When the source starts sending different text,
  the page marks what changed and the earlier approved text stays in use until
  you approve the new one; **Stop delivering** withdraws it. Pointing the
  source at another server drops its instructions, approval included. Agnes keeps the
  first 4000 characters of each source's text. A client reads the instructions
  when it connects, so people see a change after they reconnect or start a new
  chat. From the command line: `agnes admin mcp source instructions
  show|approve|revoke <source>`. Needs Postgres.
  From the command line, `agnes admin mcp source add <name>` takes a name of
  letters, digits and underscores that does not start with a digit, at most
  64 characters (`crm_internal`, not `crm-internal`). With **Display names
  for MCP sources** turned on in [Instance settings](/admin/server-config), a
  source also has a **display name** people see, such as `Keboola CRM`:
  adding a source asks only for that name and makes the technical name from it
  (`keboola_crm`, or `keboola_crm_2` when taken), and `agnes admin mcp source
  add --display-name "Keboola CRM"` does the same. The technical name names the
  source's tables and tools and stays as it is when you rename the source
  under **Advanced settings**, which, while closed, shows the source's
  transport, endpoint URL or command, and whether it is enabled. To register one tool
  by hand, `agnes admin mcp tool register` takes the tool's argument schema
  with `--input-schema`, as JSON or `@file.json`; without it the tool is
  offered with no arguments. The schema must be a JSON object whose
  `properties` describe each argument and whose `required` lists only names
  from `properties`; argument names may not start with `__`.
  A tool's `--rate-limit-pm` is calls per minute per person, 0 for no limit;
  a negative value is refused.
  To change a registered tool without registering it again,
  `agnes admin mcp tool update <tool_id>` takes `--mutating` or
  `--no-mutating`, `--read-only` or `--no-read-only`, `--enabled` or `--disabled`,
  `--description` or `--description-file`, and
  `--input-schema`; only the fields you pass change, so the tool's grants and
  its stored schema stay as they are. The change is audited with the names of
  the fields that changed. A workflow reads with a tool only once you mark it
  `--no-mutating` or `--read-only` here, or on the source's page in
  [MCP sources](/admin/mcp-sources): the **Access** column of **Registered
  tools for this source** shows each passthrough tool as **Writes**,
  **Read-only** (registered as read-only, usually from its server's own hint,
  and not confirmed by an admin) or
  **Marked read-only**, and **Mark read-only** and
  **Remove read-only mark** in the tool's ⋯ menu set and take back your mark,
  with Undo in the confirmation. The read-only flag a tool gets when it is registered
  comes from the connected server and does not count. `--no-read-only` takes
  your mark back without making the tool mutating, so it stays available to
  everyone it is granted to. Chat on the `claude-code` and `copilot` harnesses
  then asks for an approval again unless something else already allows the
  call, and a workflow can no longer read with the tool: a workflow that was
  activated while the tool was marked stops until you mark the tool again.
  A tool that can
  change data cannot be marked read-only. `agnes admin mcp tool list` shows
  the mark in its `READ_ONLY` column. The mark needs the Postgres app-state
  backend; on the legacy DuckDB backend the source's page says so and offers
  no mark actions.
  A tool that returns a very large result can fill a chat's context. In
  [Instance settings](/admin/server-config), switch on **Shorten oversized MCP
  tool results** and set **Largest MCP tool result** (default 100,000
  characters, at least 1,000). A bigger result from a connected MCP source is
  then shortened before the chat model sees it, and a note says so: a list
  keeps whole items with a count, any other text is cut. It is off until you
  switch it on, and a change applies to the next tool call.
  A tool can also return an image, such as a dashboard view rendered as a
  picture. Switch on **Images from MCP tools** in
  [Instance settings](/admin/server-config) and the image reaches the agent
  as an image. Agnes checks each one first: PNG, JPEG, GIF or WebP, not
  animated, and within the image limits in the same group (default 3.5 MB an
  image, 7 MB and 4 images a result, 8,000 pixels a side). An image that
  fails a check is withheld, never cut, and a one-line note in the tool
  result says what was returned and what was withheld. Images from a tool
  that masks personal fields, and from a call that failed, are always
  withheld, because an image cannot be masked.
- [Prompts](/admin/prompts): the managed prompts, and the template
  repository every chat and analyst workspace starts from. Its
  **Repository** tab links a Git repository (HTTPS URL, optional branch,
  auto-sync schedule and access token), and then shows **Sync now**,
  **Download zip**, **Edit** and **Delete**. A sync reports the commit and
  file count and checks that the template renders; when that check fails,
  the result lists the errors, and analysts may get a broken workspace until
  you fix the repository and sync again. The same tab binds an agent's system
  prompt to a file in the repository, so the prompt follows that file on
  every sync.
- [Submissions](/admin/store/submissions): the skills, plugins and agent
  templates people upload to the store, with their review state. One search
  box finds a submission by its name, version or submitter's email; every
  word you type must match. **Filter** narrows the list by status and type,
  where you can pick several of each, and by one submitter. The search and
  filters stay in the page address, so a reload or a shared link keeps them.
  Open a submission to read its review findings, override a blocked review,
  rescan it or download its bundle. For a submission held as too large to
  review in full, raise **Upload review size** in
  [Instance settings](/admin/server-config) and use **Retry review**.
  Overriding or rescanning an item its
  owner kept to themselves does not publish it, and a rescan or retry that
  would put a blocked version of such an item back in use is refused:
  override it or ask the owner for a fixed version.

### Let people build apps

Opening an app someone shared with them needs no special permission, but
creating, pushing and deploying one does. It is a capability that nobody has
until you grant it, and admins always have it. When data apps are on and no
group holds it, the [admin overview](/admin) lists a last step, **Let a team
build apps**; **Choose a group** opens [Access](/admin/access) with one chip per
group, and a click turns it on or off. You can also open a group in Access and
use its **Can build apps** switch. Under **Grant access** the same permission is
the item **Build apps**, listed first under **Capabilities**. Viewing a
single app is a different grant, set by the app's owner in the share dialog or
by you on the same page.

This is separate from artifact live data. An artifact that runs its queries as
each reader needs its publisher to be in the system group **Artifact live-data
authors**, which is also managed in Access. Apps are turned on for the whole
instance in the instance's configuration, not in the settings page.

### See and tidy every app

[Apps](/admin/apps) in the Content menu lists every app on the instance, whoever
owns it, in the same layout as [Apps](/apps): cards or a table, switched from
**Display**, with the same quick look panel (select a card or press Space on it).
Each app shows its state (running, deploying, sleeping, stopped, failed, linked
or in trash), who owns it, how often it was opened (for every hosted app when
**Count opens of artifacts and apps** is on, otherwise only when its owner
switched on usage tracking), when it was last used with how many days it has been
unused, and whose data it reads; the table has **Last used** and **Data identity**
columns and the panel adds the number of collected tables and when and by whom an
app was moved to trash. When **Count opens
of artifacts and apps** is on, **Apps** in the Activity menu shows opens,
different people and last opened for every app, for the window you pick at the top
(today since midnight UTC, or the last 7, 30, 90 or 365 days). Search it by name, slug or owner, filter by state, where it runs, owner or
type, and order it by days unused, name or owner from **Display**; it shows
counts, not the names of the people. The menu on a card or row, and the menu in
the quick look panel, have
**Transfer ownership…**, which moves the app and its drafts to another person,
and **Delete…**. Transferring revokes the app's credentials first, so it must be
redeployed; an app that runs as a service account keeps running and only its
drafts are stopped. If a credential cannot be revoked, the transfer is refused,
the owner stays the same and the app may already be stopped; transfer again to
finish. An app that reads data as its owner needs your confirmation, because
afterwards it reads what the new owner can reach. Both the previous and
the new owner get a notice in their Agnes inbox. When an app has collected
tables, deleting it asks whether to delete them too; left unchecked, the tables
stay in the catalog. **Remove unused apps** previews the apps nobody has used
for a number of days (90 by default) and deletes them only after you confirm,
with the same choice for their tables. The same is available as
`agnes admin apps usage|transfer|gc` and as MCP tools. A chat agent or an MCP connector cannot transfer ownership, of an app or anything else. These actions are for
admins only; the "Can build apps" permission does not include them.

### Service apps

A service app (an app bound to a service account) is infrastructure, so you
manage it here and not in your own [Apps](/apps): there it is listed only when
it is shared with you or with everyone, like for anyone else, not because you
are an admin. In [Apps](/admin/apps) **Filter → Type → Service app** lists
every one, each row marked **Service app** and naming the account it runs as,
with a link to the account. The account's page lists the same apps under
**Apps running as this account**. `agnes admin apps usage --service` and the
MCP tool `admin_data_apps_usage` with `service` list them too.

From Admin, an app's name or **Open details** opens its page under Admin
(`/admin/apps/<slug>`): the same page as everywhere else, with **Apps** lit in
the admin menu and **Back** leading to Admin › Apps. A link to a service app
that is not shared with you, such as one from a service workflow, opens there
too.

## 8. Instance settings

[Instance settings](/admin/server-config) holds the instance's settings: feature
switches, limits and sign-in providers. Most changes apply as soon as you
save. When a change needs a restart, the save confirmation tells you and
offers a button to restart what needs it, for example **Restart scheduler
now**. Secret values are masked; re-enter a secret to change it.
A setting you have never changed follows the instance default; to go back
to it through the API, send `null` for the key; that removes your saved value
instead of storing an empty one.

`agnes admin config export` reports settings it leaves out because their
values are invalid (`hidden_invalid_keys`) or their keys are unknown
(`hidden_unknown_keys`). Look for these lists on stderr and in the YAML
comments, including when you save the export with `--out`. With `--json`,
the lists are on stderr only.

The settings history lists changes that were saved. A request that was refused,
for example one from a signed-in person who is not an admin, changed nothing and is not
listed there; it stays in the [Audit log](/admin/activity) with its status.

Use **Search settings** on the overview or inside an area to find settings by
label, key prefix or related words. Search keeps letters and numbers from any
script; a query with no matching setting shows **Nothing found**. Clear the
search to return to the normal overview or area controls. Searching does not
save configuration changes.

For API patches, unknown settings and unknown keys inside declared
objects are refused with HTTP 422. You can still remove a previously
saved unknown key by sending `null`. When a numeric setting is outside
its allowed range, the save error names the setting and the values it accepts.

If the overview lists stored settings that need attention, choose
**Review stored settings**. In **Server & operations**, choose **Remove**
beside each setting you want to clear, then **Review and save**.
If saving would restore group source settings that change how the source is
used, the save is refused. Open **Group sources** to review and repair that
source.

If an old audience hint is invalid, **Knowledge & memory** shows a warning.
Choose **Review audience settings** to open the field. Select **Keep these
audiences**, then **Review and save**, to keep the valid choices and clear the
invalid hint.
`corporate_memory_v2.auto_audience_hints` accepts only a list of `org-wide`
and `team`; an empty list uses `org-wide`, and `null` restores the default.
An invalid hint or a value that is not a list is refused before anything is saved.

Changes to sign-in or server settings, and changes to a non-empty raw HTML, SVG
or script value, need an explicit danger confirmation. API clients must send
the JSON boolean `confirm_danger: true` to `POST /api/admin/server-config`.
Text such as `"yes"` or `"true"` and numbers such as `1` are rejected with
HTTP 422 without saving.

**Collections search word limit.** *Words of the any-word Collections pass* sets how many words of a long question the second, any-word pass of a Collections search uses when the all-words pass finds too little. It is 8 by default, which uses the first eight different words of the question. A lower number, at least 1 (a smaller one counts as 1), keeps the longest of the first 64 different words instead, which makes a long question cheaper to run on a very large corpus but ignores its shorter words in that pass. Common filler words are left out in both cases. It applies to every search that uses the Collections index, including the documents gathered for monitored indicators, takes effect on the next search and works on Postgres only.

**Backup schedules.** On a VM deployed with the Terraform module, the nightly
backup restores everything except the rows of the tables in
**Tables skipped by the quick check** into a scratch database, and reads those
rows from the dump without loading them. Tables that reference a skipped table
through a foreign key or are partitions of one, directly or through other tables,
are skipped too, once the VM runs the current backup script; until then, keep
listing them, such as `corpus_chunk_vectors`.
**Full restore test schedule** sets when
the backup is restored completely, by default every Sunday at 19:00 UTC. It needs
free disk about the size of the database while it runs. If it fails or is
interrupted, the nightly backup job reports a failure until a later restore
passes. Schedules are systemd calendar expressions and apply within 5 minutes. An
expression the VM rejects saves here, but the default runs and the VM's
`agnes-db-backup-schedule.service` fails.

**Browser tab icon** and **Square logo mark** take an uploaded file, like
**Logo**: a PNG, ICO or SVG file up to 50 KB for the tab icon, a PNG or SVG file
up to 100 KB for the mark. The instance keeps the file in its settings, so
nothing has to be hosted elsewhere. The tab icon also takes a web address. The
square mark shows only when a Logo is set, in the collapsed side menu and on the
chat welcome. Before you save, an uploaded file shows as its kind and size, for
example "SVG, 55 KB".

The overview's **Chat** line names the model the most recent chat turn ran
on and warns when that model is not a current one. The model itself is set
where the chat engine is deployed, not in Instance settings, so pass the warning
to whoever runs the server.

To stop uploaded collection images from leaving the instance for text extraction,
turn off **Transcribe images with AI** (`extraction.image_transcription.enabled`) in
[Instance settings](/admin/server-config). It is on by default and changes apply to
subsequent images without a restart. Disabled images stay pending; reprocess
them after turning it on to make their text searchable. Image transcription
uses the same provider selection as scanned-PDF OCR.

When a reader opens a report that shows each reader their own data, its
queries run in parallel on the server under two limits in
[Instance settings](/admin/server-config), both applied from the next refresh
without a restart. **Parallel live-data queries per reader**
(`artifacts.limits.viewer_query_concurrency_per_reader`, default 4) caps one
reader across everything they have open, and always leaves them one of their
concurrent query slots. **Parallel live-data queries in total**
(`artifacts.limits.viewer_query_concurrency_total`, default 8) caps all
readers together on one server process. A query that finds no free slot
waits up to the live-data query timeout, then shows the server as busy and
keeps its last numbers. Higher limits load reports faster but use more
memory and CPU, so raise the total together with the server's size, and
lower it if the server slows down or runs out of memory when many people
open reports at once.

**Report numbers from connected tools.** A report that shows each reader
their own data can also take numbers from an MCP tool, such as Linear's
issue list or GitHub's pull request search, called as each reader with
their own sign-in. It is off until you do two things in
[Instance settings](/admin/server-config):

1. Turn on the feature switch `artifact_mcp_live_data`.
2. Add each tool reports may call to **MCP tools reports may fetch from**
   (`artifacts.mcp_fetch_tools`), written `source/tool`, for example
   `linear/list_issues`: the source's name in {{ brand }} and the tool's own
   name. The list starts empty, so no tool is allowed until you add one.

A listed tool is used only while it is a tool in passthrough mode (called
live, not materialized into tables), enabled, and recorded
as not changing data (its **Access** on its source's page in
[MCP sources](/admin/mcp-sources) is **Read-only** or **Marked read-only**, or
set with `agnes admin mcp tool update <tool_id> --no-mutating`), and only for an
enabled source where each person signs in with their own account. A tool that can change data is
refused even for admins. Reports that already use a tool stop showing its
numbers the next time they are opened after you remove it from the list,
disable it, or turn the switch off. The limits are in the same place:
**MCP tool fetches per report** (default 10), **Pages per MCP tool fetch**
(10), **Rows per MCP tool fetch** (10,000), **Largest MCP tool fetch**
(5 MiB), **Largest MCP tool fetches per refresh** (20 MiB) and **MCP tool
calls per report per day** (20,000, every page counted, for all readers
together). Each call also counts against the reader's own tool-call
limits and the connected service's rate limits.

On a Postgres-backed instance a query over a built-in table such as
`agnes_audit` runs on its own copy of the rows it may read, so a few parallel
reads of a large table could otherwise run the server out of memory. On the
DuckDB backend this covers non-admin queries; an admin's query reads the shared
connection and these limits do not apply to it. Four settings under **Query limits** in
[Instance settings](/admin/server-config) bound them, all applied without a
restart. **Built-in table queries at once** (`query.internal_max_concurrent`,
default 2) limits how many copies exist. **Built-in table query memory**
(`query.internal_memory_limit_mb`, default 768) is what DuckDB may use for one
copy before it spills to disk; a request can hold somewhat more than that. A
further query waits up to **Built-in table query wait**
(`query.internal_queue_timeout_s`, default 60 seconds, never longer than the
query timeout), and beyond **Built-in table queries waiting**
(`query.internal_max_queued`, default 8) it is refused at once. A refused query
answers `429` with `Retry-After`, and its audit record says `internal_busy`.
Raise the number of copies only together with the server's memory limit.

When statement preparation refuses a query over a built-in table, its audit
record includes a hash of the statement and the built-in table IDs. Execution
requests use `query.internal` and dry runs use `query.dry_run`.

**Refreshes per report per day** (`artifacts.limits.max_refreshes_per_day`,
default 500), in the same place, caps how often one report's data may be
refreshed in a day, all its readers together. Every run with a reader's own
filters or date range counts as one, so a busy report with several queries
reaches it sooner than you might expect; readers then see that the report hit
its daily limit until the next day (UTC). Raise it for such reports, or set 0
for no cap. The change applies from the next refresh without a restart.

The **Restart processes** card on the same page restarts the scheduler,
the worker, the API or the gateway without host access. Use it after a
change that needs a restart, or to free a job queue that a stuck job is
holding: cancel that job's run first, then restart the worker. Each
process shuts down the way a deploy stops it and is back within about a
minute. When several processes run the same part, such as API replicas,
they restart one at a time: the next one waits until the previous one
is ready again, so the others keep answering and a restart of ten replicas
takes about ten minutes. If a process is not back within five minutes, the
next one restarts anyway. You can restart only the workers that run one lane: `heavy` (data
syncs), `light` (scheduled maintenance), `agent` (background agent
responses) or `extraction` (document extraction). On an instance that runs
everything in one process, restarting
the worker, the API or the gateway briefly takes the whole site offline.
The card needs the Postgres app-state backend. The same actions are
available as `agnes admin process restart` and `agnes admin process
restarts`.

The worker takes the jobs someone is waiting for first: an artifact's
security check, then a reader's filtered run, a chat file conversion or a
call result, then a refresh, import or workflow run a person started. Scheduled
maintenance comes after those, and session telemetry processing comes last, so
the usage pages fall behind while the worker is busy and catch up when
it is not.

With the **Background job retention** switch on, an hourly cleanup deletes
finished jobs (done or failed) after 30 days, so the job list, and views that
look back further such as the memory pipeline's 90-day range, cover only that
long. Change the window in **Retention** → **Keep finished background jobs
for**; 0 keeps them forever. Queued and running jobs and agent runs are never
deleted.

The Slack bot's secrets (`SLACK_BOT_TOKEN`, `SLACK_SIGNING_SECRET` and, for
Socket Mode, `SLACK_APP_TOKEN`) are saved on the **Slack bot** card in
[Instance settings](/admin/server-config) and kept only in the secrets vault;
those three environment variables are not read (`SLACK_TRANSPORT` still is).
A saved, replaced or removed secret applies without a restart. With Socket
Mode, a new app or bot token reconnects within seconds and removing either
turns Socket Mode off; the signing secret only verifies requests Slack sends
to the HTTP endpoints. How often the server rechecks the saved tokens is
`chat.slack_recheck_seconds` (default 15 seconds).

If Slack has not yet confirmed the bot's identity, channel mentions ask the
sender to resend in a few seconds instead of starting a chat. The server
retries the identity lookup automatically; no restart is needed. Replacing
the bot token also pauses mentions until Slack confirms the replacement
bot's identity; a failed lookup does not reuse the previous bot's identity.
Saving the same bot token again keeps the confirmed identity.

To send the instance's traces (model calls, agent turns) to your own
OpenTelemetry collector, enter its address under **Trace export (OTLP)**
and store the collector's credential in the **Trace export — auth
headers, test & content policy** card on the same page (or with `agnes
admin telemetry otlp-headers set`). Both take effect within seconds,
without a restart. **Send test** sends one test span to the collector
right away and tells you whether it was accepted. The card also shows what
the traces may carry — sizes only, or conversation content too. That
policy is read-only here: it changes only in the instance's
`instance.yaml` (`observability.content_export`). The same checks are
available as `agnes admin telemetry otlp-test` and `agnes admin telemetry
otlp-status`.
When workflows are on, the same export also carries one span per finished
workflow run and per finished step: names, states, times and counts only,
never goals, outputs, errors or people. A span lost to a crash is not
replayed.
Clearing the address stops the export. The collector must be reachable at
a public https address, unless whoever runs the server pins its address
for the instance: a pinned collector may sit on the organization's private
network, and the field then shows the pinned value and cannot be edited.

If Artifacts are on, the **Object store credentials** card on the same page sets
the access key pair of the Artifacts object store. It shows where the
store's credentials come from (Vault, Environment (legacy), Default
credential chain, or Invalid when only one key is stored) and whether the
store is reachable, with the bucket, the endpoint of an S3-compatible
store, and any error. A store on the `gcs` backend signs in as the server's
own Google identity and one on the `local` backend reads the server's disk,
so the card shows no key fields for them. Otherwise enter the
access key ID and the secret access key and choose **Save credentials**;
both are required, are stored encrypted, and are never shown again.
**Clear credentials** removes them. Changes apply to the next store call,
without a restart. The same actions are available as `agnes admin
artifacts store-credentials`. The reachability shown on the card only lists
the store, so a read-only key passes it; **Test write access** writes one
small object, reads it back and deletes it, and reports a key that cannot
write. From the command line: `agnes admin artifacts store-probe`.

On an instance that runs its models on Google Vertex AI, **AI → vertex →
model_regions** sends a named model to its own region. Vertex's EU and US
multi-regions serve only Claude 4.7 and newer, so a model older than that
needs a region that serves it; the built-in Haiku default is Haiku 5.5, which
`eu` serves. A key matches every snapshot of the model, and the change applies to the next
call. To remove a mapping, send `null` for it through the API.

Claude calls and Gemini generation calls on Vertex carry billing
labels: `agnes_instance` (the instance's name: **Instance slug** under
**AI → AI provider**, else the product events name, else the host of the
public URL), `agnes_hostname` (the
host of the public URL), when the call has one `agnes_workload` (chat,
extraction, OCR and so on) and, on Google Cloud, `gcp_project_id` and
`gcp_project_number` (the project the instance runs in), which Google copies
into the billing export. An instance outside Google Cloud sends no `gcp_*`
labels. Chat models reached through Vertex's OpenAI-compatible
endpoint are not labelled. **AI → vertex → request_labels** adds your own fixed labels, such as
a cost centre, or replaces `agnes_instance`. Keys and values use lowercase
letters, digits, `_` and `-`; anything else is cleaned up. Keep the values few
and fixed: Google allows 1,000 different values per label key.

If you host data apps, the files those apps let people upload (pictures,
PDFs) go to a store of their own, chosen by **Backend** under the **Data apps**
section here. The apps never hold a storage credential: they ask {{ brand }},
which is the only client of the store.

- **s3** (the default): any S3-compatible bucket. Enter the bucket name,
  optional folder prefix, endpoint and region, and store the access key and
  secret key with `agnes admin data-app-files-secret set access_key` and `...
  set secret_key` (with neither stored, the server's own ambient credentials
  are used).
- **gcs**: a Google Cloud Storage bucket, reached with the instance's own
  service account, so there is no key to store. Enter the bucket name and an
  optional prefix; the service account needs object access on that bucket.
  Endpoint and region do not apply and are refused.
- **local**: a folder on the instance's data disk, for single-host instances.
  The folder defaults to `data-apps-files` inside the data directory; a
  different **Root** must also be inside the data directory.

Each app's files sit under their own folder named after the app's id. The
store is separate from the artifacts and distribution stores, a save takes
effect without a restart, and with no bucket set (s3 or gcs) apps report that
file storage is not available. Once any app has files, the backend, bucket,
prefix, endpoint and root cannot be changed, because the files would be left
behind. The same section holds the per-app caps on file size, count and total
size.

Claude Haiku 5.5 (`claude-haiku-5-5`) is the built-in model for corporate
memory, chat auto-titles, image transcription, scan OCR, anonymization, fact
extraction, the store's security review and the AI key check, so enable Haiku
5.5 in the project's Vertex Model Garden. Company memory uses it unless
**Company memory → Memory model** names another model, and until it is
enabled memory runs on the session analysis model and the server log says so.

On Vertex AI the chat command line does its background work, such as reading a
web page it fetched, on the latest Haiku unless told otherwise, so enable Haiku
in the project. **Chat → Advanced settings → Model for chat background work on
Vertex AI** names another model your project has enabled, and applies to the
next chat session; left blank, it uses the latest Haiku. It is
separate from the model the chat answers with. An agent
pinned to another model also needs this model listed in
`chat.agent_api_utility_models`, or the call is refused.

Chat can also run through an LLM gateway your organization runs, such as a
LiteLLM proxy, so nothing goes to the AI company directly. Whoever runs the
server first allows the gateway's address. Then, under **Chat → Advanced
settings** in [Instance settings](/admin/server-config), pick **Your LLM
gateway** under **Where chat's model calls go**, enter the **LLM gateway address** and save (`agnes admin config apply`
sets the same `chat.llm.provider` and `chat.llm.gateway.base_url`). A gateway
your instance does not use yet receives
customer data, so {{ brand }} asks you to confirm it as a new subprocessor
before it saves. Then add the gateway's key on the **Chat key** card under
**Connections** in the Chat area, which shows a row for it as soon as the
gateway is saved, or with `agnes admin ai-key set --chat-gateway`; the key is
never shown again. Chat moves to the gateway from its next message, so add
the key first; from then on chats, their titles and **Test chat** go there,
with the gateway's own key. The card reads **Uses your LLM gateway** once
the address and the key are in place, and says what to do for each one that is
missing. The gateway must answer to the Claude model names chat uses.

If your gateway also serves the other AI calls, add it once as a named provider
instead (**Other compatible service**) and turn on **Also speaks the Anthropic
format** with its Anthropic address, the part before `/v1/messages`. Its card
then offers **Send chat's Claude calls here**, which sets chat to the gateway
and uses that provider's own key, so there is no second address or key to keep.
The action needs **Chat through your LLM gateway** on; chat moves from its
next message. While chat uses the provider, you can't remove it or
clear its Anthropic address until you send chat's Claude calls elsewhere.

Each chat's agent works in its own chat sandbox. A sandbox the chat is not
using is paused and kept, so the next message resumes it where it left off.
**chat → paused_ttl_seconds** sets how long a paused sandbox is kept before it
is removed (7 days by default); the conversation itself stays and continues in
a fresh sandbox. **chat → docker_max_total_sandboxes** limits how many
sandboxes one host keeps (10 by default). A running sandbox is never removed,
so when every one is in use the new chat is refused until one frees up.
The limit applies to the Docker chat provider, whose sandboxes run on the server itself.

Several features are off until you turn them on here, for example row and
column access policies, conversation analysis and some content pages. If a
page in this guide sends you somewhere that redirects home, check whether
its feature is switched on.

### Search model

**Search model**, under **Integrations → Advanced settings → Artifact search** in
[Instance settings](/admin/server-config), picks the model that lets search rank
by meaning. **BGE-small** and **BGE-M3** are built into {{ brand }} and run on your
server. **Keboola GPU** is a model service run by Keboola.

What is sent to a model server, whether it is Keboola GPU or an address you enter
yourself:

- **Embedding model address:** the text of documents and artifacts, search
  queries and, with a bge-m3 model, the Brain's open knowledge questions, source
  gaps and the memory items compared with them.
- **Re-ranking model address:** search queries and the text found for them.

Instead of typing an address, you can pick an **Embedding model provider** and a
**Re-ranking model provider** from the **Other compatible service** providers on the **AI**
page, so a model server is entered once. {{ brand }} then calls the provider's
address with the provider's own key, never the search key, and sends no key when
none is saved. The server receives the same as above. A typed address wins over
the picked provider, and you still choose the model name. A provider that only
search uses needs no models listed, and {{ brand }} refuses to remove or retype a
provider while search uses it.

**Keboola GPU** is greyed out until whoever runs your server switches it on and
enters the service's details. The line under it says which of the two is missing,
or that the service is still in use after it was switched off.

When you choose it and save, {{ brand }} fills in these settings for you:

- **Embedding model address**, **Embedding model** and **Embedding size**
- **Re-ranking model address**, **Re-ranking model** and **Re-ranking prompt**,
  left empty when the service has no re-ranker
- the two waits, **Embedding wait** and **Re-ranking wait**, when the service
  sets them, otherwise the defaults

They replace what you had there. Your built-in model stays as it was, and notes,
session analysis and company memory search keep using it.

The one thing left for you is the access key. This page has no field for it. A
super admin stores it from the command line:
`agnes admin search-key set --value-stdin`, then checks the models with
`agnes admin search-models check`. Until the key is stored, new text matches by
words only. A key already stored for another model service is sent to this one
until you replace it, so remove it before you choose **Keboola GPU**.

To stop using the service, choose **BGE-small** or **BGE-M3** and save. That
empties the model and re-ranker settings that still hold what **Keboola GPU**
filled in; an address you changed yourself stays. Switching the choice off on the
server does not stop an instance that already chose it.

If the service's setup changes on the server, the page no longer shows
**Keboola GPU** as selected, while {{ brand }} still calls what it filled in.
Choose **Keboola GPU** again to take the new details, or choose a built-in model
to stop.

### Decision model

A decision model is a small model your organization runs on its own GPU that
answers yes or no questions about a text with a probability. {{ brand }} can use
one for two jobs, each chosen on its own in Admin › Server config:

- **What scores messages for the fast path**: the decision model instead of the
  built-in embedding classifier decides which messages look like a correction,
  so those conversations are analysed at once.
- **What scores sessions** (session sensitivity, built-in rater): the decision
  model instead of the AI model rates each piece of a session. It costs nothing
  in AI spend. Its probabilities differ from the AI model's, so set each
  category's threshold for it when you switch.

Set **Decision model address** (a server with Kev's `/v1/systemone` API, for
example Kev's own `kev.serve`) and **Decision model name**. A super admin stores
the access key from the command line with `agnes admin decision-model-key set`
and checks it with `agnes admin decision-model-key status --check`. The server's
host must be on the deployment's model host allowlist. Messages and session
pieces are sent to it.

When the decision model cannot be reached, the fast path skips those messages
and says why in [Loop health](/admin/improvement/health); the conversation is
still analysed after it goes quiet. Sessions it could not rate stay unread by
others and are tried again.

### Daily AI budget per person

**Daily AI budget per person**, under Costs in [Instance settings](/admin/server-config),
caps what one person may spend on AI in a UTC day, in US dollars. Their chat
messages and the agent runs they start count toward the same budget; once it is
spent, their next message is refused until midnight UTC. It is one amount for
everyone, and a change applies after a restart.

When one person needs more for a day, open their page from [People](/admin/users)
and choose **Add extra budget** in **AI budget today**. The amount you give is
added to the daily budget for the rest of the current UTC day, applies to their
next message without a restart and ends at midnight UTC on its own. Giving an
amount again the same day replaces the earlier one, and **Remove extra budget**
(in the same dialog) takes it back. The section shows what they have spent today, the extra amount,
who gave it and why. With super admin mode on, only a super admin changes the
budget of a protected account. Every change is in the [Audit log](/admin/activity).

From the command line (technical): `agnes admin user daily-budget show <email>`,
`agnes admin user daily-budget set <email> 30 --reason "Month-end close"` and
`agnes admin user daily-budget clear <email>`. For `set`, enter a finite dollar
amount greater than zero. To remove the extra budget, use `clear` instead.

### AI providers in one list

Turn on **Show AI providers as one list** (the `ai_settings_redesign` switch,
under **AI → Advanced settings** in [Instance settings](/admin/server-config))
to see every AI provider of your instance in one place. The AI area then shows
an **AI providers** list instead of its Connections, with one card each for:

- the **main provider**, which {{ brand }}'s own AI calls use (summaries,
  analysis and checks);
- each named provider;
- **chat's provider**, while chat is on. Chat sends its Claude calls where the
  Chat area says, with its own key, so this card shows it apart from the main
  provider. It is read-only here and links to the Chat area.

Chat can use the main provider instead of its own. **Use the main provider…**
on the **Chat's provider** card asks first and says what changes: chat's Claude
calls go to the main provider with its key, or in its Google Cloud project, and
the chat key stays stored but is no longer used. After that, the main
provider's card says it is used by {{ brand }}'s own AI calls and chat's Claude
calls, and there is no separate card for chat. **Give chat its own provider…**
on the main provider's card switches back to Anthropic with the chat key; add
the chat key first if none is stored. Both apply from chat's next message. The
action is unavailable, and says why, when the main provider can't run chat:
it is not Anthropic or Google Cloud (Vertex AI), it has no key or project yet,
or the server signs chat in to Anthropic in a way that can't use it. While chat
uses the main provider, the AI company can only be changed to another
provider that serves Claude. If you later turn **Show AI providers as one list**
off, chat keeps using the main provider.

Each card says what kind of provider it is (Anthropic, Google Cloud (Vertex
AI), OpenAI, Google Gemini or another compatible service) and what uses it:
{{ brand }}'s own calls, a model tier or route that names one of its models,
chat, or a Copilot chat model setting. Open a card to see the models it
serves, save or replace its key and test it. **Edit** opens a form with the
type and only the fields that type needs: an address for a compatible service,
a project and region for Google Cloud. **Add provider** opens the same form
for a named provider, with its name, the list of models it serves and its key;
it needs **Route AI calls by task** on, and says so while it is off. A type
that needs **Run AI calls on any provider** is shown greyed out until that
switch is on. **Remove provider…** is inside a named provider's card. It is
unavailable, and says why, while a setting still uses the provider; otherwise
it asks first, and {{ brand }} keeps the provider when an agent still runs on
one of its models. The list sits above the area's other settings.
The list replaces the **AI company**, address, Vertex
project and region, and **Named providers** fields, and saves to the same
settings, so `agnes admin config export` and `apply` work as before. How calls
are sent does not change.

Under the list, the area says which model does what:

- **Model for {{ brand }}'s own work** is the model for summaries, analysis
  and checks. It does not change chat.
- **Model for chat** depends on the chat engine of your instance. On the
  Copilot engine it is a picker whose first option is **Automatic**:
  {{ brand }} picks the light, standard or heavy tier for each message. All
  three tiers are Claude Opus 5.5 until you set them to other models. The
  other options are models of your other providers; picking one runs every
  conversation on that one model. An agent set to its own model keeps it. On the
  other engines it is one line that says which model chat runs on, if
  {{ brand }} knows it, and who sets it.

On the Copilot engine the rest of chat's model settings are in the **Chat
models** group under **Advanced settings**: the model for agent runs, the
three models **Automatic** picks from (for simple messages, harder work and
the hardest work), the reasoning efforts and **Models people can choose**.
Every picker offers the models chat can run now. To offer the same model
from multiple gateways, first add it to **Models people can choose** and
then add the second gateway. People can choose a provider for the model
in each conversation. Use a unique model ID for a fixed default, agent
model or server route. A model that needs a switch that is off shows greyed out with the switch
to turn on, and a saved model that no provider serves any more stays shown as
the current value until you pick another. The area's summary at the top names
what {{ brand }}'s own work runs on and what chat runs on.

Chat does not need a Claude provider on the Copilot engine. Connect an OpenAI
or OpenAI-compatible provider as a named provider, turn on **Route AI calls by
task**, and pick its models for **Model for chat** and
**Model for agent runs** (or leave either on **Automatic** and pick its models
for the three models **Automatic** picks from). Chat then starts without an
Anthropic key, and the **Chat key** card says no key is needed. While chat has
no Claude provider, Claude models show as unavailable in every chat model
picker, including **Models people can choose**, and a save that would put chat
back on a Claude model, turn one of those switches off or change the chat
engine is refused with the reason next to the setting. To use Claude models
again, give chat a Claude provider first: chat's own Anthropic key, or the main
provider when it is Anthropic or Google Cloud (Vertex AI).
While a chat setting still uses a Claude model, the overview names it and
offers to pick a named provider's model for it or to add the chat key. Once
the last one is moved, the overview says chat starts only when {{ brand }}
restarts, so ask whoever runs the server to restart it.

### Route AI calls by task

By default every server-side AI call uses the model its own feature names, or
the instance's **AI → model**. Turn on **Route AI calls by task** (the
`llm_model_routing` switch in [Instance settings](/admin/server-config)) to
choose a model per kind of call instead, for example a small, cheap model for
conversation analysis and a stronger one for the builders. Nothing changes
until you set one of these under **AI**, and with the switch off they are
ignored:

- **Model tiers** names the models behind the three tiers `light`, `standard` and
  `heavy` (also written `haiku`, `sonnet` and `opus`). A tier you leave empty
  keeps its built-in Claude model.
- **Model routes** points a kind of call at a tier or at a model id. The key is the
  workload, such as `session_analysis`, or the workload and its purpose, such
  as `session_analysis/session_facets`; the more specific key wins. A route
  beats the model setting of the feature itself.
- **Model cascades** names a stronger tier or model for the same keys. When the first
  model's answer comes back malformed, cut off or refused, the call runs once
  more on the stronger one. A cascade needs a route under the same key, and a
  model with no built-in price needs one in Admin-set prices.
- **Model fallbacks** lists, for the same keys, the tiers or models a call moves
  to when its own model is unreachable, rate-limited, out of quota or failing at
  the provider, comma-separated and tried in order, for example
  `standard, gemini-2.5-flash`. It shows while **Route AI calls by task** is on.
  A fallback answers only the call that failed; the next call starts on the
  route's model again, unless that model is missing or out of quota, in which
  case the rest of that batch or run stays on the fallback. Fallbacks need a
  route under the same key, and a model with no built-in price needs one in
  Admin-set prices.
- **Admin-set prices** gives a price to a model {{ brand }} has no built-in price
  for, such as a Gemini model, so its calls are not costed at Claude Opus rates.
  It shows while **Route AI calls by task** is on. The key is the model id and
  the value its price in USD per million tokens, for example
  `input=0.30 output=2.50 cache_read=0.03`. Leave out `cache_read` for a model
  that does not cache prompts. A model {{ brand }} already prices cannot be
  given another price.
- **Named providers** adds AI companies or OpenAI-compatible gateways next to
  the one above, each named and listing the model ids it serves, for example an
  OpenAI account for one model or a gateway in your own region. A route or tier
  that names one of those models runs on that named provider; nothing else
  moves. It shows while **Route AI calls by task** is on. Each named provider
  has its own key, and it never uses the instance's AI key. Once a named
  provider is saved, it gets its own card under **Connections** on the AI page
  of [Instance settings](/admin/server-config), next to the AI key. The card
  shows whether the key is saved, the models the provider serves and where
  customer data goes, and marks a missing key or a gateway address the server
  refuses. A provider with no key also shows on the Overview, which links to
  its card. A super admin sets, replaces or removes the key on the card. From
  the command line, `agnes admin ai-key set --provider NAME` and
  `agnes admin ai-key clear --provider NAME` do the same. The key is never
  shown again. A provider on Google Cloud (Vertex) needs no key and gets no
  card, unless a key is still saved for it; that card stays until the key is
  removed. A named provider your instance does not use yet receives customer
  data, so {{ brand }} asks you to confirm it as a new subprocessor before it
  saves. A gateway's address must also be allowed by whoever runs the server;
  until it is, the save is refused. With **Route AI calls by task** on,
  an agent on the Copilot chat engine can also run on a model from an OpenAI
  or OpenAI-compatible named provider, or on a model that is not Claude from a
  Google Cloud (Vertex) one, which needs no key: set that model as the agent's
  model. Set the provider's **Reasoning effort** to **Off** to request that a
  model that supports it disable reasoning, for example Qwen behind LiteLLM.
  **Automatic** leaves the provider's reasoning effort unset. To run
  every conversation that has no model of its own on such a model, enter it as
  **Copilot conversation model** (chats with people) and **Copilot work
  model** (agent runs without a person) in the **Chat** group. Those
  conversations then use that one model: {{ brand }} does not switch models
  during a reply, and quick first replies and background runs are off for
  them. With both set, chat needs no Claude provider. To let {{ brand }}
  switch between a cheaper and a stronger model during a reply instead, leave
  those two as they are and enter named providers' models as **Copilot light
  model**, **Copilot standard model** and **Copilot heavy model**. All three
  must come from providers of one kind: OpenAI on its own, or
  OpenAI-compatible and Google Cloud (Vertex) providers together. Quick first
  replies and background runs are off then too.

{{ brand }} refuses a save that names an unknown workload, a tier that does not
exist, a cascade or fallbacks without a route, a cascade or fallback onto a model
with no price (while the switch is on, and in the save that turns it on), a price
it cannot read, or a non-Claude model for a workload that only works with
Claude, and the refusal names the field. Chat and agents running in a sandbox
are not routed; an agent's own model setting always wins.

#### Check the routes (technical)

With **Route AI calls by task** on, `agnes admin telemetry llm-routes`
(optionally `--window 1d|7d|30d|all`, and `--json`) lists each kind of call with the model it now routes to, why, the
models actually used in the window, the calls, cost and failed answers, and any
warning, such as a route that no call has used (a typo), a model whose
context window is smaller than the largest input it was sent, or a route for a
workload that only works with Claude whose model is not Claude, or a route
for a call that always runs its own fixed model, or for a purpose whose calls
take the model of their whole workload, such as the chat title and SharePoint
facts extraction (these calls ignore the route). The store guardrails second
opinion shows the model it would run now, derived from the first review's
model (never a weaker one), with the source `derived:store_guardrails/llm_review`.

For a route with fallbacks, the view shows how often a fallback model answered
because the route's own model failed (the fallback rate). For a route with a
cascade, it also shows how often the stronger model had to step in (the
escalation rate), what one completed call cost, and what it
would have cost had the cascade model answered every call (the cascade-only
cost per call). When the cascade alone would be cheaper, the route carries the
`cascade_costs_more` warning: send that purpose back to the cascade model's
tier and drop the cheaper first attempt.

#### Estimate a route change (technical)

Before you route a kind of call to another model, `agnes admin telemetry
llm-route-preview KEY TARGET` (for example `session_analysis/session_facets
light`, optionally `--window 7d` and `--json`) prices the last 30 days of that
work's recorded calls at the target's rates: its uncached input, cache writes,
cache reads and output, each at its own rate, next to what the calls cost as
recorded. It counts only the calls the route would move, and it refuses a kind
of call that ignores routes, such as the readiness probe or chat's own turns. It is an estimate,
because it assumes the new model gets the same tokens. It says so when the target does not cache prompts, since a workload
that reads most of its input from the cache can then cost more on a model with
a lower list price, and when the target has no price yet.

#### Compare a model on real work (technical)

A price estimate cannot say whether a cheaper model answers the same way. With
**Route AI calls by task** on, a super admin runs `agnes admin telemetry
route-compare --purpose session_facets --model claude-haiku-5-5 --sample 50`
to replay the most recent stored session analyses on that model and compare the
answers with the stored ones. `--dry-run` only prices the run and calls no
model. `--yes` starts the real run, which spends money on your AI provider,
waits for it and prints the result; `--job ID` shows the result of a run later.
A run compares at most 500 conversations and never changes a stored analysis.

The result shows, for each compared field (task category, outcome, the model's
own task-completed verdict and the reconciled success verdict), how often the
other model gave the stored answer. It also shows how many conversations were
compared and how many skipped and why, the conversations that disagreed by id
with the fields that differed (never their text), and what the run cost on the
other model next to what the task cost in the last 30 days. Agreement shows how
often the two models give the same answer, not which one is right, and a model
does not always repeat itself: run the comparison once with the model that gave
the stored answers to see that ceiling, then read a few of the disagreeing
conversations before you route the task. Only `session_facets`
can be compared.

## Build the knowledge graph from a Collection

The graph can be built from the documents of any Collection, not only from a
SharePoint connection. Turn on **Extract facts from documents** and the knowledge
graph in **Server configuration** and save an ontology. From then on every 10
minutes runs start for Collections shared with a group that have new or
changed documents, including all documents already there when you turn it on.
No further run is started while two Collection runs are waiting or running.
Private Collections (such as a chat upload nobody shared), Collections that a
SharePoint connection feeds and managed document Collections are left out. To
start a run yourself, use
`agnes admin graph collection extract <collection-id>`. Only documents that are
new or changed since the last run are read, a plain upload counts as a document,
and the daily spend cap still applies. A Collection that a SharePoint connection
feeds is refused: use `agnes admin sharepoint facts-extract` for it. The job runs in the extraction lane, so it stays queued unless a worker serves
that lane: the `extraction-worker` service, or a worker with `extraction` in
`AGNES_WORKER_LANES`. A worker split from the app has more requirements, listed in
the multi-process section of the deployment guide. The command needs a
full admin credential: the token a plain `agnes auth login` issues is refused. Use a
full-surface personal access token, or run `agnes init --as-admin --server-url <url>`
(add `--force` in a workspace that is already set up).

## Merge duplicate entities in the knowledge graph

The knowledge graph can hold one client under several spellings, or fuse two
different things into one entity. With **Knowledge Graph merge tools** on in
**Server configuration**, you can repair both by hand. A merge keeps every name,
quote and relationship, and each person still sees only what their collections
allow. A new instance created from the instance module starts with the setting
on.

The `agnes admin graph` commands for merging need a full admin credential, because
they work on entities whatever collection they came from. The token `agnes login`
creates isn't one, so these commands answer `403` with it. Run `agnes auth elevate`
first, or use a full-surface personal access token.

1. Build a list to review on the server (technical):
   `scripts/facts_merge_plan.py --out plan.json --csv plan.csv`. It only reads,
   and only uses strict name matches. Add `--anchors <file>`, a list of your real
   entities, to keep just the groups that match exactly one of them.
2. Review it. Remove anything that is not the same entity. Each merge says
   whether the two entities' documents sit in disjoint collections: a wrong merge
   there joins data from different permission groups, so it stays refused until
   you set `allow_disjoint` to `true` on that merge.
3. Try it: `agnes admin graph merge --plan plan.json --dry-run` shows what each
   merge would move and what it refuses, and changes nothing.
4. Stop your extraction workers, then apply it without `--dry-run`. You can stop
   and run it again; merges already done are skipped. It refuses to start while a
   facts-extraction pass or submitted batch is running, and if one starts part way
   through, it stops at the next merge and tells you how many are left.

`agnes admin graph merges` lists past merges and `agnes admin graph undo <id>`
reverses one, newest first. The entity comes back with a new id. Quotes from a
document removed, replaced or extracted again since the merge cannot come back;
undo tells you how many. So undo works best before those documents are next
extracted.

Without **Join new names to the Node they belong to** (below), merge after your
last planned re-extraction. A later extraction with another model or prompt can
name an entity differently, which creates a new entity to review, or stop naming
it, which removes the entity and the merge with it. After any such change, build
and review a new list. With that setting on, a merge is remembered by name: an
entity that is dropped and named again comes back as one, and an undone merge or
a separation keeps its names apart from then on.

To pull apart an entity that fused two things, use `agnes admin graph separate
<node> --alias <name> --file-glob '<pattern>'` (or `--claim-id`). Quotes on its
relationships stay on the original, and the command reports how many.

Two entities linked by a relationship are refused, since that suggests they are
different things; so are entities with different admin corrections, because a
merge would change what the correction covers. If the same quote gives the two
entities different values for one attribute, the merge is also refused until you
set `keep_canonical_attr_values` to `true` on it; the other value comes back on
undo.

### Keep one entity on one Node as documents are extracted

Two settings in **Server configuration**, both off by default and both on for a
new instance created from the instance module, stop duplicates from forming in
the first place:

- **Join new names to the Node they belong to.** When extraction writes a name
  the graph has not seen, it joins the existing entity whose name is the same
  once case, punctuation, legal forms ("Ltd", "GmbH", "Incorporated") and a
  trailing type word ("Store") are dropped. It also joins on an **Identifying
  Attribute** the ontology marks (below). A name that matches two entities
  becomes a review item, and so does a name match where the two entities give
  different values for the same Identifying Attribute.
- **Merge Nodes that turn out to be one entity.** After each extraction batch,
  it merges entities that the same rules now match, for example when a product's
  SKU arrives after both of its names were written. At most 50 merges a batch;
  each appears in `agnes admin graph merges` and can be undone like yours. It
  works without the first setting too: names are recorded but not joined as
  they arrive. The entity kept is the one with the most names, then the first
  by name, so the same documents give the same merges every time. When the
  match is on the name, a different spelling of the name itself does not block
  the merge: the kept entity keeps its name and the other stays one of its
  names. A different value for any other attribute still turns the merge into a
  review item. Entities with different values of the same Identifying
  Attribute, such as two SKUs, are never merged, even when their names match.
  An entity without that attribute that matches more than one of them, such as
  a bare "Rain Shell" beside "Rain Shell RS-100" and "Rain Shell RS-200", is
  merged with none of them. Both become review items. When matching entities
  cannot all be merged together, because of their collections or a keep-apart,
  each one joins the first group, in that same order, it can join with every
  member; the groups that result become review items against each other.

A third setting, **Match names that only start from a different word**, also
off by default and on for such a new instance, adds one rule to both: a name of three or more words matches
one that differs only in which word it starts from, such as "Grade-B Ripstop
Polyester" and "Ripstop Polyester Grade-B", or "West Orchard Garden Store" and
"Garden Store West Orchard". Swapped inner words ("Rubber Cork Grade-B" against
"Cork Rubber Grade-B") never match, a name with a word made only of digits
("ZX-1234-XL") never uses it, and a type whose ontology marks a person's name
never uses it. Different values of an Identifying
Attribute still turn the match into a review item. On its own it does nothing.
A person-shaped name in a type that doesn't mark a person's name can match its
own words turned around ("Ana Lucia Duarte" and "Duarte Ana Lucia"); mark the
type's name `identity: person_name` in the ontology to stop it.

Whether a match may join entities from different collections follows **Who can
see a graph node**:

- **If any of its supporting documents is readable** (the default): a match
  joins or merges across collections. Each reader still sees only the names,
  values, relationships and quotes from collections they can read, and nothing
  shows them that the entity was joined with one they cannot read.
- **Only if all of them are**: a match joins only an entity whose documents are
  in the same collections, and a match across collections becomes a review item.
  In this mode an entity with evidence from several collections is hidden from
  anyone who cannot read all of them, so joining across collections would hide
  entities people could see before.

Switching to the second mode later does not split entities already joined.

A name is remembered only while a document that names it still exists. Deleting
a document or a collection removes its names from what these settings match,
while extracting a document again keeps them. That is what lets a merge survive
re-extraction, and it means editing a name out of a document and extracting it
again does not forget the name: while the file stays, so does what it once
named. To erase a name, delete the file or the collection that held it; once
its entity has no other documents, a keep-apart that named it goes too.

Mark Identifying Attributes in the ontology with `identity`:
`identity: true` for an identifier unique to one entity (a SKU, a project code),
`identity: alias` for another stated name such as a former name, and
`identity: person_name` for a person's name, so "Nakamura, Quinn" matches
"Quinn Nakamura" and "Q. Nakamura" joins only while exactly one person has that
initial and surname. A value matches only the same attribute: a SKU of 42 never
matches a serial number of 42. Never mark an attribute that points at another
entity, such as a customer id. The ontology-building guide has the details.

Before you turn either on for a graph that already exists, build a list to
review (technical): `scripts/facts_resolution_plan.py --out plan.json --csv
plan.csv`. It reads only, uses the same rules and leaves out anything kept
apart. It also suggests Identifying Attributes, each with its role and how many
entities it would join on this graph: an identifier such as a SKU, even when
some entities are named only by it; an alias, such as a former name, when its
values match other entities' names; and a person name, when a type's names look
like people's and are written in more than one order or with initials. A type's
suggestions are listed in the order they build on each other: each counts only
what the ones above it leave apart, and an attribute that joins nothing new is
left out. A person name also says how many of its joins rest on initials alone.
Each comes with
a few example pairs it would join and how many pairs it matches that hold
different values of an identifier, such as two SKUs. The plan keeps those pairs
apart, as the settings do, so they are not counted as joins. A suggestion with
many of them is probably wrong. Read the examples before you
mark one. Try a
suggestion with the `--identity type.attribute=role` it prints, and mark it in
the ontology once the plan looks right. Apply the plan as above, with
`agnes admin graph merge --plan`. Add `--write-keys` once to record the names
already in the graph, so the settings recognise them, and to keep together the
names of every entity merged before; it merges nothing. With **Match names
that only start from a different word** on, add `--word-order` to both, so the
list, the suggestions and the recorded names include that rule.

## SharePoint

How to connect SharePoint, which folders to index, the read model and how
document permissions are kept current are in
[Admin guide: connecting SharePoint](/documentation/admin-sharepoint).

## Coding-agent session telemetry

{{ brand }} can receive coding-agent sessions (Claude Code, Codex) over
OpenTelemetry, so they are recorded without anyone uploading a
transcript. It needs the Postgres app-state backend.

Each session is attributed to an account in one of three ways:

- **Verified**: the client sends it with a person's own token, so the
  session is theirs.
- **Claimed**: the client sends it with a shared token (a service
  account's token) and names an e-mail. The session is attributed to that
  account on the client's word, until the person's own token or upload
  for the same session arrives.
- **Assigned by an admin**: a client identity seen through a shared token
  (an account id, an e-mail or an install id) has no account yet, and you
  assign it to one. Its unassigned sessions move to that account.

To create a shared token, open [Users](/admin/users), choose Mint token on a
service account and set the kind to Session telemetry.

Permanently deleting an account deletes the telemetry sessions it owns.
Sessions follow the transcript retention window
(`retention.session_transcripts_days` in
[Instance settings](/admin/server-config)), counted from the last data
received for a session; raw received batches are kept for 7 days. A
session's analysis (its facets, memory signals and proposal evidence) is
deleted with it, unless another session or uploaded transcript still holds
the same session id.

### Where telemetry sessions appear

Telemetry sessions appear in [Sessions](/admin/sessions) about half a
minute after the client sends them. The **Source** column tells where a
session came from: Web chat, Uploaded or Telemetry (Codex sessions are
marked). A badge shows whether the session is verified, claimed, assigned
or unassigned.

- An unassigned session is listed, and counted as a session there, but it
  counts toward no user and is not in the adoption figures or the digest's
  session count until its identity is assigned. Assigning it moves it to
  the account within a minute.
- Totals of telemetry sessions include the model calls of subagents; the
  Tokens tooltip shows their share. A session that was only uploaded as a
  Claude Code transcript does not include them, so the two are not directly
  comparable.
- A session that arrives both as telemetry and as an uploaded transcript is
  listed once, as **Uploaded + telemetry**, whichever comes first. The
  uploaded transcript wins for what it contains, and telemetry adds what the
  transcript lacks, such as subagent model calls; for Codex the uploaded
  transcript replaces the telemetry rows. When telemetry came through a
  proxy that hides request ids, each of the transcript's model calls
  replaces the telemetry call with the same input and cache token counts.
  Opening such a session shows the uploaded transcript, and its token totals
  include the calls only telemetry recorded; downloading it returns the
  uploaded file.
- When the telemetry and the transcript of one session belong to two
  different verified accounts (a shared machine), they stay two rows. A
  transcript whose name is not its session's own, such as a resumed session
  or a subagent file, is also processed on its own. `agnes admin telemetry
  ingest-status` counts such sessions as duplicate summaries.
- The **Source** filter, and `agnes admin sessions list --source upload` or
  `--source telemetry`, narrow the page to one origin. A merged session
  ("Uploaded + telemetry") appears under the telemetry filter, not the
  upload one.
- `agnes admin sessions list` ends with the next page's `--cursor`. Pass it
  with the same options to read on through the whole window, however many
  sessions it holds; `--offset` stops at 50,000.
- Deleting a telemetry session, through retention or by deleting the
  account, removes it from these overviews together with its tags, note
  and review state. When retention removes the telemetry of a merged
  session, the uploaded transcript keeps its tags, note and review state
  and reappears as a plain upload.
- Deleting an uploaded transcript, which also happens when its session is
  marked private, removes its content from a merged session. A Codex session
  also loses the telemetry recorded before the upload; a Claude Code session
  goes back to what telemetry recorded, with all its tokens.

### The telemetry inbox

Normally a received batch is processed while the client waits, and when that
is slow the client gives up and the batch is lost. With the `otlp_store_first`
switch on (the default; [Instance settings](/admin/server-config)), {{ brand }} instead
stores each batch first, answers the client at once and processes the batch
within seconds in the background. The place where a batch waits is the
telemetry inbox.

- `agnes admin telemetry ingest-status` (and the admin API behind it)
  shows whether the switch is on, how many batches wait and how many bytes
  they take, how long the oldest has waited, and the batches that failed,
  by reason. A waiting time that keeps growing means the background worker is
  not keeping up or is not running.
- The inbox holds about 512 MiB of waiting batches by default; change the
  limit (64 to 32768 MiB) with `session_telemetry.inbox_limit_mib` in
  [Instance settings](/admin/server-config), which applies within seconds.
  Above it the server asks the client to retry a second later until the worker catches up. The
  telemetry health report counts these requests as *Refused, inbox full*.
  Claude Code keeps nothing, so a batch whose retries are also refused is lost.
- A batch that cannot be read is answered like any other and kept as failed
  for 7 days, so it shows here instead of in a client's log. A failed batch
  is tried once more after each update of the server. Failed batches do not
  count toward the limit.
- A session marked private while its batch is still waiting is stored the
  same way as later telemetry for it: its content is erased and no raw copy
  is kept. Permanently deleting an account also deletes its waiting batches.
- Turning the switch off sends requests back to processing while the client
  waits; batches still in the inbox are processed anyway, so nothing is
  left behind.
- With the `otlp_grouped_drain` switch also on (the default), the background worker
  processes up to 32 waiting batches at a time instead of one, so it keeps up
  with many more clients. The sessions it stores are the same; a group that
  fails is tried again or processed one batch at a time.

### People whose telemetry went quiet

A person can run `agnes telemetry enable`, see it succeed, and still send
nothing, for example when the helper that adds their token to Claude Code's
requests cannot start on their machine. With the `quiet_telemetry` switch on
(the default; [Instance settings](/admin/server-config)), the
[Telemetry](/admin/telemetry) page shows a **Telemetry gone quiet** section:
everyone who holds a telemetry token minted before the quiet window, had a
Claude Code or Codex session that ran within it uploaded and from whom no telemetry
arrived in it, with when their telemetry last arrived (None retained when none of
their retained sessions carries telemetry)
and when their last session was uploaded. Using the CLI alone does not count. The
window is 24 hours; change it with `session_telemetry.quiet_after_hours`.
The person sees the same in `agnes telemetry status`, with what to check.

Being listed shows that a session was uploaded while no telemetry arrived, not
why: telemetry switched off, a broken helper or a blocked network all look the
same. Use the list to ask, not to conclude.

### Is session telemetry arriving?

With the `telemetry_health` switch on (the default), the menu of the
[Telemetry](/admin/telemetry) page opens **Telemetry health**: whether the
receiver refused requests, how close it is to its limit, how far the usage
reports are behind, and who is covered, for the last hour, 24 hours, 7 or 30
days. It says what it cannot see and never claims that nothing was lost. See
[Sending your Claude Code and Codex sessions](/documentation/session-telemetry).

With the `telemetry_identity_assign` switch on, each identity under
**Sessions without an account** has **Assign**: pick a person, or keep the
suggested account, and its sessions move to them. Admins get an Inbox update
when identities newly need an account.

### From the CLI (technical)

- `agnes admin telemetry ingest-status`: when the last batch arrived,
  session counts, how many sessions are unassigned or claimed, and the
  telemetry inbox (see below): batches waiting, how long the oldest has
  waited, and failed batches by reason.
- `agnes admin telemetry identities [--unassigned]`: the client
  identities seen through shared tokens. With the
  `telemetry_identity_paging` switch on, each also shows how many of its
  sessions are unassigned, `--with-unassigned-sessions` lists only the
  identities that have some, most first, and the list ends with the total
  and the `--cursor` for the next page (`--all` reads every page). With the
  `telemetry_identity_hints` switch on, each also shows a `hint`: the
  e-mails its sessions sent that matched no account.
- `agnes admin telemetry claims <identity-id>`: what the identity's stored
  telemetry from the last 7 days says about who sent it, from the batches of
  its latest 100 sessions (needs the same switch). When its database queries take too long the read stops with
  an error; the limits are `session_telemetry.claims_statement_timeout_s`
  (10 s) and `session_telemetry.claims_read_timeout_s` (20 s) in
  `/admin/server-config`.
- `agnes admin sessions list --identity <identity-id>`: that identity's
  sessions.
- `agnes admin telemetry assign <identity-id> <e-mail or user id>` and
  `agnes admin telemetry unassign <identity-id>`.
- `agnes admin telemetry required [--stale-after-days N]`: the members of
  the groups that must send session telemetry, when each one's last
  telemetry session arrived and whether they hold a telemetry token; a
  member with no session in the window (7 days by default) is marked stale.
- `agnes admin telemetry quiet`: the people whose telemetry went quiet, as
  in the section above (needs the `quiet_telemetry` switch).
- `agnes admin telemetry health [--window 1h|24h|7d|30d] [--json]`: the same
  as the Telemetry health page (needs the `telemetry_health` switch).
- `agnes admin telemetry worker-load [--window 15m|1h|6h|24h] [--limit N]
  [--json]`: which routes use the server's CPU and how loaded each server
  process is (needs the `worker_load_metrics` switch; see below).

The same actions are in the admin API under `/api/admin/telemetry/ingest`,
`/api/admin/telemetry/identities`, `/api/admin/telemetry/quiet`,
`/api/admin/telemetry/health` and `/api/admin/telemetry/worker-load`.

### What is the server busy with?

When the server is slow and you need to know which requests cost it the most,
turn on the `worker_load_metrics` switch in
[Instance settings](/admin/server-config). From then on every server process
records, once a minute, how many requests each route served, how long they
took and how much processor time they used, how late its event loop ran, and
how long requests waited for a database connection. It keeps seven days.
`agnes admin telemetry worker-load` lists the routes by processor time and one
line per server process; the `admin_telemetry_worker_load` tool returns the
same. Nothing about who called or what was sent is stored, only route
templates and numbers. Turn the switch off again when you are done: while it
is off nothing is measured. It needs a Postgres-backed instance.

## How large a server you need

For an instance that holds many documents in Collections and the knowledge
graph, plan the server by document count. Pass this to whoever runs the server.

| Documents | vCPU / memory | Data disk |
|---|---|---|
| 10,000 | 8 / 32 GB | 50 GB |
| 100,000 | 8 / 64 GB | 250 GB |
| 500,000 | 16 / 128 GB | 1 TB |
| 1,000,000 | 32 / 256 GB | 2 TB |

These are estimates from one measured instance of about 370,000 files. Watch the
**Server resources** card and grow the disk before it fills.

## After setup: keep an eye on things

- [Audit log](/admin/activity): every admin action and every action that
  changes a user's setup. It is also where to look for what failed today.
  In the [REST API](/documentation/api), `GET /api/admin/activity` treats `%`
  and `_` literally in its `action_prefix` and `resource_prefix` parameters.
  When an event refers to an account that has been removed, its user is
  shown as **Deleted user**.
  With super admin mode on, reading the audit log of everyone needs Audit log
  access, which only a super admin grants (see [Admin guide: people, groups and
  access](/documentation/admin-access#super-admins-content-admins-and-the-three-rights)).
  Queries on internal tables record the session and agent identifiers, the
  agent owner and caller, or the data-app viewer. Shared chat sessions record
  the session instead of naming one participant. Restricted sessions still
  receive no internal rows.
  An agent session's scope entry is written when the session starts. It
  names who started it and, for an agent shared with them, what that
  person's session could reach at that moment. A session someone starts with
  their own default agent writes no entry while that agent is not limited in
  any way.
  On the Copilot chat engine, a tool call chat refuses before it runs
  writes a `chat.tool_denied` entry with the conversation, the tool and why
  it was refused (for example not authorized for the session, or blocked by
  a plugin hook), never the call's arguments. One turn writes at most 100
  such entries; the run's `tool_denials` count keeps the full number. Filter
  the action `chat.tool_denied` to count refusals per day, or run
  `agnes admin activity --action chat.tool_denied --since 24h`.
- [Service workflows](/admin/service-workflows): the workflows that run for
  the whole instance and the jobs {{ brand }} runs on its own schedule, with
  each job's last run (point at it to see the last failure). A failing job also lands in your
  Inbox (see [Admin guide: service workflows](/documentation/admin-instance-workflows#the-service-workflows-page)).
- [Telemetry](/admin/telemetry): tool, skill and agent use, query activity
  and AI cost. Pick a time window, search the events, or narrow them by
  user, tool, source and event type; each filter shows how many events it
  would leave. The summary tiles filter too: Distinct users and Distinct
  tools group the usage by user or tool, and Error rate shows only failed
  tool calls. Usage is grouped by day, user, tool, source or reference, or
  shown as raw events; click a row to filter by it. Long results are paged,
  newest first, up to the first 50,000 events; narrow the filters to reach
  older ones. The Cost tile follows only the window and the user filter.
  **MCP clients** counts the tool calls made over MCP in the window by the
  client that made them (Claude Code, Cursor, a Claude connector), with how
  many failed and how many people made them; a call recorded without a
  client name shows as Unknown. The same counts:
  `agnes admin telemetry mcp-clients`.
- [Analyst sessions](/admin/sessions): Claude Code and web chat
  transcripts, with cost and outcome, to review how people actually use
  {{ brand }}. The User, Model and Tag filters have a search box: type
  part of a name to narrow the list. With super admin mode on, this page and
  Session analysis need Transcript access, like every other way of reading
  other people's conversations.
- [Adoption](/admin/adoption): who is using {{ brand }}, and how often, including
  who opens Home and acts from it.
  Its windows are calendar days in UTC: Today, the last 7 and the last 30.
  Tokens, cost and prompts are the ones each person sees on their own
  Activity page, counted on the day they happened (on an instance that keeps
  its state in DuckDB, on the day the session started), plus any of their
  sessions recorded under their username without an account, which carry no
  cost; sessions and hours count sessions that started in the window. The trend charts count prompts
  and tokens the same way, and everything else by the day a session started.
  For a range of up to 92 days, `agnes admin telemetry adoption-usage --since
  YYYY-MM-DD --until YYYY-MM-DD` lists every person's tokens, prompts,
  sessions and cost counted the same way (`--by day` for one row per person
  and day).
  The Connector activity tile, column and trend count tool calls people make
  through Claude connectors, from a public address or a Claude web or desktop
  client. People who only use a connector appear in the user table with no
  sessions and count as active users.
  Activity linked to a removed account appears under **Deleted user**.
  With the telemetry off notice switch on, a person who holds no telemetry
  token is marked **Uploads only** in Users by activity and on their own
  Adoption page: their numbers count only sessions uploaded from their
  {{ brand }} workspace, not Codex or other folders (see
  [Session telemetry](/documentation/session-telemetry)).
- [Artifacts](/admin/artifacts): how artifacts are used, exposed and
  rendered, shown while Artifacts is on. Pick a window of 7, 30 or 90 days;
  every number says what it counts and when it was read, and a gap says
  "not measured" rather than 0. **Attention** lists what needs you (a stalled
  preview queue, an unreachable artifact store, artifacts of deactivated
  owners, public links without a password or with live data, failing
  shared-data refreshes, viewer data held by the code review, failed
  previews); the same conditions show in Needs fixing on the admin overview.
  **Usage** shows totals (the same as `agnes admin artifacts usage`), recorded
  version storage (stored artifact and page versions, not the whole bucket),
  the owners by storage with their kind and state, and the publish surface
  with its coverage. **Exposure** counts artifacts by who can open them and
  lists those open outside the company, searchable by owner, email or
  artifact id (and by title when you can read every artifact); **Turn off public link** ends one
  link after you give a reason: the old link and its link words stop
  working for everyone who has them, sharing with groups, people and guests
  stays, and the owner gets your reason and can turn a new public link on. **Live data** shows data modes, data identities and the code
  review. **Reading** shows reads, visits and what was never read; visits
  are kept only as long as their retention. **Services** shows the preview
  queue now and **Retry failed previews** (at most 500 at a time, with a
  reason). You see owners, sizes and counts, never content; in these tabs a
  title shows only where Artifact handover would show it, everything else is
  "Hidden artifact". The same numbers: `agnes admin artifacts overview --section usage`
  and the `admin_artifacts_overview` tool.
  **Inventory** lists every artifact on the instance, trashed and importing
  ones included, with its title, owner, sharing, status, newest version,
  opens and readers in the window, and last activity, so you can find what
  nobody uses or what is shared too widely. Admins see every title here,
  also from the CLI or an agent and with super admin mode on, and never the
  content. The one exception is Brain pages: a Brain page you cannot read
  shows as "Hidden artifact". Search by title, owner, email or artifact id; the Filter menu
  narrows by sharing, guests, status, kind, owner, live data, opens, how
  long nothing happened and how long the artifact has been here (an
  imported artifact is new here even when its source is old); the Display
  menu orders the list. Sharing names the widest way an artifact is shared
  now (Public link, Everyone, Groups, Named people, else Private); ended
  links, grants and guests do not count, a public link of an artifact in
  Trash or while external access is off does not count, and a Brain page
  takes its reach from its Brain. **Opens** count reads in the window,
  one reader once per 15 minutes, and everyone without a sign-in on a public
  link counts as one reader; "Not recorded" means the artifact's opens are
  not being recorded (open counts are off and readership is off for it), so
  0 never proves nobody read it. Under the list you see since when reads are
  kept. **Download CSV** gets every matching artifact with the same filters,
  at most 50,000 at a time, all from one moment. **Load more** continues
  after the last row you have, so an artifact whose activity changed while
  you paged can move. Filter by owner with a user id or an exact email. The
  same list:
  `agnes admin artifacts inventory` and the `admin_artifacts_inventory` tool.
- [Data approvals](/admin/artifact-data-approvals): shown where **Live data
  decided per person** is on. Everyone an admin allowed to see the live data of
  one artifact although its service account may not serve them: the person, the
  artifact, the service account and its tables, who allowed it and until when.
  An approval that no longer holds says why, also one that a newer approval
  replaced. A title shows only where you can open the artifact. Search by person or
  filter by state. **Revoke…** takes one away; the
  person keeps the document. Allow data in the artifact's Share dialog. The same
  list: `agnes admin artifacts data-approvals` and the
  `admin_artifacts_data_approvals` tool.
- [Improvement](/admin/improvement): what {{ brand }} learned from
  conversations and proposes to change. Its Review tab lists each proposal
  with the proposed statement, where the evidence came from, who the
  knowledge reaches and its domain, the check result and the next step; opening a
  proposal shows each piece of evidence with the person and kind of source it
  came from (a chat links to its session transcript for people with Transcript access, which is audited), who decided it, and the checks with what each expects; its
  [Company memory](/admin/improvement/items) tab is the approved knowledge
  itself, with the conversations that used each item. The other tabs are
  conflicts between items, source gaps (data sources people found wrong or
  silent in conversation, which enter Review only when you promote one) and open
  knowledge questions you can answer. Open questions shows one row per
  question, with the questions that ask the same thing in different words
  folded into it (same Conversation Topic and overlapping wording), and counts
  the people and conversations behind all of them together. Open a row to read
  every wording in full, see who owns its domain, set the domain and see the
  conversations it came from. On an open question, **Draft with Agnes** opens
  the chat with the question already typed in, quoted as data, asking for a
  draft answer with sources and whether it is really a decision; nothing is
  sent or saved until you send it and answer the question yourself. Answer,
  Dismiss and Request a decision act on the whole group: one answer closes
  every wording, and a later wording joins the closed question instead of
  opening a new row, unless someone asks it again after the answer. A wording
  that does not belong there can be split out from the row's panel; to put
  questions together that were not grouped, select them and choose **Merge
  into one question**. A row marked **similar** has look-alike questions that
  were not grouped, also ones from another Conversation Topic; its panel lists
  them under Similar questions with **Merge** and **Merge all**, and nothing is
  merged until you choose to. Look-alikes include questions and source gaps
  that mean the same thing in other words, not only ones that share words. The
  same meaning match also helps {{ brand }} find open questions a stored fact
  answers. When your organization has turned on **Route open
  questions and source gaps to domain owners**, a question with no domain shows a
  **Suggested** domain, taken from the source gaps found in the same
  conversations or from the domain whose description and knowledge match its
  wording. Only admins see a suggestion: the domain owners see the question
  once you confirm it, by picking it in the panel or by selecting rows and
  choosing **Confirm suggested domains**. Questions then sort by how many people asked, then how
  many conversations, then how long they have waited; a row marked **similar**
  lists every question in the same cluster of look-alikes, so **Merge all**
  takes the whole cluster; the panel lists the source gaps that would answer
  the question; and entries that only state that something is missing ("no
  definition exists for …") move to a **Not questions** view, out of the open
  count and the domain owners' list. On the Source gaps tab, the **Status** filter
  shows Open, Resolved or Dismissed gaps, most people first. A gap that needs a
  fix at the source has **Resolve**, a knowledge gap keeps **Promote**, and
  every open gap can be dismissed, given a domain (**Set domain…**, or
  **Confirm suggested domains** for the selected gaps) or merged
  with the look-alike gaps it is marked **similar** to; a merge keeps one gap
  with the people and conversations of all of them. With **Merge only source
  gaps that are all alike** on, a group of similar gaps holds only gaps that
  are each worded like every other one in it, so two unrelated gaps are never
  marked similar because each looks like a third. The **Answers** column
  names the open questions the gap would answer. From the CLI: `agnes admin
  memory gaps list --status open|resolved|dismissed`, `domain <id> <domain>`,
  `confirm-domains <id>…` (also under `questions`),
  `merge <id> <id>…`, `resolve <id>` and `dismiss <id>`. With super admin mode on, all of this needs
  Transcript access: an admin without it sees the Open questions tab only when
  they curate a memory domain, and then reads that domain's questions without
  their conversations and without these actions, as a domain owner does. An open
  knowledge question keeps its history when
  {{ brand }} changes how it reads conversations and lists the Conversation
  Topics it keeps coming back in; `agnes admin memory questions show <id>`
  prints one question with its 200 most recent conversations and says when
  there are more, and `agnes admin memory questions merge`, `split` and
  `domain` do the same grouping from the CLI. The same review is in the CLI as `agnes admin
  memory proposals`. The list of the signals themselves
  (`agnes admin memory signals list`) quotes people's words, so with super admin
  mode on it needs Transcript access. Its [Loop health](/admin/improvement/health) tab shows
  whether each memory job runs, what memory costs, and what became of the
  memory signals session analysis found in conversations: the ones
  stored as signals or as open knowledge questions, the ones dropped with the
  reason (for example a quote that is not the person's own words), the ones
  waiting for a retry or given up after repeated failures, and those captured
  before each one's outcome was recorded, which together add up to the number
  found. It also lists the open memory proposals whose conversation evidence no stored
  signal backs any more; review them before you set the memory approval policy
  to `auto` (`agnes admin memory pipeline`). Improvement has five tabs: conflicts are a view of Review
  (Filter → Action → Resolve conflict, which adds an Items involved column;
  settled ones are under Applied and Rejected), and Loop health and Impact are
  one [Health & impact](/admin/improvement/health) tab with an "Is it running"
  and an "Is it helping" section under one 7, 14 or 30 day window. "Is it helping" counts the items
  behind the conversations an item reached, so the two numbers agree; a Theme, Category or Topic shows its
  success rates only when both sides have at least 10 conversations, and counts otherwise. Where
  conversations an item reached succeeded at least 15 points less often than ones it didn't, a warning names
  the place, links its open Topic Finding and the items that reached it. On a Category or Theme the gap
  must also hold inside its Topics, weighted by the conversations an item reached, so a place isn't flagged
  only because items reach its harder Topics more often. This is not a measure of effect,
  since who an item reaches isn't random, but it is where to look for an item that is wrong or out of date.
  Both sides count only conversations a person
  started that ran at least one turn. Scheduled, delegated and API runs and notification feeds are left
  out, because they reach different items, or none, and succeed at different rates for reasons unrelated
  to memory. The note under "Is it helping" says so.
  With **Memory use report** on, `agnes admin memory use-report` shows, for each approved item, how many
  conversations it was loaded into, how many searched for it and how many answers cited it, the context it
  cost, and candidate misses: conversations where it may have applied but was neither loaded nor cited.
  Candidates are a starting point to look at, not a confirmed count. Searched and cited are told apart only
  in chat, and the searched, cited and candidate numbers need transcript access.
  With **Memory use judge** on, a super admin can check those numbers with a model:
  `agnes admin memory use-judge --max-usd 2` (a cap from 0.01 to 50 US dollars) says how many calls a run would make and what they cost at most,
  and adding `--confirm` starts it. The run stops before it would pass the cap, reads only each
  conversation's summary and final answer, never a private conversation, and changes nothing in memory.
  `agnes admin memory use-judge-result JOB_ID` shows, per item, how often it applied and was used when it
  was loaded, and how many candidate misses the model confirmed.
  The reviewer table and the Approved number count what a person decided apart from what was approved or
  closed automatically. Memory domains are shared with groups on
  [Access](/admin/access) and created, renamed, deleted and restored with
  `agnes admin memory-domain`. See
  [Knowledge and memory](/documentation/corporate-memory).
- [Session analysis](/admin/session-analysis): what people use {{ brand }}
  for and how it went. The Overview tab opens with **Needs attention**: up to three open Topic Findings, then the
  worst problems in the window, source and Started by, Person and Agent filters
  you chose (a Category that succeeds far less often than the rest, the most
  common failure, and frustrated or unhappy people), each linking to the
  conversations behind it. **Run now** starts a paid run, so it asks first and gives
  an estimate of the analysis cost. The page header shows how many sessions are waiting
  to be analyzed. Beside the success rate, **model opinion only** says how many
  verdicts rest on the model's reading alone, with no feedback, outcome or
  recorded error behind them. With the `brain_use_metric` switch on, the
  Overview tab also shows **Brain definitions**: of the conversations where a
  metric, glossary entry or organisation memory item from the Brain applied,
  the share where the answer used it without a problem, the task succeeded and
  the person did not react negatively (**Used and accepted**), split by kind.
  Only conversations analysed while the switch is on count. A failed conversation in
  which the assistant rightly withheld what was asked (someone's private
  information, a credential, or something your rules forbid) is a **Correct
  Refusal**: it leaves the success and failure rates, the Analyzed tile says how
  many were not counted, and the Outcome filter lists them. Each analysed chat
  conversation also records {{ brand }}'s own errors found in it (Failure
  Signatures), with no AI call. Conversations analysed before that was recorded
  get theirs when you start the backfill by hand: `POST /api/jobs` with
  `{"kind": "session-failure-signatures-backfill"}` (add
  `"payload": {"limit": 5000}` to take more than 1,000 conversations a run).
  Each run continues where the last one stopped and reports how many
  conversations it checked, how many had moved on since they were analysed, and
  how many are left. A missing source or an
  access the person should have had still counts as a failure. Each check is one
  small AI call on the conversation's stored summary; `agnes admin session-analysis
  correct-refusals` shows the labels and the cost without storing them, and
  `--store` saves them. The automatic check covers only conversations analysed
  after it first ran; older ones are checked only when you run `--store`.
  Conversations are grouped into Conversation Themes and
  Conversation Categories that {{ brand }} discovers from your own
  conversations, shown as **Themes** and **Categories** on the page; select a
  Category to read its conversations. The Categories table shows what each one
  costs in tokens, money and tool errors. Select a row under **Why conversations
  failed** or **Sentiment** to read those conversations. Conversations that are not in a
  Category yet are counted as **Unplaced**. Until the first grouping has been
  placed in Categories, the page shows **No Conversation Categories yet** with
  the reason (for example that **Group conversations into topics** is off under
  [Instance settings](/admin/server-config)). `agnes admin sessions list
  --category` takes a Category's name or id. A chat conversation is analysed
  once it has had no new message for 5 minutes. Setting
  `session_analysis.quiet_minutes` raises that, up to 24 hours: a conversation that pauses and resumes is then analysed
  once instead of once per burst, and a fresh chat shows up in this page, and
  yields memory signals, that much later.
  To read success rates without automated runs, use **Started by**. It splits conversations into **People**,
  **Automated** (a schedule, webhook, delegation, workflow or task started it)
  and **API** (a call with an access token, which can be a person or a
  script). A scheduled conversation someone then replied to counts under
  **People**, and so does anything with no recorded run, including uploaded
  sessions. A **Filter** beside the window chooses **Started by**, **Person**
  and **Agent** for the whole page, and Overview gains a **Started by** table.
  Private conversations stay out of all of it. These filters change the tiles,
  trend, Themes, Categories, the failure, sentiment and corpus tables and the
  list; the Conversation Taxonomy table, Topics, tools and Audit still count
  every conversation, and say so while a filter is on.
  A conversation's panel shows **How the run ended**, from its latest agent
  run. **unknown** means the run recorded no reason, which is common and not a
  problem by itself. A run recorded as stopped, for example by a time or budget
  limit, counts as a technical failure whatever the model concluded. It costs no AI call and applies to conversations
  analysed from then on; a thumbs up or down still decides first.
  An agent's task run (a handoff, or a scheduled task picking its work back up) hands its result to the
  task's topic, so its own conversation often shows only the message that started it. When such a run
  delivered its result, the model is shown that result as the run's last answer and judges the run by it;
  a run that failed after delivering still counts as a failure. The result is read only once the topic has
  been checked for sensitive content, and until then the run waits. Conversations analysed before this
  change keep their verdict: their panel says the model was shown the conversation differently, and
  **Re-extract now** analyses them again, one AI call each.
  `agnes admin session-analysis status` shows whether analysis is on, its
  model and schedule, and how many sessions are waiting, with how long the oldest
  has waited. A session waits once it has had no new event for 30 minutes. If
  the number grows from one day to the next, the schedule does not keep up:
  run it more often, or raise the number of conversations per run.
  It also shows how many changed sessions were skipped as unchanged in the
  last 7 days: a session that got new events but would send the model the
  same text as before is recorded without a new AI call, so it costs nothing.
  Company Memory takes a chat conversation's Memory Signals once, and again
  only when the conversation continues. After you re-analyse a conversation
  that has not changed, its new Memory Signals stay out of Company Memory.
  An admin with Transcript access can send them with
  `POST /api/admin/session-analysis/facets/chat/{thread_id}/capture`. It runs
  the same capture Company Memory runs on its own and answers `stored`, or
  `unchanged` when nothing was written: the capture failed or ran out of time,
  or a newer capture of the conversation came first. Trying again is safe; a
  conversation that has continued since is refused. Memory Signals Corporate
  Memory already used stay used. Each call spends a few AI calls. Improvement
  proposals that come out of it are checked and approved under your Corporate
  Memory settings like any others, which can mean without anyone reviewing them
  first.
- [Issue reports](/admin/issues): problems people reported, their
  conversation, status and who holds each one. While session analysis is on,
  {{ brand }} also files a report here when the same one of its own errors or
  the same failing tool comes back across several people's conversations. An
  action that changes something and was refused because nobody could approve
  it is not filed: that refusal is how unattended runs are meant to behave.
  Without a support tracker configured, these reports stay here; an issues
  webhook, if one is set, still gets its short summary. How reports
  reach your teams or a support team, which settings to turn on and what to
  agree with your operator are in
  [Admin guide: setting up issue reporting](/documentation/admin-issue-reporting).
- [Topic Findings](/admin/improvement/findings): while session analysis is on,
  {{ brand }} checks each Conversation Topic and Category once a day and
  lists the ones that need attention on the **Topic Findings** tab of
  Improvement: work there succeeds much less often than elsewhere, people
  keep running into knowledge nobody wrote down, or people keep teaching or
  correcting the assistant. A finding closes itself once the problem has
  stayed away for the whole check window (30 days by default), and
  **Dismiss** takes one off the list. A Category isn't listed when one of its
  Topics already holds the same finding with the same count. A finding never
  changes anything on its own. While it is on, **Open questions** shows each question's
  Conversation Topic and lists questions from a flagged Topic first, and a
  memory proposal shows its Topic and, when people there keep teaching the
  assistant, says so for the reviewer. `agnes admin session-analysis
  findings list` lists them with sample conversations; its `--node` takes a
  shortened node id only while **Show the Conversation Taxonomy on the page**
  is turned on, and a full node id either way.
  With **Flag agents that need attention** also turned on, the same tab lists
  named agents whose conversations succeed much less often than everyone
  else's on the same Topics, and says whether each one is ready for a change
  to the agent's instructions: its failures span several Topics, come from at
  least three people with no one person behind more than a third of them,
  no knowledge or skill proposal on the same conversations is still waiting,
  and its instructions can be edited. Private conversations are never
  counted. Nothing is changed yet; `--level agent` lists only these.
- Skill proposals: if you also turn on **skill proposals** under session
  analysis in [Instance settings](/admin/server-config), {{ brand }} reads
  each Topic where work keeps failing and decides whether a missing
  procedure is the cause. When it is, it drafts a skill, or an update to a
  skill your marketplace or the Store already has, and lists it on
  [Improvement](/admin/improvement) with the other proposals, marked
  **Skill**. The drafter is told to leave out names and personal details; it
  removes email addresses and phone numbers and refuses a draft that copies
  conversation text, but read each draft before you keep it. A draft is
  never applied automatically. If you also turn on **checking and publishing
  drafted skills**, each draft is first tried on your default assistant with
  and without the skill, inside the daily check budget. Then **Approve…**
  does one of three things:
  - a new skill is published to the Store as an organisation skill once the
    Store's safety review passes. Anyone can find it there, and it is
    installed for the groups you pick;
  - an update to a Store skill becomes a new version under review, once the
    Store's safety review passes;
  - an update to a skill in a curated marketplace is shown with its file path,
    for that marketplace's maintainers to apply.

  A draft whose checks made something worse can only be rejected. The
  **Skill** column on the Topic Findings tab says what was decided for
  each Topic and why. `agnes admin memory proposals list --target skill`
  lists the drafts.

### Weak search results

Search returns only results that match the question; a question with no match in your documents returns an empty result with the usual hint. A document passage is kept when its match score on the query's content words reaches `knowledge.retrieval.min_lexical` (default 0.3; a passage with every query word once scores 0.5, so keep it below 0.5) or when its meaning is close enough (`knowledge.retrieval.min_cosine`, default 0.5 with the bge-m3 model and 0.58 with bge-small). A passage that has no stored vector yet (ingested before semantic search was on, or still waiting for the re-embedding after a model change) is kept when it contains any of the query's content words, the same rule as on an instance without semantic search. Question words such as "what" or "the" do not count as a match, and each result shows its own score. Offline search on a laptop (`agnes search --local`) does not apply this floor and keeps returning every candidate. Both values are under [Instance settings](/admin/server-config) (Knowledge & memory). Lower them if people miss documents they expect; raise them if unrelated results still show up. Raising them does not affect passages without a stored vector; once re-embedded, those follow both values like every other passage. Changes apply on the next search.

### Memory search without embeddings

Loop health shows **Memory search: Keywords only** when embeddings are unavailable: either the embeddings add-on is missing from this server, or its model failed to load. Memory still works, but search matches words rather than meaning, and Impact compares with all conversations instead of conversations in the same topic. The standard {{ brand }} image includes the add-on, so if you run it, look in the server log for the model failing to load (for example an unavailable model cache). A custom build without the add-on needs the standard image. Also check that **Group conversations into topics** is on under [Instance settings](/admin/server-config); Impact needs a finished topic grouping run as well.

### Browsing and curating the Conversation Taxonomy on the page

Turn on **Show the Conversation Taxonomy on the page** under Session analysis in
[Instance settings](/admin/server-config) to see the whole Conversation
Taxonomy on [Session analysis](/admin/session-analysis):

- **Themes** lists each Theme with its conversations, share and success,
  plus **Unplaced** on its own line. Select a Theme for its detail, or
  **Unplaced** for those conversations. Probe and test conversations are
  counted under **Analyzed** and never placed.
- **Conversation Taxonomy** groups every Category under its Theme. Open a Category to see
  its Topics. Each row covers the window you chose: conversations, share of
  the placed conversations, success, the share of failures where the assistant answered badly rather
  than something breaking, and memory signals per conversation. It also shows
  how success moved week by week over the range you pick under **Success over
  time** (the last four weeks unless you choose otherwise). A rate shows its count, such as
  "62% · 8 of 13". Below 10 conversations you see only the count, "3 of 8", and
  a trend counts only weeks with at least 10, otherwise it reads **Too few**.
  A Topic with no Category sits under **Not in a Category yet**, and its
  conversations count under **Unplaced**.
  Type in the search box to find a Category or Topic by name.
  The ⋯ menu rebuilds the Categories and Themes, or regroups the
  conversations into Topics from scratch. Above the table, the counts of
  placed, Unplaced and probe and test conversations cover every analyzed
  conversation, not just the chosen window.
- **Topic names** stay as they are while a Topic still fits. With **Recheck Conversation Topic names against their
  conversations** on in server settings (off by default), a Topic whose conversations no longer match its name is
  asked about after each refit, at most five per refit, and renamed if the name no longer fits. A name you set yourself
  never changes, and each automatic rename is recorded in the Topic's history. The same setting lets routine refits add
  new Topics that last, each of which costs one naming call.
- **What changed** lists Topics that appeared, split, merged, went quiet or
  were retired, and every admin edit, since the date you pick (a week ago by
  default).
- Selecting a Theme, Category or Topic opens its detail: health, failure
  types, memory signals and, with company memory on, success with and without a memory item (with counts; not a measure of effect, because who an item reaches isn't random and an item reaching a conversation doesn't mean it was used), all for the chosen window, then what it
  contains, its conversations count all time, its most typical
  conversations from all time with a link to its conversations in the chosen window, and its history. Its ⋯ menu renames,
  moves, merges or retires it. Each asks you to confirm and is recorded with
  your name.
- In that detail, each failure type, memory signal and **Reached by a memory
  item** count opens the conversations behind it.
- On **Conversations**, filter by Theme, Category or Topic, by memory signal or
  by whether a memory item reached the conversation, and search the labels and
  summaries. Every word you type must appear.

### Success since launch and snapshots

**Success over time** on the Overview of
[Session analysis](/admin/session-analysis) shows conversations, people and
the success rate week by week. Pick **4 weeks**, **3 months**, **Since launch**
or **All**. A week with fewer than 10 conversations is too few for a rate, so it
is left out of the line, and the tile says how many weeks that was: two
conversations in a week never read as a swing. Since launch starts on the
**Launch date** under Session analysis in [Instance settings](/admin/server-config)
(as YYYY-MM-DD), or at the first analysed conversation when it is empty. The
same range sets the trend column of the Conversation Taxonomy.

To keep a record of how adoption grew, for example at launch, after two months
and after three, turn on **Save session analysis snapshots** under Session
analysis in [Instance settings](/admin/server-config). **Snapshots** then
appears below Success over time:

- **Take snapshot** saves, as of now or of a day you pick, how many
  conversations there were and how many people had them, and the success rate,
  overall and by Theme, since the launch date and over the four weeks before.
  It holds counts only: no names of people, no conversations and no summaries.
- A snapshot of an earlier day is **back-dated**. It counts the conversations of
  that time under the Themes that exist when you take it, and says so, because
  the Themes themselves were discovered later.
- **Compare…** puts two snapshots side by side: the change in conversations,
  people and success rate, and each Theme as **New**, **Gone** or in both. A
  Theme is followed by its identity, not its name: one renamed in between stays
  one row under its later name, one merged into another or retired shows as
  **Gone**, and one that was split off or discovered since shows as **New**.
- Each snapshot's ⋯ menu exports it as Markdown, for a report, or as CSV, for a
  spreadsheet.

From the CLI: `agnes admin session-analysis history --range launch` shows the
weeks, and `agnes admin session-analysis snapshots list`, `take --label
"Two months in" [--as-of YYYY-MM-DD]`, `show <id>`, `compare <earlier> <later>`
and `export <id> --format markdown|csv` work with snapshots. Admin agents read
both through the `admin_session_analysis_history` tool; taking a snapshot is
CLI and web only. Snapshots need an instance that keeps its state in Postgres.

### Curating the Conversation Taxonomy (technical)

[Session analysis](/admin/session-analysis) groups conversations into
Conversation Topics and names them, then groups Topics into Conversation
Categories and Categories into Conversation Themes. Names and groups are
written by the model, so an admin can correct them from the CLI:

- `agnes admin session-analysis taxonomy list` shows the tree with
  conversation counts, plus how many conversations are Unplaced and how many
  are probe and test traffic. `show <id>` shows one node with its member
  conversations, and `events --since <YYYY-MM-DD>` shows what changed.
- `rename <id> "<name>"` renames a node and pins the name, so later naming
  runs keep it. `move <topic> <category>` and `move <category> <theme>`
  change where a node sits. `merge <id> <into>` folds one node into another
  at the same level. `retire <id>` removes a node; its conversations are
  placed again after the next topic grouping.
- `rebuild` regroups the Categories and Themes in one pass and keeps pinned
  nodes where they are. `refit` regroups the conversations into Topics from
  scratch.

Every change is recorded with the admin who made it, both in the
taxonomy's own history (`events`) and in the [Audit log](/admin/activity).
The taxonomy needs an instance that keeps its state in Postgres and **Show the Conversation Taxonomy on the page** turned on; otherwise these commands answer that the feature is unavailable (`refit` works either way). Node ids can be shortened to their first characters. Admin agents read the
same tree and history through the `admin_session_taxonomy` tool, without
the member conversations.

## Best practices

- **Finish the chain before inviting people.** A person who signs in to an
  empty Library rarely comes back. Check the setup checklist on the
  [admin overview](/admin) first.
- **Settle the address before people share links.** If the instance should
  answer on your organization's own domain, move it there before anyone
  shares an artifact or data app link; see [Admin guide: serving your
  instance on your own domain](/documentation/admin-custom-domain).
- **Start small.** Register the tables for one team's real questions, ship
  one well-described package, and grow from what people ask for.
- **Prefer remote or server-only for very large or sensitive tables.** Only
  copy to laptops what analysts genuinely need offline.
- **Load metric definitions early.** Without them, the agent has to infer
  how a metric is calculated from the columns.
- **Verify as a real person.** Use **Simulate a person** on
  [People](/admin/users) before you tell anyone their data
  is ready.
