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
such as failing syncs, items waiting for review, and the corporate memory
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
and share. You can stop after any step and come back later.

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
| SharePoint | Documents become Library collections, scoped per folder. A change notification from the drive starts a crawl only when the change can touch a scoped folder, and crawls started this way are spaced at least `extraction.webhook_min_interval_s` seconds apart (default 300, `0` for no spacing), set in [Instance settings](/admin/server-config). A crawl that lists a folder from scratch (the first crawl, a resync) also removes the documents whose files were deleted in SharePoint. Every reader of a collection can also reindex one of its folders from the Library; that runs apart from the background sync and never interferes with it, so a stuck sync still needs an admin. Under the Document read model only a reader who can also open the folder in SharePoint may reindex it, and reindexed files stay hidden until the next permission check. Once a permission walk has been started for the connection, a reindex's Graph calls share the connection's rate budget with the permission walk and refresh. Each folder's access mode is **manual**: you grant the collection to groups. The **mirrored** mode, which copied SharePoint permissions, can no longer be chosen for a folder, because switching to it removed the folder's documents; a folder that is already mirrored keeps working and can be switched to manual. Removing a SharePoint connection also removes its document permission data and the collection grants the permission sync created. Its collections that hold documents stay in the Library: under the Collection read model the groups you granted them to keep reading them, under the Document read model only admins do. Delete them in the Library when you no longer need them. Its empty collections are deleted. A collection another SharePoint connection still uses is left as it is |
| Jira | Real-time updates via webhooks. Site, account, project and refreshed fields in [Instance settings](/admin/server-config), API token and webhook secret in its Jira secrets card |
| CSV and other files | No connector. Upload the file in the [Library](/library) (**Add**, **Upload files**) or from **CSV / files** in **Add data**. A CSV or Excel file becomes a table you can add to a data package |

Each source card on [Data sources](/admin/data-sources) shows the source's
sync status. The **Sync** cell links to the run log. Credentials for data
sources are kept encrypted in [Instance secrets](/admin/datasource-credentials).

When you edit a Keboola table on [Tables](/admin/tables), **Test connection**
checks the Keboola project selected in that window, using the token stored for
that project. Only the **Instance-level Keboola (legacy)** choice checks the
instance-wide token.

The project picker opens on the table's own project. A table registered
without a project opens on **Instance-level Keboola (legacy)**, because that is
the project its sync reads. When your instance's main data source is not
Keboola, Discover cannot browse that instance-level project; pick a Keboola
project to discover its tables.

A failed rebuild of a remote table is shown as an error on [Tables](/admin/tables) and included in the sync run errors and operator alert. This applies to both storage modes. A later successful rebuild clears the table error.

## 2. Register the tables you want

A source can hold thousands of tables. Only the ones you register are
managed and synced, and appear in analysts' catalogs. That keeps sync time,
storage and the catalog under control.

You can choose tables in the **+ Add source** flow, or open
[Tables](/admin/tables) to see every registered table. On Tables you can
register more, and set each table's query mode and sync schedule. There are
three kinds of table:

- **Synced copies** (query mode `local` or `materialized`): the server keeps
  a copy on a schedule, and analysts can copy it to their laptops with
  `agnes pull`.
- **Live** (query mode `remote`): every query goes straight to the source
  and nothing is copied. This suits very large tables.
- **Server only**: a synced table that can be queried but is never copied
  to laptops. A row or column access policy can only be attached to a live
  or server-only table.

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

People on those domains who have no password cannot give themselves one: **First
Time? Sign Up** takes them to sign-in, and **Forgot Password?** sends them no link.
Anyone who already has a password keeps it. If Google or Microsoft refuses someone
who should get in, and password sign-in is on, choose **Send reset link** on
[People](/admin/users) so they can set a password. That is not available for an
account managed through Google groups or an address that SSO applies to, so fix
their access at the identity provider instead. A reset link you sent before this
change has to be sent again.

Every account joins the **Everyone** group automatically. Everything else
reaches a person only through the groups they belong to.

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
  source stays until then.
- **Semantic layer health.** [Semantic layer](/admin/semantic-layer) shows
  how complete and healthy the definitions are, for example which sources
  are still missing metrics or a glossary, and whether any sync failed.
