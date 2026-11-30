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
and the people who left (no source lists them any more, or an identity provider
reports them as having left), with the day they drop out of the chart; a row's **Aliases** adds or removes an address that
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
revert. Removing a source takes it out of the sources at once, and the people
it held go the way a person a source stops listing goes: a person no other
source, directory sync or admin edit holds departs with the grace period and
shows in the departed list, and a person another source still holds stays
active. Adding the source again, or reverting its removal, within the grace
period brings them back. A SCIM source is removed the same way for its people,
but its token and SCIM users go at once and the removal cannot be reverted:
add the source again and let your identity provider push everyone. A file the command cannot read as rows, or an import with no source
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
| `unit_group_emptied` | With unit groups on, the import would leave a unit group with no members, or take more than a quarter of them (at least 2 people). A renamed unit looks exactly like this. The guard names each group, its members now and how many leave. |

Accept a guard with `--accept CODE` (repeatable) or all of them with `--force`:

```bash
agnes admin directory import rows.json --source hr --accept mass_removal
```

Three **notices** never block: `agent_owner_removed` (a removed person owns
agents someone built; the default agent, personal agents and builder previews
do not count, the same as in Agents without an active owner), `manager_unknown` (a manager
named in the file is neither in the directory nor an account) and, with unit
groups on, `unit_group_access` (how many people join and leave each unit group
because of this import).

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
admin mints a token for a [service account](/documentation/service-accounts) in
its **Mint token** dialog: the kind **Directory import** and the source `hr`,
picked from the sources the directory imports or typed as a new name. The token
gets the scope `directory-import:hr`. The kind is there with
`features.service_accounts_v2` on, and a token is minted only from your
signed-in session in the browser, not from the CLI.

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
2. Otherwise the first source in the **source order** that has a value. With a
   [main source](#main-source) that source is first. An empty value passes to
   the next source, unless the source [holds the field even when empty](#fields-held-even-when-empty).
3. Otherwise what directory sync fills in.

So a source that lists only `email` and `title` decides titles and nothing
else, and removing it, or importing a snapshot that leaves a person out, never
removes the unit or manager another source gave them.

There is one list in Directory > Sources. The main source is pinned on top;
below it come imports, jobs and SCIM sources, moved with the arrows beside
each; at the bottom the group of Okta, Google and Microsoft, which only fill in
and are ordered among themselves on their own rows. A new source goes last of
the explicit ones. Change the order in the CLI:

```bash
agnes admin directory sources --order hr,lms
agnes admin directory source update sync:okta --rank 2
```

That puts `hr` first and `lms` second; sources you leave out follow in their old
order. `agnes admin directory sources` prints the one list in this order, each
provider with its rank among the providers and the fields it holds even when
empty; a provider's rank counts every provider row, connected or not. The same is `PATCH /api/admin/directory/sources/{source}` with
`{"rank": 1}` over REST, and the `admin_directory_source_rank` tool over MCP.
The `directory.sources.<provider>.rank` key in `instance.yaml` is gone; the order
is kept on the source rows.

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

## Absences

With the People section on, People shows who is **Away**: a small Away mark on
a person's card in the org chart while they are away today, one line on their
panel and profile ("Away until Fri 28 Nov", or "Away 1–5 Dec" for an absence
that starts within the next 14 days) and an **Away** highlight under Display.
The absences come from your HR or leave system, imported per source like the
directory. People without imported absences simply show nothing.

**Export approved absences only.** {{ brand }} keeps only who is away and on
which days: the person, the source, the first and last day and whether the
absence starts or ends at midday. It never stores a reason, a type of leave, a
comment or an approval status, so leave those out of the export.

The file is JSON (a list of rows, or an object with `rows`) or CSV with a
header. Each row has:

| Field | Required | Meaning |
|---|---|---|
| `email` | yes | The person's email, matched case-insensitively against the emails and aliases the directory holds. |
| `start_date` | yes | The first day away, as `YYYY-MM-DD`. |
| `end_date` | yes | The last day away, as `YYYY-MM-DD`; not before `start_date`. |
| `start_half_day` | no | `true` when the absence starts at midday: they work that morning. |
| `end_half_day` | no | `true` when the absence ends at midday: they are back that afternoon. |

```csv
email,start_date,end_date,end_half_day
jana.novak@example.com,2026-11-24,2026-11-28,false
petr.svoboda@example.com,2026-12-01,2026-12-05,true
```

Import it, with `--dry-run` first to see the counts:

```bash
agnes admin directory absences import absences.csv --source hr --dry-run
agnes admin directory absences import absences.csv --source hr
```

{{ brand }} stores what you send, and you decide how much: a whole history, a
plan for the year ahead or only the weeks around today. Without a range, an
import replaces every absence the source holds. With `--from` and `--to` it
replaces only the source's absences that overlap that range and skips rows
wholly outside it, so a nightly job can refresh the weeks around today while
an older history stays:

```bash
agnes admin directory absences import history-2025.csv --source hr --from 2025-01-01 --to 2025-12-31
agnes admin directory absences import next-weeks.json --source hr --from 2026-11-01 --to 2027-01-31
```

Nothing is deleted on its own; an empty file clears the source, or the range.
A row with a `status` other than `approved` is skipped, and the CLI never sends
any other column of the file. The answer says how many absences were stored,
how many rows fell outside the range, were not approved or name an email the
directory does not know (listed, so you can add an alias or import the person
first), and how many absences were removed. One call takes at most 20,000
rows; import a longer history one range at a time. Each call must carry every
absence that overlaps its range, also one that starts before the range or ends
after it, or the import removes it: an absence that spans two ranges goes in
both. A JSON file may carry the range itself, as `from_date` and `to_date` next
to `rows`; `--from` and `--to` win over it.

The source is a name for where the absences come from, such as `hr`; it does
not need to be a source that imports people. Over the API it is
`PUT /api/admin/directory/sources/{source}/absences` with `rows`, an optional
range `from_date` and `to_date`, and an optional `dry_run`, and over MCP the
tool is `admin_directory_absences_import`.
An admin imports absences by hand, and each import is recorded in the audit log.

A nightly job, such as a workflow that copies absences from your HR system,
uses the same token as [Refresh from a job](#refresh-from-a-job): a service
account token with the scope `directory-import:hr` may also replace that
source's absences, and nothing else:

```bash
agnes directory import-absences absences.json --source hr
```

It calls `PUT /api/directory/sources/hr/absences` with the same body, range
included, at most 8 MiB. The answer has counts only, never emails. A person, including an admin,
gets `403 token_scope_required` on that route and imports with
`agnes admin directory absences import`; a token limited to another source gets
`401`.

### Reading every absence in one query

The absences are also a read-only table, `agnes_absences`, in the seeded data
package **Agnes People** (`agnes-people`). Each query reads the directory as it
is at that moment, so nothing is copied and nothing needs a refresh. A row is
one absence: `email`, `name`, `start_date`, `end_date`, `start_half_day` and
`end_half_day`, the same fields the People page shows. It has the people People
shows and no one else: a person hidden from People, departed or listed only by
an identity provider is left out, and the table is empty while the People
section is switched off. People joins one person's overlapping or adjacent
absences into one stretch; the table keeps each absence as its source sent it.
Chat, Slack channel and agent sessions cannot read the table; they find who is
away with the directory search. A hosted app that queries as its viewer cannot
read it either. A workflow step reads it as the workflow's owner. Agnes grants the package to Everyone when it creates
it, because everyone who signs in already sees these absences on People; narrow
it on the Access page if you need to. A grant to Everyone never reaches a
service account, so a service workflow reads the table only once you grant the
package to its service account's group. Then an analyst or a workflow step
reads a whole range at once:

```bash
agnes query "SELECT name, start_date, end_date FROM agnes_absences WHERE end_date >= DATE '2026-12-01' AND start_date <= DATE '2026-12-31' ORDER BY start_date"
```

A workflow agent step names the table under `data: {tables: [agnes_absences]}`
and reads it with `query_tables`.

## Unit groups

A unit group is an access group made from a unit of the directory. Its members
are the accounts of the people whose directory record gives the full path of
that unit, or by default of any unit below it, so "everyone in Sales may read this" is one grant. The members
follow the directory: the group changes on every import, sync, admin edit,
departure and account pairing, with no one to maintain it by hand. Creating and
re-pointing unit groups needs the `unit_groups` rollout switch, on top of the
People section. A unit group created while the switch was on keeps following
the directory after it is turned off, until you delete the group, so nobody
keeps access through a stale membership.

Create one from the CLI, and check it first with `--dry-run`, which shows how
many accounts would join, a sample of names and how many people in that part of
the tree have no account yet, and creates nothing:

```bash
agnes admin group create "Sales" --from-unit "Company/Sales" --dry-run
agnes admin group create "Sales" --from-unit "Company/Sales"
agnes admin group create "Sales Prague only" --from-unit "Company/Sales/Prague" --only-this-unit
```

The unit is a path from the top of the company, the same names `unit_path`
carries in the import. Then grant the group access like any other group.

- A person who has left (status `departed`) is not a member from the moment
  they leave, even though they stay on the chart for the grace period. They are
  members again if they come back.
- A person without an account yet becomes a member when their account pairs
  with them.
- Members cannot be added or removed by hand; {{ brand }} answers
  `unit_group_members_managed`. Change who sits in the unit instead.
- Units have no stable id, so a renamed unit looks like everyone leaving it.
  The `unit_group_emptied` guard stops such an import until you accept it.
  Afterwards, or instead, point the group at the new name with
  `agnes admin group repoint "Sales" --to-unit "Company/Revenue" [--dry-run]`;
  the members are recomputed at once.
- Admins see each join and leave, with the group and the source that caused it,
  in the directory's changes (`agnes directory changes`, `group_joined` and
  `group_left`).
- Membership depends only on each person's own record. A record that names
  only the unit (`unit: Sales` with no `unit_path`) is not a member of any unit
  group, whatever other people's records say, until the directory gives its
  full path. The preview and the group count these people as `bare_unit_only`,
  so you can see who is missing.
- A service account is never a member, even when it is paired with a person.
- A unit group can't hold a right only a super admin grants: transcript
  access, audit log access, full data access or memory domain curation. Who is in it is decided
  by whoever edits the directory, so such a right would reach people no super
  admin chose. {{ brand }} refuses the grant with `unit_group_protected_right`,
  for super admins too; grant it to a group whose members you choose.

## Sources of people

By default every source adds people: imports, SCIM, and the directory sync of
Okta, Google and Microsoft. If one of your sources is the system of record for
who works at the company (an HR export, a job, a SCIM feed), choose it as the
**main source**. The directory then lists the people your own sources hold, and
the identity providers only help.

| Rule | With a main source | Without a main source |
|---|---|---|
| Who is in the directory | The main source and every source an admin added: other imports, jobs and SCIM sources, for example a contractors file. Okta, Google and Microsoft add nobody. | As before: directory sync adds people too. |
| Departure | The highest source in the [source order](#source-order) that holds the person and is not a provider decides. An account disabled in a provider is only a notice under Review. | A person leaves when every source that knows them lets them go. An import or SCIM source that still lists the person keeps them, so an account disabled in a provider is then a notice under Review too. |
| People only in Okta, Google or Microsoft | Not listed, but kept with their ids, aliases and history. Review lists them under **Only in Okta**, **Only in Google** or **Only in Microsoft**, where you can add them to the directory or ignore them. | Listed. |
| Field values (unit, manager, title, name) | An admin edit, then the main source, then the other sources in order, then Okta, Google and Microsoft. | The same, without a main source. |
| An empty field | It means unknown: the next source in order fills it, unless the source [holds the field even when empty](#fields-held-even-when-empty). An admin edit always wins. | The same. |
| Primary email | From the main source. Confirming it renames nobody; the main source's next write does, for a person it pairs by employee id or alias, and the old address stays as an alias. | From the highest source in the order. |
| Choosing or changing the main source | A preview first, then a confirmation. | |

Without a main source the directory works much as before, with three
differences: an empty value means unknown, a person an import or SCIM source
stops listing departs with the grace period, and an import or SCIM source that
still lists a person keeps them active. So a person an import lists stays
active when Okta disables their account, and a SCIM source that ends their
employment does not depart them while an import still lists them; Review shows
the provider's notice.

| Setting | Where | Default |
|---|---|---|
| Main source of people | Directory > Sources, after a preview | none |
| Source order | Directory > Sources, one list ([Source order](#source-order)) | order of adding |
| Fields held even when empty | Per source: unit, manager, title, name | none |

### Main source

In Directory > Sources choose **Main source** and pick an import, API, job or
SCIM source. {{ brand }} first shows a preview: how many people would leave the
directory for **Only in Okta, Google or Microsoft** (people who leave and people
who leave with an admin edit are counted separately), who would return, whose
departure changes, and whose primary email changes. Confirm the preview to
apply it; if anything changed since you looked, the confirmation is refused
with `409` and you preview again. Choose **None** to go back to no main source:
the people who were only in a provider come back.

```bash
agnes admin directory main-source show
agnes admin directory main-source preview hr
agnes admin directory main-source set hr
agnes admin directory main-source set --none
```

`preview` accepts `--none` too, and `set` asks before it applies unless you pass
`--yes`. Setting the main source is not offered over MCP: the tools
`admin_directory_main_source` and `admin_directory_main_source_preview` only
read.

### Fields held even when empty

By default an empty value means unknown and the next source fills the field.
For a source that is the truth about a field, for example an HR export where an
empty manager means no manager, open the source's row menu and choose **Fields
held even when empty**, then tick unit, manager, title or name. An empty value
from that source then stops the search. An admin edit still wins.

```bash
agnes admin directory source update hr --held-empty unit,manager_email
agnes admin directory source update hr --held-empty none
```

### Only in Okta

While a main source is set, people only a provider knows are not listed and
nobody is deleted. Review shows them under **Only in Okta**, **Only in Google**
or **Only in Microsoft**:

- **Add to the directory** lists the person and holds them: you hold the person
  until you use **Mark as left**. If the main source or another import or SCIM
  source later lists the person, that source decides from then on: your hold
  is released, the audit log records it as `directory.review_include` with the
  source's name, and when that source drops the person they leave like anyone
  else. Only a person in the list can be added; anyone else answers
  `409 directory_person_not_only_in_provider`. A person you ignored can still
  be added.
- **Ignore** hides the person from the list until the provider's data about them
  changes.

People search still finds a person who has an account as **Not in the
directory**. Nothing here changes who can reach what. Over the CLI these are
`agnes admin directory only-in-provider`; over REST `GET /api/admin/directory/only-in-provider`
and `PATCH /api/admin/directory/people/{person}` with `included`, `ignored` or `left`.
These need the People section on (`409 people_disabled` otherwise), as does
releasing `included` or `ignored` with `DELETE /api/admin/directory/people/{person}/edits/{field}`.

### Disabled in the provider, active in the source

A provider never departs a person while a main source is set. When Okta, Google
or Microsoft disables an account the source still lists as active, Review shows
a notice, **Disabled in the provider, active in the source**
(`agnes admin directory provider-notices`), with each provider's own word
(disabled, deleted, or suspended for Google). The same notice appears without a
main source, for a person an import or SCIM source still lists. Fix it in the
source. A person you
added with **Add to the directory** leaves through **Mark as left**, which is
refused while a higher source still holds them.

## Directory sync

When your instance already reads people's groups from Microsoft Entra, Okta or
Google Workspace, it can also read the people themselves from the same place,
without an import. Turn on **Directory sync** (`directory.sync.enabled`, under
Admin > Settings, next to the People section). While it is off no identity provider is read,
SCIM pushes are still accepted, and the sync routes, commands and tools answer `409 directory_sync_off`.

People are read in two ways, from the identity provider whose Group Source the
instance already uses:

- **With each group refresh.** When a person's groups are refreshed, that
  person's profile is written too: Okta from what the refresh already reads,
  Entra from the same call, Google with one `users.get`.
- **In a company-wide pass.** A scheduled pass, on its own interval, lists
  **everyone** the provider has, not only people who signed in, and follows
  renames and status changes. People who never signed in appear in the chart
  with their manager, and when they sign in later they are the same person. A
  new job title, a renamed unit, a new manager and a new email all arrive
  without anyone filing a correction.

With directory sync off nothing extra is read: no wider profile, no people
list, no Google `users.get`. A request never waits for a read. With a custom
address (`base_url` or `login_url`, see [Settings](#settings)) the group
refresh reads no profiles; the company-wide pass and photos use the address.
A read that is refused or fails never stops groups from syncing and never
signs anyone out.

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
  hours. It works with a stored service account key and without one (keyless);
  see [Permissions](#permissions).

An admin edit and an import win, field by field. The sync fills only what they
leave empty, so a unit from your HR import stays even when the identity
provider says otherwise, and an admin edit is never overwritten. An edit holds
only the field it was made for: the person's other fields keep their source and
keep updating, and the edit stays when the import that supplied the person no
longer lists them. When a later import drops a field, the synced value comes
back by itself. Several providers on one instance are ordered among themselves in
Directory > Sources.

### Permissions

Each provider needs one read permission for people, besides what its Group
Source has for groups. The Sync tab, the Directory banner, the group source
pages, `agnes admin directory sync status` and `admin_directory_sync_status`
all say it the same way: what still works, the permission, where to grant it
and what stops without it.

| Provider | Permission | Where to grant it | Without it |
|---|---|---|---|
| Entra | `User.Read.All` (application) | App registrations → API permissions → Microsoft Graph → Application → User.Read.All → Grant admin consent | No titles, managers, units or status changes from Entra; no "Only in Entra" list |
| Okta | `okta.users.read` | Applications → the Agnes app → Okta API Scopes → Grant | The same for Okta; in group mode, only people in the mirrored groups |
| Google | `https://www.googleapis.com/auth/admin.directory.user.readonly` | Admin console → Security → API controls → Domain-wide delegation → the client id → add the scope | The same for Google |

Granting it, per provider:

- **Entra**: open the app registration, then **API permissions → Microsoft
  Graph → Application → User.Read.All** and choose **Grant admin consent**. It
  is usually already granted for the Group Source. `ProfilePhoto.Read.All` is
  needed only for photos, and `User-LifeCycleInfo.Read.All` only for the
  leave date. With sign-in only (no Group Source app credentials) the People
  part reads "Not configured: add the Entra Group Source app credentials with
  User.Read.All." and the Groups part says groups are read at sign-in. When
  the group refresh is refused as well, the People part says group memberships
  from Entra stop refreshing too.
- **Okta**: open **Applications → the Agnes app → Okta API Scopes** and grant
  `okta.users.read`. The app also needs an admin role that may read users (for
  example Read-only Administrator, under **Admin roles**), also when the Group
  Source runs in group membership mode. When Okta refuses the read although
  `okta.users.read` is granted, the People part names the role, not the scope.
  Okta signs the app in with `private_key_jwt`. Without `okta.users.read` or
  the role in group mode, only people in the mirrored groups are read, and the
  People part is **partial**. When the mirrored groups cannot be read either
  (an app with no admin role at all), or with a custom address set, nobody is
  read from Okta and the People part says so, with the permission to grant.
  In user membership mode the group refresh uses the same token and role, so
  without them group memberships from Okta stop refreshing too, and the People
  part says so.
- **Google**: open **Admin console → Security → API controls → Domain-wide
  delegation**, find the client id and add
  `https://www.googleapis.com/auth/admin.directory.user.readonly` next to
  `admin.directory.group.readonly`. The Sync tab names the client id and the
  service account.

Google also needs to get a token. With a stored service account key it signs
its own token. Without a stored key (keyless), the service account must be able
to sign its own tokens: grant **Service Account Token Creator on the service
account itself** in Google Cloud console → IAM → Service accounts → the
account → Permissions → Grant access. Without it Agnes cannot get a Google
token, so no groups or people are read from Google; the error is
`signing_not_granted`, shown as a missing permission on both the Groups and
People parts and audited like the other missing permissions.

What the Sync tab shows before and after:

- **Before.** The People part reads "‹provider› refused the read." and then
  what still works: "Groups and imports keep working." when the group refresh
  does not need the permission, or, for Okta in user membership mode and for
  Entra when its group refresh was refused too, that group memberships stop
  refreshing too because group sync needs the same permission. Then it says what stops, with the state *missing
  permission*. A **Grant** line gives the permission and where to grant it, an
  "In ‹provider›'s words" line quotes the provider's own message (labelled
  "(groups)" and "(people)" when the two parts differ, and "(groups and
  people)" when one grant covers both), and a banner at the top
  of the Directory page says "‹provider› needs ‹permission›" followed by what
  stops and "Grant ‹permission›: ‹where›", with **Open settings**. The Groups
  part names a missing group permission the same way, because a failed group
  refresh records why it failed; when both parts need one, the banner names
  both. A refusal that comes after the provider issued a token (Okta's role, a
  Google `403`) never asks for the scope that token already proves.
- **After the next good read.** The People part reads "Syncing.", the Grant
  line and the banner are gone, and the group source page agrees. A failed
  profile read that came with a group refresh shows as "The last profile read
  with a group refresh failed." and the reason in words, and does not count as
  the company-wide pass failing; a profile that could not be saved says so
  instead. The next good company-wide pass clears it too.

After granting there is nothing more to set in {{ brand }}: the next group
refresh or pass reads again, or press **Sync now**.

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
  host that was not named for it. `base_url` and `login_url` apply to the
  company-wide pass and to photos only; the Group Source that decides sign-in
  access keeps using the provider's public addresses, and with either address
  set the group refresh reads no profiles. A saved change link for another
  address is dropped and the next pass reads everyone again. A custom Google
  `base_url` needs a stored service account key: keyless with a custom address
  answers `keyless_custom_address`, so a real Google token never goes to a
  custom host, and the People part says why.

### Departures

Without a main source, when the provider says a person has left they are
marked at once and People shows **Not reported by ‹provider›**. Left means:
Entra `accountEnabled` is false, or the user is deleted; Okta deprovisioned or
deleted; Google suspended, archived or deleted. An Okta **suspended** user is on
leave and stays. When several providers know the person, they have left when
every one of them says so. An import or SCIM source that still lists the person
counts as well: while it does, a provider that disables the account does not
depart them, and Review shows a notice instead.

A person an import or a SCIM source stops listing is not dropped at once: the
row stays until the grace period ends and the person shows in the departed
list. Reverting an import, or removing a whole source, works the same way, so a
revert of a wrong import leaves the people it added in the departed list until
the grace period ends, unless you revert the revert first.

With a [main source](#main-source) the highest source in the order that holds
the person and is not a provider decides, and a provider never departs anyone;
a provider disabling an active person is only a notice under Review.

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
waits in **Unmatched** (Review shows **Unmatched** only while Directory sync is
on or a SCIM source exists):

- `duplicate_email`: another person already holds this email under a different
  id of the same provider, for example two accounts that share a mailbox.
- `ambiguous`: two people could be meant.
- `email_taken`: a known person's new email belongs to someone else.
- `no_email`: the provider gave no email.
- `duplicate_employee_id`: a SCIM record carries an employee number that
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

The list holds records from SCIM pushes as well as from the identity providers; each item has a `kind` (`sync` or `scim`). Linking a SCIM record binds the SCIM user's id to the person within that source and stores the record in that source, not in an identity provider's rows; unlinking removes both. A person holds one record per SCIM source: linking a second one answers that the person already has a record, so unlink or delete the first. A SCIM id means something only inside its own source, so two SCIM sources may reuse the same id without merging two people.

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
what it said last. The count of people there is labelled **Known people**
because **People** is the part that says how profiles are read, next to
**Groups**. **Last read** is the last company-wide pass; it stays empty until
the first one runs. A missing permission, or a read of only part of the people,
shows on its row as "Grant ‹permission›" and at the top of the page as
"‹provider› needs ‹permission›", both naming the same permission, with **Open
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
`admin_directory_differences` and `admin_directory_source_rank`, for the main source and the review lists `admin_directory_main_source`, `admin_directory_main_source_preview`, `admin_directory_only_in_provider` and `admin_directory_provider_notices` (read and preview only), and for identity sync `admin_directory_unmatched`, `admin_directory_link`,
`admin_directory_unlink`, `admin_directory_alias_add`, `admin_directory_alias_remove` and `admin_directory_departed`, and for imports the tools named under [Guards](#guards). Deciding a report over MCP is the same admin write as
Review here and `agnes admin directory decide`: only an admin can do it, and it
is recorded in the audit log the same way.

## SCIM

An identity provider, or a service that carries an HR system's data, can push
people to {{ brand }} over SCIM 2.0. A SCIM source is a source like an import:
it has a place in the [source order](#source-order), the first source with a
value for a field decides it, an admin edit always wins, and directory sync only
fills what is left. It can also be the [main source](#main-source). A new SCIM source goes **last** in the order. Add one in the web or from
the CLI.

### In the web

Under Admin > Directory, **Add a source** offers **File import** and **SCIM**.
A SCIM source takes a name and an optional rank, then shows its address and the token
once: copy it before you close the panel. Click a source's row, or choose
**Open** in its menu, for its panel: the rank, the people, the records waiting
under Review, the last push, the users pushed, the address to copy and **Issue a
new token and copy it**. Issuing a new token revokes the earlier one, so it asks
first; the provider cannot provision people until you paste the new token into
it. {{ brand }} does not show when a token was last used. **Remove source** drops
the source's people and revokes its token; such a removal cannot be reverted from
History, and admin edits stay. The **Sync** tab lists SCIM sources with their
last push, next to Entra, Okta and Google.

### From the CLI

```bash
agnes admin directory source add idp-scim
agnes admin directory source token idp-scim
agnes admin directory source show idp-scim
agnes admin directory source update idp-scim --rank 2
```

A SCIM source does not need **Directory sync** (`directory.sync.enabled`),
because the pusher sends the changes. Issuing a SCIM token hands out a
credential, so it is not an MCP tool; use the web page or the CLI.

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
  pairs the person with the same employee id from another source;
  `department` is the unit; `manager` points at another SCIM user.
- `active: false` marks the person as leaving, and the user still answers a
  read. DELETE removes the person from this source only; other sources keep them.
- A second user with the same `userName` answers `409` with `scimType
  uniqueness`; a user whose email belongs to more than one person also answers
  `409` and waits under Review.
- Errors use the SCIM error format. A token is limited to 600 requests a
  minute (`directory.sources.<name>.rate_limit_per_minute`) and then gets `429`.
  While the People section is off the endpoint answers `503`.

Without a main source, a person who is deactivated by one source and still
active in another stays active; they leave when every source that holds them
says so. With a main source the highest explicit source that holds them
decides. Either way they drop out after the grace period like any
[departure](#departures).

### Matching SCIM users

A user is paired with an existing person by the SCIM id of its source, then by
the **employee number** another source holds (Entra `employeeId`, Okta
`employeeNumber`, Google's organization external id), then by work email, then
by alias. Two users with one work email are **never** merged: both wait under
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
| `PUT /api/directory/sources/{source}/absences` | a service account token with `directory-import:{source}` | Replace the source's approved absences from a job; counts only |
| `DELETE /api/admin/directory/sources/{source}` | admins | Remove an imported source and the people it holds, as a plan applied at once that can be reverted; its people depart with the grace period and show in the departed list |
| `GET /api/admin/directory/sources` | admins | The sources in source order, the main source first and the providers last, and their counts |
| `POST /api/admin/directory/sources` | admins | Add a SCIM source: `name`, `kind` (`scim`) and an optional `rank` |
| `GET /api/admin/directory/sources/{source}` | admins | One SCIM source: place in the source order, endpoint, users pushed, last push and unmatched records |
| `POST /api/admin/directory/sources/{source}/scim-token` | admins | Issue the SCIM bearer token, shown once |
| `/scim/v2/Users`, `/ServiceProviderConfig`, `/Schemas`, `/ResourceTypes`, `/Groups` | an identity provider with a SCIM token | SCIM 2.0 (RFC 7644) |
| `PATCH /api/admin/directory/sources/{source}` | admins | Move a source in the source order (`rank`), set the fields it holds even when empty (`held_empty`), save its `columns` map, set `stale_after_hours` and `mass_removal_threshold` |
| `GET /api/admin/directory/main-source` | admins | The main source and the sources that can become it (`eligible`), with how many people each holds |
| `POST /api/admin/directory/main-source/preview` | admins | Preview choosing a main source (or none): leaving, leaving with an admin edit, returning, departures, primary-email changes; answers a `plan_id` |
| `PUT /api/admin/directory/main-source` | admins | Confirm a preview with its `plan_id`; `409` when it is stale |
| `GET /api/admin/directory/only-in-provider` | admins | People only an identity provider knows while a main source is set |
| `GET /api/admin/directory/provider-notices` | admins | Accounts a provider reports as having left while a source still holds the person active; `departure` marks which providers say so |
| `GET /api/admin/directory/people/{person}` | admins | Read one person's record, edits, aliases and linked records |
| `PATCH /api/admin/directory/people/{person}` | admins | Set admin edits for a person by email or id; `included`, `ignored` or `left` for the review lists |
| `DELETE /api/admin/directory/people/{person}/edits/{field}` | admins | Release one admin edit; `included` and `ignored` need the People section on |
| `GET /api/admin/directory/differences` | admins | The admin edits that differ from the sources |
| `GET /api/admin/directory/unmatched` | admins | The provider records sync could not pair with one person |
| `POST /api/admin/directory/people/{person}/link` | admins | Link an account (`user_id`) or an unmatched record (`unmatched_id`) to a person |
| `DELETE /api/admin/directory/people/{person}/link` | admins | Undo a link; `?unmatched_id=` for a provider record |
| `POST /api/admin/directory/people/{person}/aliases` | admins | Add an alias address |
| `DELETE /api/admin/directory/people/{person}/aliases/{email}` | admins | Remove an alias |
| `GET /api/admin/directory/departed` | admins | People who left the directory, whichever source dropped them, a provider reported them or an admin marked them as left, with their grace period |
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
