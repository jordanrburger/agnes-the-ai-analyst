---
title: "Admin guide: the directory"
summary: How to import where people sit in the company, what the import file holds, how a plan is checked by guards, applied and reverted, how to refresh it from a job, how to check what people and the Activity center see, and how to keep it current.
section: For admins
order: 22
audience: admin
requires: directory
---

The directory is what {{ brand }} knows about where people sit in the company:
each person's unit and the units above it, who they report to and their title.
You import it from the system that knows your organization, usually HR. Once
it is in, everyone signed in can look up one person or one unit from the CLI,
the chat agent can answer who someone's manager is or who is in a unit, and
the [Activity center](/me/activity) leaderboard can group people by unit
instead of by group.

The directory describes the organization. It never changes who may reach
what: access still comes only through groups ([Admin guide: people, groups
and access](/documentation/admin-access)). It is also separate from group
sync, which mirrors the groups of your identity provider.

It needs the Postgres app-state backend ([Admin guide: the database
backend](/documentation/admin-database-backend)).

## Turn it on

Open [Instance settings](/admin/server-config) and turn on **Directory** under
[Privacy & data kept › Advanced › Optional
pages](/admin/server-config/privacy#setting-features-directory). The change
applies without a restart. While it is off, the directory commands answer that
the directory is switched off on this instance, the chat agent's directory
tools are hidden, and the leaderboard takes its teams from groups; rows you
imported earlier stay stored. While it is on, [Admin → Directory](/admin/directory)
has three tabs. **Sources** lists the sources in their order and imports a
file. **Review** is where you decide: the correction reports (a wrong manager
shows both managers by name, with the email beside it, and a report a manager
confirmed says "Confirmed by ‹manager›"), the admin edits that differ from what
the sources say, each with **Release**, and people the directory could not tie
to exactly one account, each with **Link** (and **Unlink** to take a link back),
and the people an identity provider reports as having left, with the day they
drop out of the chart; a row's **Aliases** adds or removes an address that
reaches the person. **Sync** shows each identity provider, its schedule, its
last sweep, the age of its change cursor, the people leaving and the ones to
link, and its last error in the provider's own words. While **Directory sync**
is off the tab says so and where to turn it on. The correction reports and agents without an
active owner show only while **People** is on, and the Inbox items for them open
Review. Turning
**People** on opens the directory too, so it is the one switch for the whole
org structure.

Two settings in the same place decide what the Activity center shows:

- [**Show who uses Agnes most**](/admin/server-config/privacy#setting-instance-activity-leaderboard)
  (`instance.activity_leaderboard`) adds the leaderboard and its Teams panel
  to the Activity center.
- [**Where the leaderboard's teams come from**](/admin/server-config/privacy#setting-instance-activity-leaderboard-teams)
  (`instance.activity_leaderboard_teams`): choose **Directory** so each
  person's team is their unit. People the directory does not know are shown as
  **Not in the directory**.

The Teams panel lists only teams of at least 5 accounts and pools the smaller
ones into **Other**, so no team total singles anyone out; the rules are in
[Usage rankings](/documentation/privacy-and-your-data#usage-rankings).

## Prepare the import file

The import takes a JSON or CSV file with one row per person:

| Column | Required | What it holds |
|---|---|---|
| `email` | yes | The person's work email, which everything is matched by. Case does not matter. |
| `unit` | no | The person's own unit, named as your source names it (a team, a department). Left empty, it is the last entry of `unit_path`. |
| `unit_path` | no | The units from the top of the company down to the person's own: `["Engineering", "Platform", "Data Platform"]` in JSON, `Engineering/Platform/Data Platform` in CSV. When both are given, its last entry must be the `unit`. |
| `manager_email` | no | The manager's email. |
| `title` | no | The person's title. |
| `name` | no | The person's name. People shows it for someone without an account, or whose account has no name; an account's own name wins. |

A row with a `unit` and no `unit_path` sits where the directory's paths put
that unit name. When the name sits in several branches, the person sits in the
deepest unit those branches share; when they share none, the Units tree counts
the person in no unit, and People still lists them. Give such a row its
`unit_path`.

In JSON the file is a list of rows, or an object that also names the source
and when it produced the rows:

```json
{
  "source": "hr",
  "generated_at": "2026-11-03T08:00:00Z",
  "rows": [
    {
      "email": "ana@example.com",
      "name": "Ana Example",
      "unit": "Data Platform",
      "unit_path": ["Engineering", "Platform", "Data Platform"],
      "manager_email": "ben@example.com",
      "title": "Analytics engineer"
    }
  ]
}
```

In CSV the first line is the header. The server reads the file, not the
command or the browser: header names match case-insensitively, a byte order
mark is ignored, and the levels of a `unit_path` cell are separated by `/`
unless you give another separator ([Column map](#column-map-and-separators)).
A `unit` cell is never split, so `Sales/Marketing` in `unit` stays one unit.

The import applies these rules:

- A row whose email is missing or not an email address is left out and trips
  the `invalid_email` [guard](#guards). A row with every cell empty is ignored.
- When the same email appears twice, the last row wins, and the plan counts the
  people who appeared more than once.
- A file speaks only for the columns it has. A column in the header (or a key on
  a row) decides that field for everyone the file names, even when a cell is
  empty: an empty `title` cell says the person has no title. A column you leave
  out says nothing about that field, so a file with only `email` and `title`
  changes only titles ([Source order](#source-order)).
- A row whose `unit` differs from the last entry of its `unit_path` makes the
  whole import fail, and the error names the emails to fix.
- One import holds up to 100,000 rows, and a path up to 16 levels.

Your source system exports its own column names. Map them to these columns
with a small script that you keep with your instance's own configuration, not
inside {{ brand }}: the mapping is yours. Have the script print a summary you
read before importing: how many rows it produced, how many it skipped for
lacking an email, how many have no unit or no manager, and the list of units.

## Import

An import is a **plan** you read first and then **apply**. The plan writes
nothing: it lists who is added, changed and removed, field by field, and which
[guards](#guards) would refuse it. Applying writes the rows, works out the
directory again and keeps the import in the source's history, so you can
[revert it](#history-and-revert).

From a computer where the [CLI](/documentation/cli-and-claude-code) is signed
in to your instance:

```bash
agnes admin directory import rows.json --source hr --dry-run
agnes admin directory import rows.json --source hr
```

The first command prints the plan and stops. The second plans again and applies
it when no guard trips (or when you accepted every guard that did). The file is
uploaded as it is and read on the server, so a `.csv` and a `.json` file behave
the same everywhere. `--source` names the system the rows came from, such as
`hr`; it is taken from the file's `source` when the file has one.
`--generated-at` says when the source produced the rows (default: the file's
`generated_at`, else now) and is what the sources list later shows as the
export's date.

`--mode` chooses what the file means:

- `replace` (default): the file is everyone the source holds. People it leaves
  out are removed from this source.
- `upsert`: add or update the people the file names and keep everyone else.
- `delete`: remove the people the file names from this source only; the file
  needs just an `email` column. `agnes admin directory person remove EMAIL
  --source hr` is the same for one person.

The web does the same with **Import a file** on [Admin → Directory](/admin/directory):
four steps, **Upload** (the file, the source name and the mode), **Columns**
(how each header was read, with a preview of the first five people; change a
mapping and the plan is made again), **Review** (tabs for the people added,
changed and removed, those kept and those without an account, each with a
field-by-field difference; a banner for every guard with a box you tick to
accept it) and **Done** (the counts and a **Revert** button). Nothing is
written before **Apply**; **Cancel** writes nothing. A source row's menu has
**History** and **Remove source**. The Admin edits and directory sync rows
cannot be removed. A source the update renamed because its name became reserved
(`import-admin`, `import-sync:okta`) says which name it had before. A source
shows **Stale** when its last import is older than the hours set for it
(`stale_after_hours`, see [Keep it current](#keep-it-current)).

The Sources table lists every source in its precedence even before the first
import: Admin edits, then the HR export ("Not imported yet" until the first
file). Under it,
**Settings** (who is left out of People, help counts), **Agents in the
directory** (how many agents sit in units, the agent-led units, what happens
to the agents of a person who leaves) and **Switch** (People) show what is on,
with **Change** to the setting under Admin → Instance settings → Privacy &
data kept → Advanced → Optional pages.
While **Directory** is off, opening Admin → Directory shows that it is not
turned on here and links to the switch.

The command reports what it applied:

```text
hr (plan 3f4c…, replace, planned): 3 people added, 12 changed, 2 removed, 1550 unchanged; 544 people without an account yet
  removed: carla@example.com
  changed: ben@example.com (title: Analyst -> Senior analyst)
Applied plan 3f4c… to hr, version 7.
```

Every row is stored, whether or not that person has an account yet. People are
matched to accounts by email whenever the directory is read, so someone
imported before their first sign-in appears with their unit as soon as they
sign in. `--json` gives the whole plan.

An import in the default mode replaces everything the same source stored
before. That is how leavers and reorganizations disappear: each import is the
whole organization as of its export, not a list of changes. A file that holds
only part of the organization would remove everyone it leaves out, which is
what the guards are for. Remove a source on purpose with `agnes admin directory
remove-source <source>`; that is also a plan, applied at once, that you can
revert. A file the command cannot read as rows, or an import with no source
name, is refused before anything is sent.

Importing the same file again gives a plan that says **no change**: applying
it writes nothing and leaves the version where it was. Applying a plan twice
returns the first result, and a retry with the same `Idempotency-Key` never
applies twice.

Compare the row count your script reports with the previous import in
`agnes admin directory sources`, and stop if it is far below.

Each plan, apply, refusal, revert and removal is recorded in the audit log with
the channel it came by (`web`, `cli`, `mcp` or `job`), the plan id and the
counts, never the rows.

### Guards

Guards are always on and cannot be turned off. A plan lists each guard that
trips, with a code, a message and the value to accept it. An import that trips
a guard you did not accept is refused and changes nothing (`409
import_guard_not_accepted`, listing the guards still open); the plan stays for
24 hours so you can review it and apply it.

| Code | Trips when |
|---|---|
| `empty` | No row names a person with an email. |
| `mass_removal` | The import removes more than 10 people and more than a fifth of the people the source holds. The source's `mass_removal_threshold` (a percent, 1 to 100) replaces the fifth. |
| `older_snapshot` | `generated_at` is earlier than the one stored for the source. |
| `invalid_email` | Some rows have no valid email address; they are left out. |

Accept a guard with `--accept CODE` (repeatable) or all of them with `--force`:

```bash
agnes admin directory import rows.json --source hr --accept mass_removal
```

Two **notices** never block: `agent_owner_removed` (a removed person owns
agents; see Agents without an active owner) and `manager_unknown` (a manager
named in the file is neither in the directory nor an account).

Only an admin plans and applies an import; an agent run is refused.
Only an admin can apply it: an agent gets `403` with "Ask an admin to apply
plan ‹id›". Over MCP the tools are `admin_directory_import_plan`,
`admin_directory_import_apply`, `admin_directory_import_revert`,
`admin_directory_import_history`, `admin_directory_import_get`,
`admin_directory_sources`, `admin_directory_source_update` and
`admin_directory_source_remove`.

### Column map and separators

`--columns map.yaml` maps the headers of your file onto the columns above:

```yaml
Work Email: email
Department: unit
Reports To: manager_email
```

Without it the server uses the map saved on the source, then the usual names
(`email`, `e-mail`, `mail`, `department`, `team`, `manager`, `job title`,
`full name` and similar). The map used is saved on the source when a plan is
applied, so the next upload from the same system needs none. Set or clear it
yourself with `agnes admin directory set-source hr --columns map.yaml` (the same
`PATCH /api/admin/directory/sources/{source}` over REST, with `columns`);
`set-source` also takes `--stale-after-hours N` and `--mass-removal-threshold P`,
and `--clear columns` (or either limit) drops a saved setting.
A header mapped to `null` is left out of every import and is not guessed back
from its name; the wizard sends this for a column you mark **Not imported**. A
map that names a header the file does not have, two map keys that differ only by
case or surrounding spaces, or a file with the same header twice, is refused with
`422 import_columns_invalid` or `422 import_header_duplicate`, naming the headers.
When the source's saved map leaves the email column out, the import says so and
names the header; pass `columns` or change the saved map with `set-source
--columns`. A file over 32 MB (counted in bytes, not characters) is refused with
`413 import_too_large`.
`--unit-path-separator '>'` splits a `unit_path` cell such as `R&D > Platform`
into two levels; the default is `/`.

### History and revert

`agnes admin directory history hr` lists the source's imports, newest first,
with their status (`planned`, `applied`, `refused`, `expired`, `reverted`,
`superseded`), the channel and the counts. After an older import is reverted, the
imports that came after it read `superseded`: the revert discarded them, they offer
no Revert (`409 import_not_revertable`) and name the revert that did; reverting
that revert puts them back in force. Likewise an import that a revert undid reads `reverted` only while that revert is in force: revert the revert and it reads `applied` again with Revert, and reverting it again makes the later imports read `superseded`. The last 20 applied imports are kept; a plan nobody
applies expires after 24 hours. `agnes admin directory plan show ID --source
hr` shows one plan with its changes, and `plan apply ID --source hr [--accept
CODE]` applies one that is waiting.

In the web, **Revert** in a source's History opens the undo plan for review first, with who changes and the warnings, and applies only when you press **Apply the revert**; it says when later imports of the source are discarded too and that the source's column map and limits go back. An import that changes nothing is kept as one History row, cannot be reverted and does not count toward the 20; while a source is removed only its removal can be reverted. A removed source is listed under **Removed sources**, where its History offers the revert of the removal. Removing a source that holds nobody removes it too, and that removal can be reverted like any other. Reverting the first import of a removed source answers `409 import_not_revertable` (revert its removal first).

`agnes admin directory plan revert ID --source hr` makes a new plan that
brings the source back to what it held before that import; add `--apply` to
apply it at once. The guards apply to it like to any plan, and applying it marks
the original import reverted. Reverting a source's removal brings back its
people, its settings and its place in the source order. The web has the same in
the source's **History**.

A plan is made against the source as it is now. When the source changed since
(another import, a revert), applying the plan answers `409 import_plan_stale`;
make the plan again.

### Refresh from a job

A scheduled job refreshes one source with a token that can do nothing else. An
admin mints a token for a [service account](/documentation/service-accounts)
with the scope `directory-import:hr`:

```bash
agnes admin service-account token SERVICE_ACCOUNT --name nightly --scope directory-import:hr
```

The job runs, with that token:

```bash
agnes directory import rows.json --source hr --accept older_snapshot
```

It calls `PUT /api/directory/sources/hr` with the same body as the admin
shorthand, plans and applies in one step, and the import shows in the history as
channel `job`. The guards apply; the token's request may carry `accept`. The
answer has counts only, never emails. Any other caller, including an admin, gets
`403 token_scope_required` on that route, and the token works on no other route.

### Source order

You can import from more than one source, each under its own name, and they do
not destroy each other. Each source keeps its own rows, and the directory
decides every field of every person on its own:

1. An [admin edit](#admin-edits) wins.
2. Otherwise the first source in the **source order** that speaks for the
   field. A source speaks for the columns its file has, and an empty cell in a
   column it has clears the field instead of passing it on to the next source.
3. Otherwise what directory sync fills in.

So a source that lists only `email` and `title` decides titles and nothing
else, and removing it, or importing a snapshot that leaves a person out, never
removes the unit or manager another source gave them. A person leaves the
directory only when no source, no sync and no admin edit holds them.

The order is the rank of each imported source: rank 1 is asked first. A new
source goes last. Change the order in the CLI:

```bash
agnes admin directory sources --order hr,lms
```

That puts `hr` first and `lms` second; imported sources you leave out follow in
their old order. The same is `PATCH /api/admin/directory/sources/{source}` with
`{"rank": 1}` over REST, and the `admin_directory_source_rank` tool over MCP.
The Sources table in the web shows the order with up and down arrows beside each imported source; a click moves the source one place.

### Admin edits

An admin edit sets one field of one person directly and wins over every source
and every sync. It survives every import, including a snapshot that no longer
lists the person, until you release it.

```bash
agnes admin directory person set ana@example.com --title "Head of Data" --manager lee@example.com --reason "Promoted"
agnes admin directory person set ana@example.com --unit-path "Engineering/Platform/Data Platform"
agnes admin directory person set ana@example.com --title ""
agnes admin directory person release ana@example.com title
```

Only the options you pass are set. An empty value (`--title ""`) is an edit
that says the field is empty. `--hidden` removes a person from the directory
and `--visible` brings them back. The field of `release` is `unit`, `manager`,
`title`, `name` or `hidden`. The person can be named by email or by the
directory person id. Applying a correction report writes the same kind of edit
and records which report it came from.

`agnes admin directory differences` lists the admin edits whose value differs
from what the sources alone would give: the person, the field, the edit's value,
the source's value and which source gives it. Release an edit to take the
source's value again. Over REST these are `PATCH /api/admin/directory/people/{person}`,
`DELETE /api/admin/directory/people/{person}/edits/{field}` and
`GET /api/admin/directory/differences`, and over MCP
`admin_directory_person_set`, `admin_directory_person_release` and
`admin_directory_differences`. Each is recorded in the audit log.

`agnes admin directory person show ana@example.com` reads one person's record, admin
edits, aliases and linked provider records without changing anything (`--json` for the
full answer). It is `GET /api/admin/directory/people/{person}` and the tool
`admin_directory_person_get`, recorded as `directory.person_record_read`.

## Check what people see

- `agnes admin directory sources` lists every source in the order it wins:
  Admin edits, the imports in source order (when the export was generated, when it was
  imported, how many people it holds, how many of them have an account today
  and how many do not). Admins only.
- `agnes directory unit "Data Platform"` shows one unit: its place in the
  tree, its sub-units, how many people are in it or below it and the people
  whose own unit it is (those of its sub-units are not listed). The directory
  records no lead for a unit of people, so none is shown. When the same name exists in more than
  one branch, the command lists the paths, and you name the unit by its path:
  `agnes directory unit "Engineering / Platform / Data Platform"`.
- `agnes directory person ana@example.com` shows a person's card: unit,
  manager, title and direct reports. Without an email it is your own card. An
  account the directory does not know says so.
- `agnes directory reporting-lines --focus ana@example.com` prints the
  reporting lines from the top down to that person, with their colleagues and
  reports, and how many sit under each card it does not open; `--root` starts
  from one person and `--depth` opens more levels. Someone at the top whose
  manager is not in the directory, or in a manager loop, says so. Only people
  in the directory are in the tree; the last line says how many have an account
  but are not in it. The top of a large company comes fifty at a time:
  `--roots-offset 50` shows the next ones. It needs the People section on.
- Open the [Activity center](/me/activity) and check that the leaderboard's
  team labels and its Teams panel show units.

Everyone signed in can run the two `agnes directory` commands, and the chat
agent has the same two lookups as its `directory_person` and `directory_unit`
tools. Every lookup is recorded in the audit log.

## Keep it current

An import is a snapshot. Every reorganization, joiner and leaver after it is
missing until the next import, and {{ brand }} does not fetch a new one on its
own. Decide who refreshes it and how often, monthly or after each
reorganization, or let a job do it ([Refresh from a job](#refresh-from-a-job)),
and make the refresh one documented step. Set `stale_after_hours` on the source
(`PATCH /api/admin/directory/sources/{source}`, 1 to 2160) and the Sources list
marks the source **Stale** when its last import is older:

1. Export the organization from your source system.
2. Run your conversion script and read its summary.
3. Compare its row count with the previous import in
   `agnes admin directory sources`. If it is far below, stop and ask the
   owner of the source system before importing.
4. Import with `--source` set to the same name as before, so the new snapshot
   replaces the old one.
5. Check two or three units and one person, and the Activity center.

`agnes admin directory sources` shows when each source's export was generated
and when it was imported, so an admin can tell how old the directory is.

## Directory sync

When your instance already reads people's groups from Microsoft Entra, Okta or
Google Workspace, it can also read the people themselves from the same place,
without an import. Turn on **Directory sync** (`directory.sync.enabled`, under
Admin > Settings, next to the People section). While it is off no identity provider, Workday or Personio source is read,
SCIM pushes are still accepted, and the sync routes, commands and tools answer `409 directory_sync_off`.

A scheduled sweep lists **everyone** the provider has, not only people who
signed in. People who never signed in appear in the chart with their manager,
and when they sign in later they are the same person. The sweep follows the
provider: a new job title, a renamed unit, a new manager and a new email all
arrive without anyone filing a correction. Nothing is read when someone opens a
page.

What is read, per provider:

- **Entra**: `displayName`, the manager, `jobTitle`, `department` as the unit,
  the addresses in `proxyAddresses` and `otherMails` as aliases, and
  `accountEnabled`. Only changes are read after the first sweep (a delta
  query), and everyone once a day; when Microsoft expires the stored position,
  which it does after seven days, the next sweep reads everyone again and loses
  nothing. The daily full read is how a change of the sign-in name of a user
  without a `mail` address is followed, because a change-only item does not say
  which address is the person's.
- **Okta**: `displayName` (else the first and last name), the manager by id,
  `title`, `department` as the unit, `secondEmail` as an alias and the status.
  Only people changed since the last sweep are read, and everyone once a day,
  which is also how a deleted user is noticed.
- **Google Workspace**: the full name, the manager, the title of the primary
  organization, the organizational unit path as the unit path when it is deeper
  than the root (otherwise the primary organization's department), the aliases
  and whether the user is suspended, archived or deleted. Google has no
  changed-since query, so every sweep reads everyone, by default every six
  hours. It needs the service account key stored on the Google group source.

An admin edit and an import win, field by field. The sync fills only what they
leave empty, so a unit from your HR import stays even when the identity
provider says otherwise, and an admin edit is never overwritten. An edit holds
only the field it was made for: the person's other fields keep their source and
keep updating, and the edit stays when the import that supplied the person no
longer lists them. When a later import drops a field, the synced value comes
back by itself. Several providers on one instance: Entra before Okta before
Google, or the order of their `rank`.

### Permissions

Each provider needs one read permission, besides what its Group Source has:

- **Entra**: `User.Read.All` (application, with admin consent) on the app
  registration, under **API permissions**. It is usually already granted for
  the Group Source. `ProfilePhoto.Read.All` is needed only for photos, and
  `User-LifeCycleInfo.Read.All` only for the leave date.
- **Okta**: `okta.users.read` on the app's **Okta API Scopes** tab, and an
  admin role that may read users (for example Read-only Administrator), also
  when the Group Source runs in group membership mode. Okta signs the app in
  with `private_key_jwt`.
- **Google**: `https://www.googleapis.com/auth/admin.directory.user.readonly`,
  added to the service account's domain-wide delegation entry in the Admin
  console, next to `admin.directory.group.readonly`.

Without it the sweep reads nothing and the Sync tab shows the provider's own
words for the refusal; groups and the import keep working.

### Settings

All of these are `instance.yaml` keys read on every call, so a change needs no
restart:

```yaml
directory:
  sync:
    enabled: true
    departure_grace_days: 30
  sources:
    entra:
      kind: idp:entra
      base_url: https://graph.microsoft.us
      login_url: https://login.microsoftonline.us
      interval_minutes: 60
      rank: 1
```

- `sources.<provider>` is optional. A provider with a Group Source and no entry
  sweeps with its defaults: every 60 minutes, every 360 minutes for Google.
  `interval_minutes` is 5 to 10080.
- `base_url` is the address of the provider's API when it is not the public
  one: an Entra sovereign cloud, an Okta custom domain, or a test double. It
  must be `https://`, may carry a path prefix such as `https://host/okta`, and
  goes through the same outbound check as every other address {{ brand }}
  calls, so a private network address is refused. Entra's sign-in host differs
  in a sovereign cloud: set `login_url` too. Without `login_url`, Entra signs
  in at the public Microsoft sign-in host, so the client secret never goes to a
  host that was not named for it. `base_url` and `login_url` apply to directory
  sync only; the Group Source that decides sign-in access keeps using the
  provider's public addresses. A saved change link for another address is
  dropped and the next sweep reads everyone again.
- `rank` orders the providers when more than one reports the same person.

### Departures

When the provider says a person has left, they are marked at once and People
shows **Not reported by ‹provider›**. Left means: Entra `accountEnabled` is
false, or the user is deleted; Okta deprovisioned or deleted; Google
suspended, archived or deleted. An Okta **suspended** user is on leave and
stays. When several providers know the person, they have left when every one of
them says so.

After `departure_grace_days` (30 by default; `0` means the next sweep) the
person drops out of the chart, the counts and search. Nothing is deleted: their
records, admin edits and Job Description stay, and a person who comes back is
the same person again.

`agnes admin directory departed` lists them: those still inside the grace
period and those past it.

### People the sweep cannot pair

The sweep pairs each person the provider lists with one person in the
directory: first by the provider's own id (it never changes, even when the email
does), then by the primary email, then by an alias. When it cannot decide, it
merges nothing. Only the source highest in the source order that knows a person
sets their primary email; a lower source adds its address as an alias instead, so
two sources that disagree never rename the person back and forth. The record
waits in **Unmatched** (Review shows **Unmatched** and **Left** only while
Directory sync is on or an HR or SCIM source exists):

- `duplicate_email`: another person already holds this email under a different
  id of the same provider, for example two accounts that share a mailbox.
- `ambiguous`: two people could be meant.
- `email_taken`: a known person's new email belongs to someone else.
- `no_email`: the provider gave no email.
- `duplicate_employee_id`: an HR or SCIM record carries an employee number that
  another record of the same source already holds. Link it to the person it is.

```bash
agnes admin directory unmatched
agnes admin directory link ana@example.com --unmatched ID
agnes admin directory unlink ana@example.com --unmatched ID
```

**Link** says the record is that person: the provider's id is bound to them from
now on, what the record reports fills what imports and admin edits leave empty,
and a different email on the record becomes an alias. **Unlink** takes it back
and the record returns to the list. `link EMAIL --account USER` links an
{{ brand }} account (its id or its email) to a person whose email differs
from the account's. The admin MCP tools are `admin_directory_unmatched`,
`admin_directory_link` and `admin_directory_unlink`.

The list holds records from HR systems and SCIM pushes as well as from the identity providers; each item has a `kind` (`sync`, `hris:workday`, `hris:personio` or `scim`). Linking an HR or SCIM record binds the HR system's id to the person within that source and stores the record in that source, not in an identity provider's rows; unlinking removes both. A Workday or Personio id means something only inside its own source, so two tenants may reuse the same worker number without merging two people. A source's request budget is per run: a read that uses it up stops with an error and the next run starts again from the first page.

A person whose email changes in the provider stays the same person: their
admin edits, Job Description and place in the chart stay, the old address
becomes an alias, and the people who report to them follow the new address.

### Aliases

An alias is another address that reaches a person: a former email, or a second
address an HR file or a provider uses. A manager named by an alias still links
to the person, and `GET /api/directory/person` accepts the alias.

In Review, **Aliases and account** in a row's menu opens with the aliases and
linked provider records already on file, and each can be removed there. For a
person who is in none of the lists, use **Look up a person** at the top of
Review (it lists everyone as soon as you open it, the first 200, and typing
narrows the list), or **Aliases and account** in the menu on their card. Linking an
account or a provider record is done with a person picker; there is no email or
id to type.

```bash
agnes admin directory alias add ana@example.com ana.old@example.com
agnes admin directory alias remove ana@example.com ana.old@example.com
```

An address can belong to one person only (`directory_alias_taken`). The tools
are `admin_directory_alias_add` and `admin_directory_alias_remove`.

### Photos

When the provider has a photo, People shows it: `GET
/api/directory/people/{person}/photo` fetches it from Entra (`ProfilePhoto.Read.All`)
or Google (`thumbnailPhotoUrl`) and serves it through {{ brand }} with an
`ETag`, so a browser never contacts the provider. Okta has no photo. A person
without one shows their initials. {{ brand }} keeps a fetched photo in the
database for six hours, shared by every server process, and does not ask the
provider again about a person it has no photo for for 24 hours (Google reports
when a photo changes, and the wait ends then). While Directory sync is off the
photo route answers that there is no photo and does not call a provider. At most four
provider calls run at once per server process, each stops after 5 seconds or
512 KB, and a photo the provider cannot give just now (a `429` or a server error)
answers `404` with `Cache-Control: no-store` and is tried again after a minute
instead of being remembered as missing. Reporting Lines marks each person with
`has_photo`, so a page asks only for people who can have one.

[Admin → Directory](/admin/directory) lists each provider among the sources,
after the imports: how many people it reported, when its last sweep finished and
what it said last. A missing permission shows on its row and at the top of the
page as "Grant ‹permission› in ‹provider›, then sync again", with **Open
settings**. **Sync now** sweeps the connected providers at once; `agnes admin
directory sync status` gives the filled, shadowed and stale counts, the people
leaving and the people that need a decision.

A person the provider stops reporting is **stale**: their values stay as they
were, and become fresh again on the next good read. When no import or admin
edit supplies the person, People marks them **Not reported by ‹provider› since
‹date›** (`status: not_reported`, with `not_reported_by` and
`not_reported_since`), and a person whose account is deactivated shows **No
longer active** (`status: deactivated`).

From the CLI and MCP:

```bash
agnes admin directory sync status
agnes admin directory sync run --provider entra
agnes admin directory sync run --email ana@example.com
```

`--email` (the `email` of the MCP tool) re-reads that one person at once; use
it after fixing their data in the provider. A sweep that failed on a missing
permission is shown as blocked, together with the permission to grant. A
provider that is not connected says to connect its group source in Admin >
Settings > Access.

The admin MCP tools are `admin_directory_sync_status` and
`admin_directory_sync_run`, and for the correction reports and orphaned agents
`admin_directory_corrections`, `admin_directory_correction_decide` and
`admin_directory_orphans`, and for admin edits and the source order
`admin_directory_person_set`, `admin_directory_person_release`,
`admin_directory_differences` and `admin_directory_source_rank`, and for identity sync `admin_directory_unmatched`, `admin_directory_link`,
`admin_directory_unlink`, `admin_directory_alias_add`, `admin_directory_alias_remove` and `admin_directory_departed`, and for imports the tools named under [Guards](#guards). Deciding a report over MCP is the same admin write as
Review here and `agnes admin directory decide`: only an admin can do it, and it
is recorded in the audit log the same way.

## HR systems and SCIM

The best source for who reports to whom is usually the HR system, and an
identity provider can also push people to {{ brand }}. Both are sources like
an import: they rank in the [source order](#source-order), the first source
that speaks for a field decides it, an admin edit always wins, and directory
sync only fills what is left. A new HR source goes **first** in the order, a
SCIM source **last**.

### In the web

Under Admin > Directory, **Add a source** offers **File import**, **Workday**,
**Personio** and **SCIM**; while **People** is off only **File import** is
offered. Workday takes you through two short steps: the connection (the secret
goes to the vault and is never shown again) and **Test connection**. Personio
adds a step between them for how {{ brand }} follows it (webhooks plus a daily
check, or only the daily check, and the UTC time of the check). The test
reads five people and shows their names, or shows the vendor's own message and
what to do next, such as checking the password or granting a scope. The source
is saved when you leave the first step, so a failed test can be fixed with
**Back**; remove a source you do not want from its row. A SCIM source takes a
name, then shows its address and **Issue a token and copy it**: the token is
shown once, so copy it before you close the panel.

A source row shows its own description, when it last read and its last error in
the vendor's words; it has no import History, because nothing was uploaded.
Click the row, or choose **Open** in its menu, for the source's panel:

- **Connection:** the host, tenant or client, whether the secret is set, **Test
  connection** and **Replace password** or **Replace secret**.
- **Sweeps:** the last sweep, the next run, the people read, the people waiting
  under Review and the last error with its next step; **Sweep now** reads the
  source in full (it needs Directory sync).
- **Webhook** (Personio): the delivery mode, whether the webhook is registered,
  the last event and ping and the events of the last 24 hours (read, repeated,
  ignored, and refused when a delivery was turned away), with **Register webhook**, **Ping**, **Rotate secret**, **Resend
  events since…** and **Remove webhook**.
- **Token** (SCIM): the address to copy and **Issue a new token and copy it**.
  Issuing a new token revokes the earlier one, so it asks first; the provider
  cannot provision people until you paste the new token into it. {{ brand }} does not show when a token was last
  used.
- **Departure policy:** the grace period, with a link to
  `directory.sync.departure_grace_days`.

The **Sync** tab lists these sources with their last read and last error, next
to Entra, Okta and Google.

**Remove source** drops the source's people, its settings and its secrets in the
vault; for Personio it also deletes the webhook at Personio (if Personio cannot
be reached, delete the webhook there yourself) and for SCIM it revokes the token.
Unlike an imported file, such a removal cannot be reverted from History. Add the
source again to read everyone again. Admin edits stay.

### From the CLI

```bash
agnes admin directory source add workday --kind workday \
  --base-url https://services1.example-workday.com --tenant acme --username isu_agnes@acme --secret-stdin
agnes admin directory source add personio --kind personio --client-id <client id> --secret-stdin
agnes admin directory source add idp-scim --kind scim
agnes admin directory source test workday
agnes admin directory source sweep workday
agnes admin directory source token idp-scim
```

`--secret-stdin` reads the password or client secret from standard input, so it
never lands in your shell history; it goes to the secret vault and no call ever
returns it. `source test` reads five people **without storing anything** and, if
it fails, shows the vendor's own error text and the permission to grant.
`source sweep` reads the whole source now. Reading a source needs **Directory
sync** (`directory.sync.enabled`); a SCIM source does not, because the identity
provider pushes. Adding a source, setting its secret, issuing a SCIM token and
registering a webhook are not MCP tools, because they handle secrets; the MCP
tools are `admin_directory_source_test` and `admin_directory_source_sweep`.

### Workday

Add Workday with the **Integration System User** of your tenant. OAuth is not offered yet.

#### What to set up in Workday

1. Create an Integration System User and an Integration System Security Group
   with web-services access, and give the group **view** access to the domains
   that hold the worker data: Worker Data: Public Worker Reports, Worker Data:
   Current Staffing Information, Worker Data: Organization Information and
   Worker Data: Personal Data Reports if you want work emails.
2. Activate the pending security policy changes, and allow the IP addresses
   {{ brand }} reads from if your tenant restricts them.
3. In {{ brand }} enter the web-services host as **base_url** (the host of your
   tenant's data center, with `https://`), the **tenant** name, the **username**
   as `name@tenant`, and set the **password** with `source secret` (or the panel).

#### What is read

The `Get_Workers` operation of the Human_Resources web service, 100 workers a
page, in the groups personal data, employment, organizations and management
chain.

| Workday | Shown as |
|---|---|
| `Worker_ID` (employee id) | the worker's key; never the internal id, which changes on a rehire |
| work email | the person's email |
| formatted name | name |
| business title | title |
| supervisory organizations, top first | unit path |
| the last manager in the management chain | manager |
| `Worker_Status_Data` | active, on leave, future hire or leaver |

After the first read, only workers changed since the last read are fetched
(entered changes and changes taking effect), and everyone is read again every
24 hours. `interval_minutes` (360 by default) sets how often a read runs.

#### Status

- **Terminated** with a date in the future: stays until that day, then a leaver.
- **On leave**: stays in the chart.
- **Not active with a hire date in the future**: a future hire, hidden until the
  start date.
- **Rehire**: new internal id, same worker id, so the same person.

#### Errors

A failed read shows Workday's own message on the source and in `source test`.
Rate limits answer HTTP 500 or 429 without a wait time, so {{ brand }} waits
longer and longer and stops when the read's time budget is used. A message
about authorization means the security group lacks a domain: grant it, activate
the policy changes and test again.

### Personio

#### What to set up in Personio

Create an API client (Settings > Integrations > API credentials) with these
scopes:

- `personio:persons:read` and `personio:employments:read` for people,
- `personio:org-units:read` for units (without org units {{ brand }} falls back
  to the flat department),
- `personio:webhooks:read` and `personio:webhooks:write` if {{ brand }} should
  register the webhook itself.

Enter the **client id**, set the **client secret** with `source secret`, and
optionally the **company id**; with a company id set, a delivery for another
company is refused. The token lasts 24 hours and is renewed when it expires.

#### Two ways to follow Personio

- **`delivery: webhook`** (default): Personio sends a signed message for each
  change, and {{ brand }} re-reads that one person. A **daily check** at
  `daily_check_at` (UTC, `03:00` by default) reads everyone, so a missed message
  or a deleted person is caught within a day.
- **`delivery: daily`**: only the daily check. Use it when Personio cannot reach
  the instance from the internet, for example an on-prem instance without
  inbound access.

Personio asks that data is not polled, so there is no interval setting.

#### Register the webhook

Set `server.public_url`, then `agnes admin directory source webhook register
personio` (or the panel). {{ brand }} registers
`<public url>/api/directory/sources/personio/webhook` for the person and
employment events, stores the signing secret in the vault at once and asks
Personio to ping it. If Personio refuses the address (not HTTPS, or a private
address) the call answers `422 webhook_unreachable`: use `delivery: daily`.
`webhook remove` deletes it again at Personio and in the vault; later
deliveries get `401`.

Every delivery is checked before it is read: the signature is an HMAC-SHA256 of
the timestamp and the exact body under the signing secret, compared in constant
time, and the timestamp must be within 5 minutes. A refused delivery answers
`401`, a malformed one `400`, and none of them is retried by Personio. The same
message twice is applied once. A source shows its deliveries of the last 24
hours (`accepted`, `duplicate`, `ignored`) in `source show`.

#### What is read

| Personio | Shown as |
|---|---|
| person `id` | the person's key |
| `email` | the person's email |
| first and last name | name |
| employment position title | title |
| employment department and its parent chain | unit path |
| employment supervisor (a person id or an employment id) | manager |
| `ACTIVE`, `LEAVE`, `ONBOARDING`, `INACTIVE`, termination date | active, on leave, future hire, leaver |

A person Personio no longer finds is a leaver.

#### Errors

A failed read shows Personio's message and its trace id on the source. A
`403` names the scope the client lacks; add it in Personio and test again.

### SCIM

A SCIM source gives you a connector URL (`<your address>/scim/v2`) and a bearer
token (`source token`, shown once; a new token replaces the old one). In
Microsoft Entra choose a non-gallery app with automatic provisioning and enter
the URL and token; in Okta create an app integration with SCIM 2.0 and the
bearer-token option. Provision **users only**: groups answer an empty list and
cannot be created.

- Users are created, found by `userName` or `externalId`, replaced (PUT, as Okta
  does), patched (operation names in any case, `manager` as an object or as the
  manager's id) and deleted.
- A user needs an email, either in `emails` or as `userName`. `employeeNumber`
  pairs the person with the same employee id from an HR system or identity
  provider; `department` is the unit; `manager` points at another SCIM user.
- `active: false` marks the person as leaving, and the user still answers a
  read. DELETE removes the person from this source only; other sources keep them.
- A second user with the same `userName` answers `409` with `scimType
  uniqueness`; a user whose email belongs to more than one person also answers
  `409` and waits under Review.
- Errors use the SCIM error format. A token is limited to 600 requests a
  minute (`directory.sources.<name>.rate_limit_per_minute`) and then gets `429`.

### Leave, future hires and rehires

- A worker **on leave** stays in the chart. A worker with a termination date in
  the future stays until that day. A **future hire** is hidden until the start
  date (set `show_future_hires` on the source to show them earlier).
- A **rehire** is the same person: Workday keeps the worker id when the internal
  id changes, and Personio keeps the person id.
- A worker an HR system reports as terminated is a leaver at once, even while
  the identity provider still lists an account, and drops out after the grace
  period like any [departure](#departures).

### Matching HR workers

A worker is paired with an existing person by the HR system's own id, then by
the **employee id** the identity provider holds (Entra `employeeId`, Okta
`employeeNumber`, Google's organization external id), then by work email, then
by alias. Two workers with one work email are **never** merged: both wait under
Review > Unmatched until an admin links them.

## Technical details

The REST calls behind the commands, documented in the
[API documentation](/documentation/api):

| Call | Who | What |
|---|---|---|
| `POST /api/admin/directory/sources/{source}/imports` | admins | Plan an import; JSON with `mode`, `generated_at`, and `rows` or `csv`, plus `columns` and `unit_path_separator`; answers `201` with the plan |
| `GET /api/admin/directory/sources/{source}/imports` | admins | The source's import history |
| `GET /api/admin/directory/sources/{source}/imports/{id}` | admins | One plan with its changes, paged |
| `POST /api/admin/directory/sources/{source}/imports/{id}/apply` | admins | Apply a plan; `{"accept": [...]}` and an `Idempotency-Key` header; `409 import_plan_stale`, `import_guard_not_accepted`, `import_plan_expired` |
| `POST /api/admin/directory/sources/{source}/imports/{id}/revert` | admins | Plan the undo of an applied import |
| `PUT /api/admin/directory/sources/{source}` | admins | Plan and apply in one call; the body is `{"generated_at": "...", "rows": [...]}`, plus `"dry_run": true` to plan only and `"accept"`; a guard that trips answers `409 import_guard_not_accepted` |
| `PUT /api/directory/sources/{source}` | a service account token with `directory-import:{source}` | The same, for a job; counts only |
| `DELETE /api/admin/directory/sources/{source}` | admins | Remove an imported source and the people it holds, as a plan applied at once that can be reverted |
| `GET /api/admin/directory/sources` | admins | The sources, imports first in source order, and their counts |
| `POST /api/admin/directory/sources` | admins | Add an HR or SCIM source: `name`, `kind` (`hris:workday`, `hris:personio`, `scim`) and the kind's settings; `secret` is write-only |
| `GET /api/admin/directory/sources/{source}` | admins | One HR or SCIM source: settings, whether secrets are set, last read and error, webhook state and deliveries of the last 24 hours |
| `PUT /api/admin/directory/sources/{source}/secret` | admins | Set the password or client secret; never returned |
| `POST /api/admin/directory/sources/{source}/test` | admins | Read five people without storing them, or the vendor's error |
| `POST /api/admin/directory/sources/{source}/sweep` | admins | Read an HR source in full now |
| `POST /api/admin/directory/sources/{source}/scim-token` | admins | Issue the SCIM bearer token, shown once |
| `POST` and `DELETE /api/admin/directory/sources/{source}/webhook` | admins | Register or remove the Personio webhook |
| `POST /api/directory/sources/{name}/webhook` | Personio | The signed webhook receiver |
| `/scim/v2/Users`, `/ServiceProviderConfig`, `/Schemas`, `/ResourceTypes`, `/Groups` | an identity provider with a SCIM token | SCIM 2.0 (RFC 7644) |
| `PATCH /api/admin/directory/sources/{source}` | admins | Move an imported source in the source order (`rank`), save its `columns` map, set `stale_after_hours` and `mass_removal_threshold` |
| `GET /api/admin/directory/people/{person}` | admins | Read one person's record, edits, aliases and linked records |
| `PATCH /api/admin/directory/people/{person}` | admins | Set admin edits for a person by email or id |
| `DELETE /api/admin/directory/people/{person}/edits/{field}` | admins | Release one admin edit |
| `GET /api/admin/directory/differences` | admins | The admin edits that differ from the sources |
| `GET /api/admin/directory/unmatched` | admins | The provider records sync could not pair with one person |
| `POST /api/admin/directory/people/{person}/link` | admins | Link an account (`user_id`) or an unmatched record (`unmatched_id`) to a person |
| `DELETE /api/admin/directory/people/{person}/link` | admins | Undo a link; `?unmatched_id=` for a provider record |
| `POST /api/admin/directory/people/{person}/aliases` | admins | Add an alias address |
| `DELETE /api/admin/directory/people/{person}/aliases/{email}` | admins | Remove an alias |
| `GET /api/admin/directory/departed` | admins | People the providers report as having left, with their grace period |
| `GET /api/directory/people/{person}/photo` | anyone signed in | A person's photo through the instance |
| `GET /api/directory/person?email=` | anyone signed in | One person's card; your own without `email` |
| `GET /api/directory/unit?name=` | anyone signed in | One unit; `name` may be a path with ` / ` between the levels |

While the **Directory** setting is off, all of them answer `409
directory_disabled`. On an instance without the Postgres app-state backend
they answer `501`.

## Tips

- Name the source after the system, such as `hr`, and keep that name across
  imports. A new name adds a second source, last in the source order, instead
  of replacing the first.
- Import everyone, not only people with accounts. They match when they sign
  in, and the counts in `agnes admin directory sources` tell you how much of
  the company is visible today.
- Give every row a `unit_path`, not only a `unit`, so two teams with the same
  name in different departments stay apart.
- Keep the conversion script and the refresh steps next to your instance's own
  configuration, and record each refresh's export date and counts where your
  team will find them.
- The directory never grants access. If a unit should see data, give its
  people a group and share with the group.