- **What analysts see.** [Definitions](/semantic-layer) is the page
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
- [MCP sources](/admin/mcp-sources): offer external MCP servers and their
  tools to people. **+ Connect an MCP server** opens a builder: describe the
  server in the conversation on the left and it fills in the configuration on
  the right, which you can also edit by hand — **Connection**,
  **Authentication**, **Tools** and **Access**. **Check connection** reads the
  tools the server offers; read-only tools arrive on, tools that write or are
  not marked arrive off. Groups you add get the read-only tools you turned on;
  tools that write stay admin-only until you allow them per tool on the source
  page. **Register** saves the source and opens its page, or its sign-in page
  for a service that signs people in through OAuth. A service that signs each person in through
  OAuth needs the instance's public URL first: set `public_url` under
  **Server** in [Instance settings](/admin/server-config).
  A server added by URL that signs people in through OAuth is registered
  without a connection check, because it answers only to a signed-in account.
  It is shared with **Everyone** as soon as it is registered: everyone sees it
  under Settings › Connections, can sign in with their own account, and gets its tools
  as they are added, except tools that change data, which stay off until you
  allow them. Pick groups before saving to share it with those groups
  instead, or change them later on its edit page. **Register and sign in**
  (or **Save and sign in** when editing) registers its OAuth client and takes
  you to the service's sign-in page. When you come back, Agnes lists its
  tools and gives them to those groups; tools that change data stay off until
  you allow them per tool on the source page. If the client cannot be
  registered automatically, you land on the source page to enter it by hand.
  Google's own MCP servers (Google Calendar, Drive, Docs and Sheets) cannot
  register a client automatically, so when Google sign-in is configured
  Agnes signs people in with the instance's Google sign-in app instead and
  requests the scopes the server publishes. Before anyone connects, add the
  redirect URL shown on **Sign-in ready** to that app's authorized redirect
  URIs in Google Cloud, and enable the service's MCP API in the same project.
  Without Google sign-in you enter a client from your own Google Cloud
  project by hand, with the scopes filled in.
  To let groups use a server without choosing its tools first, give it
  **Member Access** with `agnes admin mcp source member-access set <source>
  --group <group id>`: people in those groups see it under Settings › Connections
  and can sign in straight away, and the first person to connect makes its
  tools available to everyone in the groups. Tools that change data are
  included only with `--allow-writes`.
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
  64 characters (`crm_internal`, not `crm-internal`). To register one tool
  by hand, `agnes admin mcp tool register` takes the tool's argument schema
  with `--input-schema`, as JSON or `@file.json`; without it the tool is
  offered with no arguments. The schema must be a JSON object whose
  `properties` describe each argument and whose `required` lists only names
  from `properties`; argument names may not start with `__`.
  To change a registered tool without registering it again,
  `agnes admin mcp tool update <tool_id>` takes `--mutating` or
  `--no-mutating`, `--enabled` or `--disabled`, `--description` or `--description-file`, and
  `--input-schema`; only the fields you pass change, so the tool's grants and
  its stored schema stay as they are. The change is audited with the names of
  the fields that changed.
  A tool that returns a very large result can fill a chat's context. In
  [Instance settings](/admin/server-config), switch on **Shorten oversized MCP
  tool results** and set **Largest MCP tool result** (default 100,000
  characters, at least 1,000). A bigger result from a connected MCP source is
  then shortened before the chat model sees it, and a note says so: a list
  keeps whole items with a count, any other text is cut. It is off until you
  switch it on, and a change applies to the next tool call.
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
  rescan it or download its bundle. Overriding or rescanning an item its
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
owns it, with its state, when it was last used, how often it was opened (for every
hosted app when **Count opens of artifacts and apps** is on, otherwise only when
its owner switched on usage tracking) and whose data it reads. A row's menu has
**Transfer ownership…**, which moves the app and its drafts to another person,
and **Delete…**. Transferring revokes the app's credentials, so it must be
redeployed, and an app that reads data as its owner needs your confirmation
because afterwards it reads what the new owner can reach. Both the previous and
the new owner get a notice in their Agnes inbox. When an app has collected
tables, deleting it asks whether to delete them too; left unchecked, the tables
stay in the catalog. **Remove unused apps** previews the apps nobody has used
for a number of days (90 by default) and deletes them only after you confirm,
with the same choice for their tables. The same is available as
`agnes admin apps usage|transfer|gc` and as MCP tools. These actions are for
admins only; the "Can build apps" permission does not include them.

## 8. Instance settings

[Instance settings](/admin/server-config) holds the instance's settings: feature
switches, limits and sign-in providers. Most changes apply as soon as you
save. When a change needs a restart, the save confirmation tells you and
offers a button to restart what needs it, for example **Restart scheduler
now**. Secret values are masked; re-enter a secret to change it.
A setting you have never changed follows the instance default; to go back
to it through the API, send `null` for the key; that removes your saved value
instead of storing an empty one.

Changes to sign-in or server settings, and changes to a non-empty raw HTML, SVG
or script value, need an explicit danger confirmation. API clients must send
the JSON boolean `confirm_danger: true` to `POST /api/admin/server-config`.
Text such as `"yes"` or `"true"` and numbers such as `1` are rejected with
HTTP 422 without saving.

**Backup schedules.** On a VM deployed with the Terraform module, the nightly
backup restores everything except the rows of the tables in
**Tables skipped by the quick check** into a scratch database, and reads those
rows from the dump without loading them. Also list any table that references a
skipped table through a foreign key, or the check fails on a healthy dump.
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
minute. You can restart only the workers that run one lane: `heavy` (data
syncs), `light` (scheduled maintenance), `agent` (background agent
responses) or `extraction` (document extraction). On an instance that runs
everything in one process, restarting
the worker, the API or the gateway briefly takes the whole site offline.
The card needs the Postgres app-state backend. The same actions are
available as `agnes admin process restart` and `agnes admin process
restarts`.

The Slack bot's secrets (`SLACK_BOT_TOKEN`, `SLACK_SIGNING_SECRET` and, for
Socket Mode, `SLACK_APP_TOKEN`) are saved on the **Slack bot** card in
[Instance settings](/admin/server-config) and kept only in the secrets vault;
those three environment variables are not read (`SLACK_TRANSPORT` still is).
A saved, replaced or removed secret applies without a restart. With Socket
Mode, a new app or bot token reconnects within seconds and removing either
turns Socket Mode off; the signing secret only verifies requests Slack sends
to the HTTP endpoints. How often the server rechecks the saved tokens is
`chat.slack_recheck_seconds` (default 15 seconds).

When the Cloud chat provider is `kai-agent` and its engine secret is set,
**Chat sandboxes — E2B API key** appears in the same page. Paste the E2B key
there to store it in the secrets vault; it is never shown again. The key takes
effect after the operator runs `sudo /opt/agnes/scripts/ops/agnes-kai-e2b-key-sync.sh apply` on the server
or at the next server boot. The apply restarts only the Kai engine and
interrupts any turns running at that moment. The **E2B domain** field in the
same panel picks which of the two E2B endpoints the key's team lives on,
`e2b.dev` or `e2b-juliett.dev` (EU); "Not set here" keeps the deployment's
setting. It takes effect the same way. The same settings are available as
`agnes admin kai e2b-key status|set|clear` and `agnes admin kai e2b-domain
set`. Storing the key or the domain requires the Postgres app-state backend; on a
DuckDB-backed instance the save is refused with a message saying so.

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
5.5 in the project's Vertex Model Garden. Corporate memory uses it unless
**Corporate memory → Memory model** names another model, and until it is
enabled memory runs on the session analysis model and the server log says so.

