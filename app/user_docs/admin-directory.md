---
title: "Admin guide: the directory"
summary: How to import where people sit in the company, what the import file holds, why each import replaces the last one, how to check what people and the Activity center see, and how to keep it current.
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
lists the sources and imports a file; its correction reports (a wrong
manager shows both managers by name, with the email beside it) and agents
without an active owner show only while **People** is on. Turning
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

In CSV the first line is the header and the levels of `unit_path` are
separated by `/`.

The import applies these rules:

- A row without an email is skipped; the command tells you how many were.
- When the same email appears twice, the last row wins.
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

Import as an admin, from a computer where the
[CLI](/documentation/cli-and-claude-code) is signed in to your instance:

```bash
agnes admin directory import rows.json --source hr
```

`--source` names the system the rows came from, such as `hr`; it is taken from
the file's `source` when the file has one. `--generated-at` says when the
source produced the rows (default: the file's `generated_at`, else now) and is
what the sources list later shows as the export's date. A `.csv` file works
the same way.

Without the CLI, **Import a file** on [Admin → Directory](/admin/directory)
takes the same CSV or JSON file and a source name. It first asks the server what
the file would change and shows how many people would be added, removed and
kept, with the emails of the added and removed ones ("and N more" past 200).
Nothing is written until you confirm **Replace**; **Cancel** writes nothing.
After the import the notice says how many were added, removed (with the first
emails) and kept. A file that names nobody is refused with the server's own
message, the same as the CLI. A row of an imported source has **Remove source**
in its menu: it says how many people leave, and afterwards names who left. The
Admin edits and directory sync rows cannot be removed. A source the update
renamed because its name became reserved (`import-admin`, `import-sync:okta`)
says which name it had before.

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

The command reports what it stored:

```text
hr: 1559 people stored, 1015 with an account, 544 without one yet
  no account yet: carla@example.com
```

Every row is stored, whether or not that person has an account yet. People are
matched to accounts by email whenever the directory is read, so someone
imported before their first sign-in appears with their unit as soon as they
sign in. The command lists the first 20 emails without an account; `--json`
gives the full list.

An import replaces everything the same source stored before. That is how
leavers and reorganizations disappear: each import is the whole organization
as of its export, not a list of changes. A file that holds only part of the
organization removes everyone it leaves out, so the command tells you how many
people it added, removed and kept, and lists the ones who left (`--json` gives
the full list). A file with no row that has an email is refused, in the web
and in the CLI, because it would empty the source; remove a source on purpose
with `agnes admin directory remove-source <source>`. A file the command cannot
read as rows, or an import with no source name, is refused before anything is
sent.

To see the effect first, add `--dry-run`: the command checks the file exactly
as an import would, writes nothing, and says who would be added and who would
be removed (up to 200 emails of each):

```bash
agnes admin directory import rows.json --source hr --dry-run
```

Compare the row count your script reports with the previous import in
`agnes admin directory sources`, and stop if it is far below.

Each import is recorded in the audit log.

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
The Sources table in the web shows the order; changing it there arrives later.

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
reorganization, and make the refresh one documented step:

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

Reading people from an identity provider is not available yet: it arrives
with the scheduled sync. Nothing reads from Microsoft Entra, Okta or Google
Workspace, there is no setting that turns it on, and the sync routes, commands
and tools answer `409 directory_sync_unavailable`. For now an import is the way
into the directory (above). The rest of this section describes what sync will
do once it is released.

When your instance already reads people's groups from Microsoft Entra, Okta or
Google Workspace, it will be able to read each person's name, manager, title
and unit from the same place, without an import.

What is read, per provider:

- **Entra**: `displayName`, the manager, `jobTitle`, and `department` as the unit.
- **Okta**: `displayName` (else the first and last name), the manager, `title`,
  and `department` as the unit.
- **Google Workspace**: the full name, the manager, the title of the primary organization, and
  the organizational unit path as the unit path when it is deeper than the
  root, otherwise the primary organization's department.

A person is read when they use {{ brand }}: within a few minutes of their first
request after signing in, then every fifteen minutes while they keep using it.
People who never sign in are not read; import them if you need them listed.

An admin edit and an import win, field by field. The sync fills only what they
leave empty, so a unit from your HR import stays even when the identity
provider says otherwise, and an admin edit is never overwritten. An edit holds
only the field it was made for: the person's other fields keep their source and
keep updating, and the edit stays when the import that supplied the person no
longer lists them. When a later import drops a field, the synced value comes
back by itself. Several providers on one instance: Entra before Okta before Google.

Each provider needs one read permission, besides what its Group Source has:

- **Entra**: `User.Read.All` (application, with admin consent) on the app
  registration, under **API permissions**. It is usually already granted for
  the Group Source.
- **Okta**: `okta.users.read` on the app's **Okta API Scopes** tab, also when
  the Group Source runs in group membership mode.
- **Google**: `https://www.googleapis.com/auth/admin.directory.user.readonly`,
  added to the service account's domain-wide delegation entry in the Admin
  console, next to `admin.directory.group.readonly`.

Without it the sync fills nothing and says which permission is missing; groups
and the import keep working.

[Admin → Directory](/admin/directory) lists each provider among the sources,
after the imports: how many people it reported on its last read and when that
was, or **Not connected** with **Connect**. A missing permission shows on its
row and at the top of the page as "Grant ‹permission› in ‹provider›, then sync
again", with **Open settings**. **Sync now** in the header reads up to a
hundred people per connected provider at once, those not read in the last
fifteen minutes and those whose last read failed; `agnes admin directory sync
status` gives the filled, shadowed and stale counts.

A person the provider stops reporting (removed or disabled there) is
**stale**: their values stay as they were, and become fresh again on the next
good read. Nothing is deleted. When no import or admin edit supplies the person,
People marks them **Not reported by ‹provider› since ‹date›** (`status:
not_reported`, with `not_reported_by` and `not_reported_since`), and a person
whose account is deactivated shows **No longer active** (`status: deactivated`).

From the CLI and MCP:

```bash
agnes admin directory sync status
agnes admin directory sync run --provider entra
agnes admin directory sync run --email ana@example.com
```

`--email` (the `email` of the MCP tool) re-reads that one person at once,
even when they were read in the last fifteen minutes; use it after fixing
their data in the provider. A run says how many people it skipped because they
were read recently. A person whose read failed on a missing permission is shown
as blocked, not as work remaining, together with the permission to grant. A
provider that is not connected says to connect its group source in Admin >
Settings > Access.

The admin MCP tools are `admin_directory_sync_status` and
`admin_directory_sync_run`, and for the correction reports and orphaned agents
`admin_directory_corrections`, `admin_directory_correction_decide` and
`admin_directory_orphans`, and for admin edits and the source order
`admin_directory_person_set`, `admin_directory_person_release`,
`admin_directory_differences` and `admin_directory_source_rank`. Deciding a report over MCP is the same admin write as
Review here and `agnes admin directory decide`: only an admin can do it, and it
is recorded in the audit log the same way.

## Technical details

The REST calls behind the commands, documented in the
[API documentation](/documentation/api):

| Call | Who | What |
|---|---|---|
| `PUT /api/admin/directory/sources/{source}` | admins | Replace what one source knows; the body is `{"generated_at": "...", "rows": [...]}`, plus `"dry_run": true` to preview; an empty import answers `409 directory_import_empty` |
| `DELETE /api/admin/directory/sources/{source}` | admins | Remove an imported source and the people it holds |
| `GET /api/admin/directory/sources` | admins | The sources, imports first in source order, and their counts |
| `PATCH /api/admin/directory/sources/{source}` | admins | Move an imported source in the source order: `{"rank": 1}` |
| `PATCH /api/admin/directory/people/{person}` | admins | Set admin edits for a person by email or id |
| `DELETE /api/admin/directory/people/{person}/edits/{field}` | admins | Release one admin edit |
| `GET /api/admin/directory/differences` | admins | The admin edits that differ from the sources |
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