On Vertex AI the chat command line does its background work, such as naming a
session, on `claude-sonnet-4-5@20250929` unless told otherwise, and a project
that has not enabled that model answers 404 on every turn. **Chat → Advanced
settings → Model for chat background work on Vertex AI** names a model your
project has enabled, for example `claude-haiku-4-5@20251001`, and applies to the
next chat session. It is separate from the model the chat answers with. An agent
pinned to another model also needs this model listed in
`chat.agent_api_utility_models`, or the call is refused.

Each chat's agent works in its own chat sandbox. A sandbox the chat is not
using is paused and kept, so the next message resumes it where it left off,
but a paused sandbox still holds its memory. After **chat →
kai_stop_paused_after_s** seconds paused (3600 by default, `0` to keep it
paused), it is stopped instead: that releases its memory and keeps its files,
and the chat's next message starts it again, which takes a second or so longer
than resuming a paused one. **chat →
kai_max_total_sandboxes** limits how many sandboxes one host keeps, running
and paused together (20 by default, `0` for no limit). When a new chat needs
one past the limit, the sandbox paused longest is removed first, together
with the files its agent wrote; the conversation itself stays and continues
in a fresh sandbox. A running sandbox is never removed, so when every one is
in use the new chat is refused until one frees up. Lowering the limit takes
effect within seconds. `agnes doctor` shows how many sandboxes the host is
keeping against the limit. The limit applies to the `kai-agent` chat
provider when its sandboxes run on the server itself.

Several features are off until you turn them on here, for example row and
column access policies, conversation analysis and some content pages. If a
page in this guide sends you somewhere that redirects home, check whether
its feature is switched on.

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
- **Admin-set prices** gives a price to a model {{ brand }} has no built-in price
  for, such as a Gemini model, so its calls are not costed at Claude Opus rates.
  It shows while **Route AI calls by task** is on. The key is the model id and
  the value its price in USD per million tokens, for example
  `input=0.30 output=2.50 cache_read=0.03`. Leave out `cache_read` for a model
  that does not cache prompts. A model {{ brand }} already prices cannot be
  given another price.

{{ brand }} refuses a save that names an unknown workload, a tier that does not
exist, a cascade without a route, a cascade onto a model with no price (while
the switch is on, and in the save that turns it on), a price it cannot read, or a non-Claude model for a workload that only works with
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

For a route with a cascade, the view also shows how often the stronger model
had to step in (the escalation rate), what one completed call cost, and what it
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

## SharePoint read model

This applies only when you have connected SharePoint. The **SharePoint read
model** setting ("How SharePoint access is decided", `sharepoint.read_model`,
under Privacy in [Instance settings](/admin/server-config)) decides what a
person's right to read a SharePoint document is based on. It has two values.

- **`collection`** (the default): a SharePoint document is readable by
  everyone who can read the collection it sits in, as before. Nothing
  changes until you switch.
- **`document`**: the right to read is decided per document, by who may
  open it in SharePoint. A person sees a SharePoint document in knowledge
  search, collection search, file lists, previews, raw files and chat
  document links only when all of these hold:
  - they signed in with their Microsoft account through the SSO sign-in,
    and their Membership Snapshot is complete and younger than
    `sharepoint.access.max_age_hours`;
  - the document's ACL Binding is verified, and its ACL Set, read by a
    completed Permission Walk within the same limit, names them or a group
    they belong to;
  - they may read the collection it sits in. A SharePoint collection
    granted to *Everyone* means "SharePoint decides"; granting it only to a
    narrower group restricts it further, on top of SharePoint.

  A collection in which a person can read no document is not listed for
  them at all, every file count they see counts only documents they can
  read, and the SharePoint folders a collection's source names are only
  those that hold a document they can read. Documents of a library with no completed walk, or whose permission
  data is older than the limit, are hidden from everyone; the connection's
  *Document permissions* panel shows such a library as *not ready*. Search
  snippets of a collection with audience classes follow the same rule as its
  previews. In the knowledge graph an entity exists for a person only when
  they can read at least one document it comes from; otherwise it answers
  like an unknown entity, also when an admin has revealed it. Every name
  shown for an entity (search, entity pages, Library facets and the entity
  filter) comes from a document the person can read. Names recorded before
  this release know only their collection: run `agnes admin graph
  alias-provenance rebuild` once before switching, so they are matched to
  their documents; a name it cannot match stays hidden in a collection with
  SharePoint documents until that document is extracted again (the command
  reports how many). The exception is an admin signed in through the browser, or using
  a credential with full access, who reads everything; an admin's credential
  limited to the data stack is checked like anyone else's. Documents that did
  not come from SharePoint, such as uploads, stay visible to their usual
  readers. Once a library's first walk has completed, {{ brand }} keeps its
  permissions and everyone's memberships current in the background (see
  *How changes arrive* and *How membership changes arrive* under
  [SharePoint document permissions](#sharepoint-document-permissions)).

**Content built from SharePoint documents follows the documents.** In
`document` mode {{ brand }} remembers which SharePoint documents each piece of
derived content was built from, and shows it only to a person who can read
every one of them:

- a **digest** answers *not found* to anyone who cannot read all its source
  documents. When a source document leaves the digest's collections, the next
  regeneration starts from scratch instead of building on the previous text;
- a **corporate memory item** learned from conversations is delivered only to
  people who can read every SharePoint document those conversations used. A
  proposal still applies automatically under `approval_policy: auto`, but only
  once {{ brand }} knows which documents its conversations used; until then it
  waits for a curator. Items made before this release are delivered as before;
- an **agent memory note** written in a conversation that used SharePoint
  documents is loaded, listed and counted only for people who can read those
  documents. Notes from before this release load as before;
- knowledge learned from a session on an analyst's laptop, and a note written
  outside a {{ brand }} conversation (for example by Claude Code with `agnes
  memory notes add`), are delivered as before, like tables. {{ brand }} cannot see which
  SharePoint documents such a session read, so this content is not checked
  against document permissions;
- **`agnes pull`** ships knowledge packages without SharePoint content. A
  package built before the switch is refused (`sharepoint_package_withdrawn`)
  until the next packaging run rebuilds it, and `agnes pull` removes the old
  copy from the laptop.

In `collection` mode all of these behave exactly as before.

**Not everything follows the document permissions yet.** Some features,
mostly those that build something new from many documents, do not yet follow
each person's SharePoint permissions in every case:

- an agent's triggers and schedules run with the agent owner's access, and a
  Slack answer uses the access of the person who asked while everyone in the
  channel can read it;
- a chat that continues after a person lost access still has its earlier
  answers;
- memory review shows curators and admins the text of proposals and items
  without the document check, and a proposal that contradicts existing items
  copies their text into a decision request for the domain's owners and
  voters;
- a chat file saved to the Library and a file published as an artifact are
  new content with their own access: whoever saves or publishes the copy
  decides who can read it;
- admin views of conversations (session transcripts, session analysis, the
  conversation export) show document passages from tool results;
- a person who can read one document of a collection sees the collection's
  name and description in full; for a collection created from a SharePoint
  scope they carry that scope's folder path;
- an admin who paused admin mode still reads everything, unless **Paused admin
  mode also applies to reads** is on in Instance settings, in which case they
  read documents as their groups allow while the pause lasts;
- a document whose SharePoint origin is not proven follows only the
  collection rule.

**Restricted site access and restricted content discovery are not
enforced.** SharePoint Advanced Management can limit a whole site to some
groups or hide it from search. {{ brand }} cannot read either setting with
read-only consent, so it treats a site as unrestricted: a file there is
readable in {{ brand }} by everyone its own permissions name, even when the
site policy would stop them in SharePoint. Before you switch to `document`,
confirm with your tenant's IT that neither policy is used on the connected
sites.

**Custom permission levels without "Open Items" are not hidden.** A site
can define its own permission level. SharePoint may report a level without
"Open Items" as read, and {{ brand }} may then let the people who hold it
read the content. The document-permissions panel of the connection lists
every site that defines such a level; before you switch to `document`,
discuss with your tenant's IT how that level is used.

Before the switch to `document`, {{ brand }} has to know which existing
documents came from SharePoint. A background job works this out for every
document, including documents that were moved to another collection and the
files inside an archive. The first save starts that job and is refused with
`sharepoint_origin_classification_pending` while it still has documents
to go through; save again a few minutes later. A document counts as coming
from SharePoint when it was read from SharePoint, sits in a collection that is
a scope of any SharePoint connection, has no source and sits in a collection
that holds documents read from SharePoint, or is a file inside such a
document. Any other document keeps its usual readers. The save is also refused on an
instance that does not run on Postgres. Switching back to `collection` is
never refused, and saving other settings while `document` is already on is
never refused.

**What the switch to `document` starts** for every SharePoint library whose
permissions have been walked (see
[SharePoint document permissions](#sharepoint-document-permissions)),
within about 5 minutes:

- {{ brand }} starts reading the library's content changes itself from the
  current moment, and runs one extraction of the connection to pick up
  anything that changed just before, so nothing is missed;
- the connection's notification subscriptions are deleted and created again
  with permission changes included; a notification that arrives in those
  seconds is picked up by the 5-minute check. A connection that has no
  subscriptions yet gets its webhook secret and its subscriptions from the same
  5-minute check, as long as the SharePoint receiver is on and the instance has
  a public HTTPS URL; without them a warning is logged and the next check
  tries again, and permission changes arrive only through the 5-minute check
  meanwhile. A connection whose secret an admin deleted
  (`agnes admin sharepoint webhook-secret delete <connection-id>`) is left
  alone until a new secret is rotated in;
- the connection's webhook secret moves into the vault; rotating it
  afterwards no longer shows the new value.

**Switching back to `collection`** returns content to the previous path: the
subscriptions are created again without permission changes, and the first
extraction after the switch may list each library in full once, because its
place in the change list has expired by then. Documents that did not change
are not downloaded again. The webhook secret stays in the vault, and rotating it afterwards still writes the vault and does not show the new value.

## SharePoint document permissions

This applies only when you have connected SharePoint. To decide per document
who may read it, {{ brand }} reads the permissions of every SharePoint
document it holds and the group memberships of everyone who signs in with
Microsoft. In the `collection` read model it only reads and shows them;
in the `document` read model search and collection reads use them (see
above).

**What the app needs from Microsoft.** The SharePoint connection's app
registration needs read-only consent: Microsoft Graph `Sites.Selected` and
SharePoint `Sites.Selected`, both with the site role `read` on every
connected site (one grant serves both), plus Microsoft Graph
`User.Read.All`. For group changes to arrive within minutes (Membership
Change Tracking, below) it also needs Microsoft Graph `GroupMember.Read.All`;
if you granted it to the app of an Entra group source, grant it to the
SharePoint app too, or use one app registration for both. The connection must
use a certificate: SharePoint does not accept a client secret for these reads.
`agnes admin sharepoint access consent-check <connection-id>` tests each of
these and shows which one answers; once the panel below is shown, *Check consent* on the connection's
card does the same.

**Permission walk.** `agnes admin sharepoint access walk <connection-id>`
starts a **Permission Walk** of every SharePoint library the connection's
scopes cover; once the panel below is shown, *Read permissions now* on the
connection's card does the same. It lists the library once, finds every folder and file with its own
permissions, reads who may open each of them (each such list is an **ACL
Set**) and links every document {{ brand }} holds to the ACL Set that applies
to it (an **ACL Binding**). A large library takes about as long as listing it
in Microsoft Graph, for example 45 minutes for a million items. Walks run one
at a time, and nothing is walked until you start it. A walk works in short
steps of under a minute and keeps its progress, so other background jobs
run between the steps, and a walk interrupted by a restart continues where
it stopped.

**Membership snapshots.** After the first walk, {{ brand }} keeps a
**Membership Snapshot** of every person who has signed in with their
Microsoft account through the SSO sign-in: their Entra groups, the Microsoft
365 groups they own and whether their account is enabled. It also keeps the
members of each SharePoint site group. In the `document` read model a new
person gets a snapshot seconds after their first sign-in, and a sign-in with
a snapshot older than `sharepoint.access.membership_refresh_interval_hours`
renews it; otherwise a new person gets one within about 15 minutes. Each person's snapshot is renewed
once it is older than `sharepoint.access.membership_refresh_interval_hours`,
and site group members are read again every 15 minutes. A person whose
Microsoft account was deleted gets an empty snapshot at the next renewal and
reads nothing. In the `document` read model, a
library with change notifications also refreshes the site groups of its site
when a notification arrives, at most once per site every 30 seconds, so adding
a person to a SharePoint site group or removing one takes effect within about
two minutes instead of at the next scheduled refresh.
If a refresh fails, even when
Microsoft cannot be reached at all, the last complete snapshot is kept and the
failure is shown as `last_attempt_failed` under site groups and membership
snapshots.

**When the panel appears.** The *Document permissions* panel and its
buttons are on a SharePoint connection's card in
[Data sources](/admin/data-sources) only once a walk of the connection has
started (it is running or has finished) or the `document` read model is on. Until
then the card looks as before; start the first walk from the CLI as above.
`agnes admin sharepoint access status <connection-id>` shows the same
figures as the panel.

**What the panel shows.** *Document permissions* on the connection's card
lists, per library, the last walk and how long it took, the ACL Sets that
were read and any whose read failed, and how many documents are linked.
It also counts:

- **Ignored permission entries**: entries that give nobody access in
  {{ brand }}, because {{ brand }} cannot tell who they mean (a SharePoint group
  whose members only its members may see, an unknown kind of entry, or a
  permission level that does not allow opening the document). The other
  entries of the same document still count. Each one is written to the log
  with the site, library, item and permission ids; a person's login is
  masked there (`i:0#.f|membership|j***@example.com`), and the full value is
  kept with the entry. An entry of the kind `siteUser:login` is usually a
  person whose account was deleted in Entra (often a former site collection
  admin, whose entry is then on every item) or a guest who has not accepted
  the invitation yet. That person cannot open the document in SharePoint
  either, so nothing is missing. You do not need to do anything; to clean it
  up, remove the old permission or site collection admin in SharePoint.
- **Redeemed organization links**: files and folders in SharePoint whose
  organization-wide link someone has opened, the {{ brand }} documents those
  links cover (a link on a folder covers the documents that inherit its
  permissions), and how many people opened them. SharePoint keeps such people
  as readers, but its search does not show them the document, and neither
  does {{ brand }}. To give them access in {{ brand }}, share the document
  with them directly in SharePoint.
- **Custom permission levels without "Open Items"**, per site. Such a site
  is not hidden; see the warning above.
- **SharePoint documents with no binding**, among them documents that have
  no SharePoint source id, which a walk cannot find. They stay hidden once
  the `document` read model is on.
- **Readiness**: each library is *ready* once a walk has completed within
  `max_age_hours`, and *not ready* otherwise; a scope that was never walked
  is listed as *not ready* too. The panel counts the documents hidden in the
  `document` read model because no ready library covers them. A library of
  a site scope that was never walked is not listed by name, but its
  documents are counted there.

**How changes arrive.** Once a library's first walk has completed,
{{ brand }} keeps its permissions current without another walk: every 5
minutes it reads the library's permission changes and applies them to the
ACL Sets and ACL Bindings, and re-reads the permissions of every ACL Set
older than `sharepoint.access.refresh_interval_hours`, which catches what no
change list reports. A read
that failed is tried again after 10 minutes, so content hidden during a
Microsoft outage returns within about 15 minutes of the outage ending. Every
`sharepoint.access.reconcile_interval_hours` each library is also
reconciled: missed content changes and failed files are read again, and
files without a binding are looked up. While a walk saves a large library, the
update with which a change notification or scheduled read asks for a new read
of that library waits at most `sharepoint.access.drive_lock_wait_ms` for it and
is then skipped; the walk's own save
or a following scheduled read catches up later. This runs in either read model. Document content keeps arriving
exactly as before (the connection's change notifications start an
extraction) while the read model is `collection`.

When the read model is `document`, {{ brand }} also takes over the content
of every walked library and listens for permission changes: SharePoint's
change notification then reports content and permission changes, and
{{ brand }} applies both within minutes. A change of who may read a document
(a permission changed, or the document moved under other permissions) is
usually applied within a minute of the notification. A permission change on a
folder, a library or the site makes Microsoft forget {{ brand }}'s place in the
change list (see below); {{ brand }} then re-reads, first, only the
permissions on the path of the documents it serves, so the change arrives
within the notification time plus about (path sets × 5 ÷
`sharepoint.access.rate_limit_ru_per_minute`) minutes plus 10 seconds. The
connection's permission status shows the path sets of the last full refresh
and how long they took. A folder that newly stops inheriting is found either
by that refresh or by the background re-walk, whichever finishes first; when
the documents you serve sit in more than about 9,000 folders at the default
rate, the re-walk (about 45 minutes per million items) is the faster one, and
{{ brand }} then leaves those folders to the re-walk. For example, a library of
about a million items whose 330,000 served documents sit in 66,000 folders
gets a change on an already known permission root within the notification time
plus about 2 minutes, and a folder that newly stops inheriting within the
re-walk, about 45 minutes. This is the limit of read-only consent to
SharePoint.

When the app also has read access to the site through the SharePoint API,
{{ brand }} first reads SharePoint's own change log for that moment and
re-reads only the folders and documents it names, so such a change usually
arrives within a minute whatever the size of the library. It falls back to the
re-read and the re-walk described above for a change on the whole library or
site, for more than 120 changed items, or when the log cannot be read. Group
membership on the site is not in that log and keeps arriving through the
membership refresh. Every library is also re-walked once a day, which takes
about 45 minutes per million items in the background. A change of the content
itself (an edit, a new document, a document moved out of every scoped folder)
waits until `extraction.webhook_min_interval_s` (default 300 seconds) has
passed since the previous content read, so it arrives within that interval
plus about 15 seconds. The 5-minute check stays as the
backstop, so a lost notification, or a notification subscription that has
lapsed, delays a change by about 5 minutes instead of losing it. What the
switch starts is described under
[SharePoint read model](#sharepoint-read-model).

**How membership changes arrive.** In the `document` read model,
**Membership Change Tracking** reads Microsoft's list of directory changes
every 5 minutes for each connection: people added to or removed from an Entra
or Microsoft 365 group (as a member or an owner, also through a nested group),
deleted and restored groups, and disabled or deleted accounts. Microsoft
also notifies {{ brand }} of each such change, which starts that read at once.
Each person affected has their snapshot renewed 30 seconds after the read, so
a change takes effect within about 1–2 minutes, and within about 5.5 minutes
when a notification is lost. The notifications need the connection's webhook
secret and a public HTTPS address for the instance; without them only the
5-minute read runs. {{ brand }} creates and renews them by itself and removes
them when the `document` read model is switched off or the connection is
deleted. The *Document permissions* panel and `agnes admin sharepoint access
status <connection-id>` show it as *live* with the time of the last read and
until when change notifications are set up, *delayed* when a read has not
finished for 5 minutes, or *off* with the permission the app lacks. It is off
when the app has no `GroupMember.Read.All`; it turns live by itself within an
hour of the consent being granted, or at once when you run the consent check
afterwards. When it is delayed, {{ brand }} renews every linked person's
snapshot once, so a missed change still takes effect. While it is delayed or
off every admin gets one notification, *Membership Change Tracking needs
attention*, which goes away by itself once it is live again. When it is off,
and in the `collection` read model, a group change reaches {{ brand }} only
when that person's snapshot is renewed: after at most
`membership_refresh_interval_hours` plus about 15 minutes, which is about 2
hours 15 minutes at the default settings. A grant and a removal take the same
time. A change of a SharePoint site group's
members arrives within about two minutes when the library has change
notifications, and within about 15 minutes otherwise.

**Refreshing memberships now.** To apply a group change at once, renew the
snapshot by hand. For one person, run `agnes admin sharepoint access
membership-refresh --user <user-id>`; for everyone the connection reads,
*Refresh memberships now* in the connection's *Document permissions* panel or
`agnes admin sharepoint access membership-refresh <connection-id>`, which also
re-reads all site groups. People refreshed by hand go before everyone whose
snapshot is only due on schedule, and the refresh does not wait for a running
permission walk: in the `document` read model a tenth of
`sharepoint.access.rate_limit_ru_per_minute` is kept for membership refreshes,
so the person reads by their current groups within seconds.
People can also refresh their own snapshot, once a minute, with *Refresh my
access* on Settings › Access (`/settings/access`) or `agnes auth
sharepoint-refresh`.
To also cut sign-in and existing tokens at once, deactivate them in
{{ brand }} (`agnes admin deactivate <email>`).

**When Microsoft forgets the position.** If Microsoft answers that
{{ brand }}'s place in a library's change list is gone (for example after a
change to the library's own settings), {{ brand }} re-reads the permissions
of every ACL Set it knows right away and starts a permission re-walk of the
library in the background. Content changes keep arriving while the re-walk
runs; a permission change that only the re-walk can find waits for it, so for
a large library it can take as long as the first walk.

**When Microsoft cannot reach the instance.** Change notifications need
Microsoft to reach the instance's public address. An instance Microsoft
cannot reach (for example one on a private network) gets no notifications and
runs on the 5-minute check; its permission changes arrive within 5 minutes.

**Refreshing by hand.** *Refresh permissions now* on the connection's card
re-reads the permissions of every ACL Set of every walked library at once
(`agnes admin sharepoint access acl-refresh <connection>`). *Document
permissions* also shows, per walked library, the change generation
requested and applied, when permissions and content were last read, the
time since which a permission read has been failing, and the last reconcile.

**Settings** (under Privacy in [Instance settings](/admin/server-config)):
`sharepoint.access.rate_limit_ru_per_minute` (default 1,000) caps how much
of the tenant's Microsoft Graph budget {{ brand }} uses per minute, and is
lowered automatically for a while after Microsoft answers "too many
requests" — across every process only when the instance runs Redis
coordination, otherwise per process; `refresh_interval_hours` (default 2)
is how often the permissions of the known ACL Sets are renewed;
`membership_refresh_interval_hours` (default 2) is how often each person's
membership snapshot is renewed on schedule; `reconcile_interval_hours`
(default 3) is how often a full reconcile runs; `max_age_hours` (default 24)
is how old permission data may be before it counts as stale. A save is
refused when `refresh_interval_hours` or
`membership_refresh_interval_hours`, plus 20 % jitter and the 5-minute check,
is not less than `max_age_hours`.

**Relinking a Microsoft identity.** A person's account is linked to one
Microsoft identity at their first SSO sign-in. A sign-in to the same account
from another Entra tenant is refused with `sso_identity_conflict`, and so is
a sign-in from another person whose e-mail address was reused. When the
change is intended, run `agnes admin relink-identity <email>`: it removes the
link and the person's membership snapshot, and their next sign-in links the
new identity. If you move the instance's SSO sign-in to another Entra
tenant, every person who signed in before is refused until you relink them.
With super admin mode on, only a super admin can relink an identity.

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
received for a session; raw received batches are kept for 7 days.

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
  proxy that hides request ids, the transcript's model calls replace the
  ones telemetry recorded for the same session. Opening such a session shows
  the uploaded transcript, and its token totals include the calls only
  telemetry recorded; downloading it returns the uploaded file.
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
- Deleting an uploaded transcript also removes its content from a merged
  session, including the telemetry content the transcript had replaced. For
  a Codex session that is the whole session; for a Claude Code session only
  telemetry the transcript never covered remains.

### The telemetry inbox

Normally a received batch is processed while the client waits, and when that
is slow the client gives up and the batch is lost. With the `otlp_store_first`
switch on in [Instance settings](/admin/server-config), {{ brand }} instead
stores each batch first, answers the client at once and processes the batch
within seconds in the background. The place where a batch waits is the
telemetry inbox.

- `agnes admin telemetry ingest-status` (and the admin API behind it)
  shows whether the switch is on, how many batches wait and how many bytes
  they take, how long the oldest has waited, and the batches that failed,
  by reason. A waiting time that keeps growing means the background worker is
  not keeping up or is not running.
- The inbox holds at most 512 MiB of waiting batches. Above that the server
  asks the client to retry a second later until the worker catches up.
- A batch that cannot be read is answered like any other and kept as failed
  for 7 days, so it shows here instead of in a client's log. A failed batch
  is tried once more after each update of the server. Failed batches do not
  count toward the 512 MiB.
- A session marked private while its batch is still waiting is stored the
  same way as later telemetry for it: its content is erased and no raw copy
  is kept. Permanently deleting an account also deletes its waiting batches.
- Turning the switch off sends requests back to processing while the client
  waits; batches still in the inbox are processed anyway, so nothing is
  left behind.

### People whose telemetry went quiet

A person can run `agnes telemetry enable`, see it succeed, and still send
nothing, for example when the helper that adds their token to Claude Code's
requests cannot start on their machine. With the `quiet_telemetry` switch on
in [Instance settings](/admin/server-config), the
[Telemetry](/admin/telemetry) page shows a **Telemetry gone quiet** section:
everyone who holds a telemetry token minted before the quiet window, had a
Claude Code or Codex session uploaded within it and from whom no telemetry
arrived in it, with when their telemetry last arrived (None retained when none of
their retained sessions carries telemetry)
and when their last session was uploaded. Using the CLI alone does not count. The
window is 24 hours; change it with `session_telemetry.quiet_after_hours`.
The person sees the same in `agnes telemetry status`, with what to check.

Being listed shows that a session was uploaded while no telemetry arrived, not
why: telemetry switched off, a broken helper or a blocked network all look the
same. Use the list to ask, not to conclude.

### Is session telemetry arriving?

With the `telemetry_health` switch on, the menu of the
[Telemetry](/admin/telemetry) page opens **Telemetry health**: whether the
receiver refused requests, how close it is to its limit, how far the usage
reports are behind, and who is covered, for the last hour, 24 hours, 7 or 30
days. It says what it cannot see and never claims that nothing was lost. See
[Sending your Claude Code and Codex sessions](/documentation/session-telemetry).

### From the CLI (technical)

- `agnes admin telemetry ingest-status`: when the last batch arrived,
  session counts, how many sessions are unassigned or claimed, and the
  telemetry inbox (see below): batches waiting, how long the oldest has
  waited, and failed batches by reason.
- `agnes admin telemetry identities [--unassigned]`: the client
  identities seen through shared tokens.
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

The same actions are in the admin API under `/api/admin/telemetry/ingest`,
`/api/admin/telemetry/identities`, `/api/admin/telemetry/quiet` and `/api/admin/telemetry/health`.

## After setup: keep an eye on things

- [Audit log](/admin/activity): every admin action and every action that
  changes a user's setup. It is also where to look for what failed today.
  With super admin mode on, reading the audit log of everyone needs Audit log
  access, which only a super admin grants (see [Admin guide: people, groups and
  access](/documentation/admin-access#super-admins-content-admins-and-the-two-rights)).
  Queries on internal tables record the session and agent identifiers, the
  agent owner and caller, or the data-app viewer. Shared chat sessions record
  the session instead of naming one participant. Restricted sessions still
  receive no internal rows.
  An agent session's scope entry is written when the session starts. It
  names who started it and, for an agent shared with them, what that
  person's session could reach at that moment. A session someone starts with
  their own default agent writes no entry while that agent is not limited in
  any way.
- [Telemetry](/admin/telemetry): tool, skill and agent use, query activity
  and AI cost. Pick a time window, search the events, or narrow them by
  user, tool, source and event type; each filter shows how many events it
  would leave. The summary tiles filter too: Distinct users and Distinct
  tools group the usage by user or tool, and Error rate shows only failed
  tool calls. Usage is grouped by day, user, tool, source or reference, or
  shown as raw events; click a row to filter by it. Long results are paged,
  newest first, up to the first 50,000 events; narrow the filters to reach
  older ones. The Cost tile follows only the window and the user filter.
- [Analyst sessions](/admin/sessions): Claude Code and web chat
  transcripts, with cost and outcome, to review how people actually use
  {{ brand }}. The User, Model and Tag filters have a search box: type
  part of a name to narrow the list. With super admin mode on, this page and
  Session analysis need Transcript access, like every other way of reading
  other people's conversations.
- [Adoption](/admin/adoption): who is using {{ brand }}, and how often.
  Its windows are calendar days in UTC: Today, the last 7 and the last 30.
  Tokens, cost and prompts are the ones each person sees on their own
  Activity page, counted on the day they happened (on an instance that keeps
  its state in DuckDB, on the day the session started); sessions and hours
  count sessions that started in the window. The trend charts count prompts
  the same way, and everything else by the day a session started.
  The Connector activity tile, column and trend count tool calls people make
  through Claude connectors, from a public address or a Claude web or desktop
  client. People who only use a connector appear in the user table with no
  sessions and count as active users.
- [Improvement](/admin/improvement): what {{ brand }} learned from
  conversations and proposes to change. Its Review tab lists each proposal
  with the proposed statement, where the evidence came from, who the
  knowledge reaches and its domain, the check result and the next step; opening a
  proposal shows each piece of evidence with the person and kind of source it
  came from (a chat links to its session transcript for people with Transcript access, which is audited), who decided it, and the checks with what each expects; its
  [Corporate memory](/admin/improvement/items) tab is the approved knowledge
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
  merged until you choose to. With super admin mode on, all of this needs
  Transcript access: an admin without it sees the Open questions tab only when
  they curate a memory domain, and then reads that domain's questions without
  their conversations and without these actions, as a curator does. An open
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
  to `auto` (`agnes admin memory pipeline`). With the `improvement_five_tabs`
  switch on, Improvement has five tabs instead: conflicts are a view of Review
  (Filter → Action → Resolve conflict, which adds an Items involved column;
  settled ones are under Applied and Rejected), and Loop health and Impact are
  one [Health & impact](/admin/improvement/health) tab with an "Is it running"
  and an "Is it helping" section under one 7, 14 or 30 day window. Memory domains are shared with groups on
  [Access](/admin/access) and created, renamed, deleted and restored with
  `agnes admin memory-domain`. See
  [Knowledge and memory](/documentation/corporate-memory).
- [Session analysis](/admin/session-analysis): what people use {{ brand }}
  for and how it went. Conversations are grouped into Conversation Themes and
  Conversation Categories that {{ brand }} discovers from your own
  conversations, shown as **Themes** and **Categories** on the page; select a
  Category to read its conversations. Conversations that are not in a
  Category yet are counted as **Unplaced**. Until the first grouping has been
  placed in Categories, the page shows **No Conversation Categories yet** with
  the reason (for example that **Group conversations into topics** is off under
  [Instance settings](/admin/server-config)). `agnes admin sessions list
  --category` takes a Category's name or id. A chat conversation is analysed
  once it has had no new message for 5 minutes. With **Use a longer wait after
  the last message** on, **Wait after the last message** under Session analysis
  in [Instance settings](/admin/server-config) raises that, up to 24 hours: a conversation that pauses and resumes is then analysed
  once instead of once per burst, and a fresh chat shows up in this page, and
  yields memory signals, that much later.
- [Issue reports](/admin/issues): problems people reported. If you turn on
  **failure_issues** under session analysis in
  [Instance settings](/admin/server-config), {{ brand }} also files a report
  when the same tool keeps failing, or the assistant keeps being unable to do
  something in the same Conversation Topic, across several people's
  conversations. Such a report is from
  `system:session-analysis`, links each conversation on
  [Session analysis](/admin/session-analysis), and gets a comment when more
  conversations fail the same way. When your instance sends reports to a
  support team, these go to that team too. If you turn on **issue_triage**
  in [Instance settings](/admin/server-config), you can decide which
  reports reach that support team: `agnes admin issue rubric set` saves a
  rubric of responders (one of your groups, or the support team) and the
  coordinators group that takes every report nobody else does. While the
  rubric is on, a new report waits until it is assigned, and only a report
  assigned to the support team is sent there. Agnes reads each new report
  against the responders' descriptions with your instance's AI key, and a
  report it is unsure of, or cannot read, goes to the coordinators. The
  model and how sure it must be are **issue_triage** settings in Instance
  settings. Reports filed before you switched the
  rubric on are sent as before. A report sent to the support team also
  tells them which responder triage picked and, when one of your people
  reassigned it there, that person's name, when they did, and when the
  report was filed; never a reason or an email address.
  **Issue triage** in the Issue reports menu
  shows how many open reports each team has and how long the oldest has
  waited, the reports still waiting for triage, and how often triage was
  unsure or failed over the last 7 days (also `agnes admin issue
  triage-health`). Below that, **Responder history** shows, for a period you
  pick, how many reports each team and the support team received, passed on,
  declined or had withdrawn, and resolved, and every move with who made it
  and when; search the moves by report title or `#number`, and filter them by
  team or by kind of move (also `agnes admin issue triage-history`).
- [Topic Findings](/admin/improvement/findings): if you turn on **findings**
  under session analysis in [Instance settings](/admin/server-config),
  {{ brand }} checks each Conversation Topic and Category once a day and
  lists the ones that need attention on the **Topic Findings** tab of
  Improvement: work there succeeds much less often than elsewhere, people
  keep running into knowledge nobody wrote down, or people keep teaching or
  correcting the assistant. A finding closes itself once the problem has
  stayed away for the whole check window (30 days by default), and
  **Dismiss** takes one off the list. A finding never changes anything on
  its own. While it is on, **Open questions** shows each question's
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

### Hide weak search results

By default, search returns the best few results even when none of them match: the weakest result of each source shows a score of 0.0, the strongest shows 1.0, and a question with no match in your documents still returns a full page. Turn on **Hide weak search results** under [Instance settings](/admin/server-config) (Knowledge & memory) to return only results that match. A document passage is kept when its match score on the query's content words reaches `knowledge.retrieval.min_lexical` (default 0.3; a passage with every query word once scores 0.5, so keep it below 0.5) or when its meaning is close enough (`knowledge.retrieval.min_cosine`, default 0.58). Question words such as "what" or "the" no longer count as a match, and each result shows its own score. A query that matches nothing now returns an empty result with the usual hint. Offline search on a laptop (`agnes search --local`) does not know this setting and keeps returning every candidate. Lower the two values if people miss documents they expect; raise them if unrelated results still show up. Changes apply on the next search.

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
  its Topics. Each row shows conversations, share, success, how success moved
  over the last four weeks, the share of failures where the assistant
  answered badly rather than something breaking, and memory signals per
  conversation. Type in the search box to find a Category or Topic by name.
  The ⋯ menu rebuilds the Categories and Themes, or regroups the
  conversations into Topics from scratch. Above the table, the counts of
  placed, Unplaced and probe and test conversations cover every analyzed
  conversation, not just the chosen window.
- **What changed** lists Topics that appeared, split, merged, went quiet or
  were retired, and every admin edit, since the date you pick (a week ago by
  default).
- Selecting a Theme, Category or Topic opens its detail: health, failure
  types, memory signals and, with corporate memory on, its Impact, what it contains, the conversations nearest its
  centre with a link to its conversations in the chosen window, and its history. Its ⋯ menu renames,
  moves, merges or retires it. Each asks you to confirm and is recorded with
  your name.
- On **Conversations**, filter by Theme, Category or Topic, and search the
  labels and summaries. Every word you type must appear.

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
