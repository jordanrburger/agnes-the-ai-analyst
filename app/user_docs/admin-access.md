---
title: "Admin guide: people, groups and access"
summary: How groups, grants and data packages decide what each person can reach, and how to check it before you tell anyone.
section: For admins
order: 20
audience: admin
---

In {{ brand }}, nothing is granted to a person directly. Access works in
three steps:

**people → groups → grants on resources.**

A person can use something if any of their groups holds a grant for it.
There is no role hierarchy, no inheritance and no "deny" rule. A person's
access is simply everything their groups have been granted, added together.

Manage it all on [Access](/admin/access). Accounts themselves live on
[People](/admin/users). Only admins can open these pages. For the first-day
setup order, see [Admin guide: setting up your instance](/documentation/admin-guide).

## Groups

Two groups exist on every instance and can't be renamed or deleted:

| Group | What it means |
|---|---|
| **Admin** | Members can do everything and reach everything, whatever the grants say. Keep this group small. When your operator turns on [super admin mode](#super-admins-content-admins-and-the-three-rights), it is shown as **Content admin** and no longer does everything. |
| **Everyone** | Every account joins it automatically when the account is created. A grant to Everyone reaches the whole instance. |

With super admin mode on, a third group, **Super admin**, also exists, and
the three rights described below appear among the things that can be granted.
Only super admins see that group and those rights on [Access](/admin/access).

Create any other group you need, such as `finance`, `sales-emea` or
`data-team`. You can create one on [Access](/admin/access), or straight
from the **+ Invite person** flow on [People](/admin/users) while you add
someone.

A group name needs at least one visible character, is at most 120 characters
and must differ from every other group's name by more than letter case: with `Finance` or the built-in
**Everyone** in place, `FINANCE` and `everyone` are refused, on create and on
rename. Groups that already share a name apart from case keep working and can
be renamed apart.

When owned groups are enabled, groups owned by service accounts appear under
**Service-managed** in the [Access](/admin/access) group list. Open a group
there to review its members and grants.

### Where members come from

Membership can come from more than one place, and [Access](/admin/access)
labels each member with its source:

- **Followed from the directory**: a unit group is made from a unit of the
  directory, and its members are the people whose directory record gives the
  full path of that unit or, by default, of a unit below it. They join and
  leave as the directory changes and cannot be added or removed by hand. On
  [Access](/admin/access), **New group** offers **Ordinary group** or **From a
  unit** while the unit groups switch is on: pick the unit, choose **This unit
  and everything below it** or **This unit only**, and the dialog shows who
  would join now, a few names, how many people there have no account yet (they
  join when it pairs) and how many name only the unit without its path (they
  don't join until the directory gives it). Access then shows the group as
  *Directory*, says which unit it follows ("Members follow the directory: Sales
  and everything below it") and has no add or remove for members. **Change
  unit** points the group at another unit, for example after the directory
  renamed it, shows the effect first and reports who joined and left. A unit
  group can't be granted transcript access, audit log access, full data access
  or memory domain curation, because its members follow the directory rather
  than a super admin's choice; grant those to a group whose members you choose.
  Full data access also refuses any group with a synced or owned member: only
  memberships an admin added count. Rename and
  delete work as for any group. You can also use
  `agnes admin group create <name> --from-unit "Company/Sales"`; see
  [the directory guide](/documentation/admin-directory#unit-groups).

- **Added by an admin**: on Access, on a person's own page reached from
  [People](/admin/users), or with the CLI. Only these memberships can be
  removed in {{ brand }}.
- **Synced from Google, Microsoft or Okta**: if your instance syncs
  directory groups at sign-in, a person's groups are refreshed every time
  they sign in. Okta groups are read from Okta in the background instead,
  about every 15 minutes while the person is active, either per person or,
  when Okta only allows reading groups, per group whose name starts with a
  chosen prefix (new matching groups appear on their own); an admin connects
  Okta on [Instance settings](/admin/server-config). Those prefix groups
  appear before any of their members signs in, so you can give them access
  ahead, unless an admin turns the `okta_groups_upfront` setting off. Synced groups are
  read-only in {{ brand }}. To remove someone from one, change the group in
  your directory; the change applies at their next sign-in or refresh. A
  group that comes from Okta is shown by its Okta name without the group
  prefix, the full Okta name is its description, and search finds it by
  either name or by its key `okta:<group id>`. Microsoft group sync is off
  unless your instance turns it on. It has two separate switches on
  [Instance settings](/admin/server-config): one for Microsoft sign-in,
  one for external SSO sign-in with Microsoft Entra ID. Both put a person
  into the same groups. Microsoft Entra groups can also be read in the
  background, with an app registration an admin connects on
  [Instance settings](/admin/server-config); then a change in Entra
  reaches {{ brand }} within about 15 minutes whichever way the person
  signs in. A Microsoft group is shown by its name in Entra, like an
  Okta group, and search also finds it by its key `entra:<object id>`.
  A synced group whose name would read as one of the built-in groups is
  shown with its source, for example "Everyone (Okta)". Where two groups
  are shown by the same name, pickers add the directory name or the key
  under each, and a command or agent that names a group by a shared name is
  refused and told the keys and IDs to use instead.
- **Google groups managed by an admin**: when your instance has this turned
  on, an admin sets up Google Workspace group sync on
  [Instance settings](/admin/server-config), with a service-account key
  instead of relying on the server running on Google Cloud, and tests it before
  turning it on. Its group-name prefix limits who can sign in the same way:
  someone in no matching group, or whose groups Google cannot confirm at that
  moment, is refused. A person deleted from Workspace loses their Google groups
  at the next refresh. Turning the source off removes every Google group
  membership from people, and the group-name prefix no longer limits who can
  sign in. Groups and their grants stay. Until an admin turns it on, Google
  sync works as your operator configured it.
- **System-managed**: the automatic Everyone membership, and the first
  admin set up when the instance was deployed.

To make someone an admin, add them to the **Admin** group. With super admin
mode on, only a super admin can do that.

An admin can also name one Okta or Microsoft Entra ID group, by its group ID
(for Google Workspace, by the group's email), as the admin group on [Instance settings](/admin/server-config). Everyone in
that group is then in **Admin** too, labelled as synced from that directory,
and leaves it when they leave the group, within about 15 minutes. Access will
not remove that membership; change the group in the directory instead. Keep at
least one admin added by hand, who does not depend on a directory, as a way
back in. With super admin mode on, only a super admin names that group, and a
directory group never makes anyone a super admin.

## Grants

A grant gives one group one resource. Resources include data packages,
Library collections, knowledge (memory) domains, marketplace plugins, MCP
tools and more. On [Access](/admin/access), groups are listed beside the
open group (on a narrow screen the group replaces the list, and the back
arrow above it returns to the list): pick one to see its members and what it can use, add people (or
invite someone who has no account yet), change a grant's tier, revoke it, or
use **Grant access** to give the group more. When available, the owner's email
appears under an agent's name so you can tell it apart from other agents with
the same name. You can also search by the owner's email. To start from the
resource instead, open [Access by resource](/admin/access/resources): it
lists everything that can be granted with the groups that hold it. Open one to
change a group's tier, revoke a grant or share it with more groups.

A grant on a Library collection also has a level. **Reader** (the default)
lets the group open, search and download the collection's files; **Editor**
also lets it upload, replace, move, delete and re-ingest them. The owner and
admins always have both, and a grant to everyone is always Reader. Set the
level with `agnes admin grant create <group> collection <collection id>
--level edit` (run it again with `--level read` to lower it); `agnes admin
grant list` shows it in the LEVEL column. Grants made before levels existed
are Readers.

Tables are shared through **data packages**, not one at a time. A table that
is in no package reaches no analyst. Put it in a package and grant the
package. Two kinds of table also reach people without a package: a table made
from a file uploaded to a collection reaches whoever can open that collection,
and a table a hosted data app keeps reaches the app's owner. The same holds for
those people's agents.

### Required or available: Automatic and Optional

When you share a data package with a group, you pick a tier:

- **Automatic** (required): the package is kept on every member's laptop
  on each `agnes pull`. Only an admin can change that.
- **Optional** (available): the package shows in members'
  [Library](/library), and each person decides whether to keep a local
  copy.

On most instances, members can query a package either way as soon as it is
granted, and the tier only decides the laptop copy. If your instance runs
the older "subscribe to add" mode (a setting on [Instance
settings](/admin/server-config)), an Optional package can't be used until the
person adds it from their Library. That mode explains most "I was granted
it but I get *not in your stack*" reports; the refusal then names the
granted package that carries the table and the command that adds it.

The same package can be Automatic for one group and Optional for another.
If any of a person's grants is Automatic, Automatic wins.

### What a package's readers see

Sharing a package gives each member of the group every table in it, but not
always every row. A package's page in Admin marks the tables that limit what
a reader sees:

- **Access policy**: rows are filtered or columns hidden per reader. The
  link opens the policy; the info icon beside it shows the policy's note.
- **Passthrough**: reads run as each person, with their own permissions in
  the source. The source decides what they see; an access policy can only
  narrow it. The info icon beside it says the same.

Under **Sharing**, **Check what each group sees** previews every table with
an access policy once per shared group and shows how many rows a member of
only that group sees. Columns a policy hides, and rules that depend on who
the person is, show in the table's own policy preview. For passthrough tables it says the source decides, because the answer
differs per person. When a person's preview is missing a table, the note
naming the fix also says what sharing the whole package would expose.

## Check before you tell someone: Access by person

Open [Access by person](/admin/access/people) and pick the person. The panel
lists the groups they are in and everything those groups let them use, with
the group each one comes through. This is the fastest way to answer "why
can't Maria see the revenue package?" Their own page on
[People](/admin/users) goes further (**Effective access** and **What their
Library shows**): it names what is **not** shared with them and what each
table shows them.

To go one step further, **View as them** opens {{ brand }} with that
person's access, read-only, behind a banner with an exit button. Exiting
brings you back to the same person on Access. Admin
powers are switched off while you view, and every change is refused. It
shows their Library, catalog and empty states exactly as they see them.
Starting and stopping the view is recorded in the [Audit log](/admin/activity),
and so is each of the person's own records you open while viewing (their
conversations, uploads, profile and the like), under your name. With super
admin mode on, viewing needs Transcript access (see below), and only a super
admin can view as a super admin or as someone who holds one of the rights.

## Row and column access policies

Grants are all-or-nothing per table: a group either reaches the whole table
or none of it. When people who can reach a table should see different
**rows** (only their region) or shouldn't see some **columns** (a national
ID or an email), attach an access policy to the table.

- **Off by default.** Turn on `access_policies.enabled` in [Instance
  settings](/admin/server-config) first.
- **Only for tables that stay on the server.** A table must be live
  (`remote`) or server-only before it can take a policy, because a copy on a
  laptop can't be filtered. {{ brand }} refuses to attach a policy to a
  table that is copied to laptops, and refuses to make a policied table
  copyable again.
- **Where to set it.** Open [Tables](/admin/tables) and use the table's
  **Access** column. The **Builder** tab combines row rules and column masks
  (hide, hash, show last 4, partial email, reveal to certain groups only…).
  **Advanced SQL** lets you write the policy by hand. Each saved policy
  needs a note saying why it exists, and the history lets you compare and
  restore earlier versions.
- **Name groups by their key.** A policy matches the group's key, not the
  display name [Access](/admin/access) shows. A group you created keeps its
  name as its key; a group from Okta is keyed `okta:` plus its Okta group ID,
  for example `okta:00g1abc`. A group name the instance does not have gives that
  audience no rows. Saving still works, and Tables warns you which tables
  name a group that does not exist.
- **Owned groups.** With `owned_groups` on, a group can have an owner, set
  when it is created: you (tick **Owned** when you create it, or
  `agnes admin group create --owned`) or a service account whose app job has
  the right to manage its own groups. It is labelled **Owned by <owner>**.
  Only the owner changes its members or name or deletes it; anyone else is
  asked to confirm first (`--force` in the CLI), because the owner's next run
  may undo the change. Directory syncs never take over an owned group, even
  one with the same name. An account with the right can take any free name.
  Grant an owned group tables as usual. Row rules name groups by name, so
  when an integration deletes its groups it must remove its rules. Deleting
  an account that owns groups deletes them too, with their members and the
  table grants on them, after you confirm it. A person who has never signed
  in cannot be added by an integration yet; they join at its first run after
  their first SSO sign-in.
- **Rules with a time limit.** With `synced_row_rules` on in [Instance
  settings](/admin/server-config), a rule may compare `CURRENT_TIMESTAMP`
  with a fixed instant that has a zone offset, for example
  `CURRENT_TIMESTAMP < TIMESTAMPTZ '2026-11-12 18:00:00+00:00'`. After that
  instant the condition is false, so the rule grants nothing through it.
  An instant without a zone offset is rejected; the editor explains the
  required timestamp type and offset instead of showing a generic error.
  Cached previews, data-app answers and artifact results computed before the
  instant are not served after it. Copies people already downloaded with
  `agnes pull` keep their rows until they expire or are refreshed.
- **Mapping tables on a live BigQuery table.** A policy can filter through
  another table, such as a list of which person may see which accounts.
  Mark that table as a mapping table first. On a live (`remote`) BigQuery
  table the whole policy runs as one BigQuery query, so the mapping table
  must also be a live BigQuery table using the same Enforcement Mode
  (Service Identity or Passthrough). People reading the policied table
  don't need access to the mapping table. Saving a policy whose mapping
  table is copied to the server (`local` or `materialized`), comes from
  another source or uses the other Enforcement Mode fails with
  `policy_mapping_unreadable`, naming the table. Register the mapping table
  as a live BigQuery table, or make the policied table server-only. Don't
  name a `WITH` block after a mapping table; that is refused too.
- **Mapping tables on a live Databricks table.** The mapping table must
  also be a live (`remote`) Databricks table. Saving a policy whose mapping
  table is copied to the server or comes from another source fails with
  `policy_mapping_unreadable`. A `WITH` block named after a mapping table,
  or a table written with a schema such as `main.orders`, is refused too.
- **Preview before you trust it.** The editor previews the result as a
  specific person or as a set of groups. Try more than one person,
  including someone who should see nothing. For a live BigQuery table,
  the preview runs in BigQuery itself (turn off
  `access_policies.native_preview_enabled` in [Instance
  settings](/admin/server-config) to read the table through the server instead),
  within a size cap checked before it runs, and reports what it cost. The
  row counts per person or group always come back. Sample rows come from a
  small sample of the table, or from a few random days when the table is a
  view over date-partitioned data; when no sample fits the cap, the preview
  says why and shows the counts alone. A policy that decides only by group,
  email or user ID shows a verdict instead: each person sees every row or
  none. On a table that requires a partition filter, rows with no partition
  value are left out of the counts, and the preview says so.
- **People are told.** Anyone who queries a policied table is told they are
  seeing a filtered slice, so they don't mistake it for the whole table.
- **Admins are not filtered** when they use the browser. An admin's own CLI
  workspace token usually is filtered, like an analyst's.
- **Previews and snapshots of live tables.** **Preview data** in the catalog and
  `agnes snapshot create` apply the policy on a live (`remote`) BigQuery or
  Databricks table, and a snapshot estimate prices the filtered statement.

- **Readers see the restriction.** With `features.package_access_requests` on in
  [Instance settings](/admin/server-config), a data package page marks a table the
  policy gives the reader no rows of as locked (**No access**), names the columns
  a mask hides from that reader, and counts the restricted tables. The reason never
  names the policy's groups. Set `access_requests.decided_by_text` (one plain-text
  sentence, up to 200 characters) to tell readers who decides access, for
  example the team or process to ask; empty shows "Access is decided by the people
  who manage this package." A query that touches such a table tells the agent to
  say it is restricted, not that there is no data. That last part holds for a
  table the policy gives the reader no rows of whether or not the switch is on;
  with it off, no package or **Request access** is offered.

- **Request access.** Set `access_requests.destination` in [Instance
  settings](/admin/server-config) (it needs the `package_access_requests` switch
  too; Postgres app-state only):
  - `off` (default): no **Request access** button; the Not shared with you yet
    page keeps Copy request for your admin.
  - `url`: the button opens `access_requests.url_template` in a new tab. It must
    be an https address; `{package}` (the package's name), `{package_slug}`,
    `{package_id}`, `{table}`, `{user_email}` and `{reason}` are filled in, URL-encoded, and the host cannot contain one.
    The reader's table shows **Request opened**.
  - `webhook`: {{ brand }} POSTs JSON `{package_id, tables, user, reason,
    requested_at}` to `access_requests.webhook_url` (https only, under the same
    egress rules as agent webhooks, up to three attempts, every attempt audited
    as `package_access_request.deliver`). The body is signed: the
    `x-agnes-signature` header is `sha256=` and the hex HMAC-SHA256 of the raw
    body with the secret you store with `agnes admin access-requests
    webhook-secret-set` (or `PUT /api/admin/access-requests/webhook-secret`; it
    is never shown again). Answer 2xx with `{"request_id": "...", "status_url":
    "https://..."}`; the reader sees the id and, if it is https, the link. Any
    other answer, a refused address or a timeout shows the reader an error and
    lets them try again.
  - One open request per reader, package and table; a declined request does not
    block a new one. The reason is plain text of at most 500 characters. A reader
    files a request from a signed-in browser session; a CLI login token or personal
    token works only while the `agent_surface_parity` switch is on (off by default).
- **Reporting a decision.** `POST /api/admin/data-packages/access-requests/decision`
  with `{"request_id": "<the id you answered>", "decision": "approved" |
  "declined", "note": "..."}` closes the request. A declined request shows to the
  reader as **Declined** with the note (plain text, up to 500 characters). It
  never grants access: add the person to a group yourself, and the request
  clears on their next visit. Call it with an admin token, or give a service
  account only this: put it in a group and grant that group **Data package
  access decisions** on Access (`agnes admin grant create <group>
  data_package_access_decision data_package_access_decision`). The right cannot
  be given to Everyone, and the token needs the default scope.

A policy protects future reads. It does not recall copies. If a table was
copied to laptops before you attached a policy, those copies are removed at
each person's next `agnes pull`. Snapshots and exports already taken stay
where they are.

## Offboarding and tokens

A person's page, reached from [People](/admin/users), lists their groups,
their effective access and their access tokens, so you can offboard someone
from one place. The same page lets you correct the person's display name
(plain text with at least one visible character and at most 120 characters).
Line breaks, tabs and invisible formatting characters are refused.
Accounts are deactivated from [People](/admin/users). To review personal
access tokens across the whole instance, open [Tokens](/admin/tokens): its
counts cover every token, the list shows the newest first and loads older
ones as you scroll, and you can search by owner email. Tokens and agents
that still refer to a removed account show **Deleted user** as their owner.
Memberships synced from your directory are removed at the source, as
described above. With super admin mode on, a super admin, or anyone who holds
Transcript access, Audit log access or Full data access, can be reset, deleted, deactivated or
have their tokens revoked only by a super admin. The accounts your automations
run as are covered in [Admin guide: service accounts](/documentation/service-accounts).

## Super admins, Content admins and the three rights

Super admin mode is an option your operator can turn on, and it is off unless
they do. Everything above describes an instance where it is off: members of
**Admin** can do everything. Nothing changes for anyone else when it is on.
With it on:

- **Super admin** is a smaller role. Only a super admin decides who is a
  Content admin or a super admin, grants the three rights below, changes
  [Instance settings](/admin/server-config) and the system secrets (the AI
  provider key, sign-in provider secrets, telemetry export, messaging and
  similar), and manages protected accounts. A super admin can do everything a
  Content admin can.
- **Content admin** is what the **Admin** group is called. Its members still
  reach all data and run the day-to-day work: people who are not protected,
  other groups, grants, data packages, the catalog, connectors, marketplaces,
  their own and shared agents, and the usage figures (sessions, tokens, cost,
  tools, adoption). They still set the credentials of data-source connections,
  which stay write-only. They cannot change who is an admin, cannot change
  Instance settings or system secrets, cannot run scripts or register MCP
  sources that start a command on the server, and do not read other people's
  conversations or the audit log unless they hold a right.
- **Other people's private things are a super admin's.** A Content admin opens
  someone else's artifact, collection, uploaded file, data app, unpublished
  skill or template, or agent (its instructions, notes and runs) only the way
  anyone else does: as its owner, through a share, or as a collaborator. They
  cannot share or grant such a thing to a group, add a table made from it to a
  data package, or grant the curation of a memory domain; a super admin can. A
  Content admin can hand over the artifacts of a deactivated person, to anyone
  including themselves, but not those of a person who is still active or of a
  protected account. Things owned by a service account or the platform stay manageable
  by every admin.
- **Transcript access** lets someone read other people's conversations and
  what is derived from them: [Analyst sessions](/admin/sessions), session
  analysis, the conversation export, other people's agent runs, the evidence
  quotes and links in the knowledge review, Open Knowledge Questions, the
  prompts and answers stored in background jobs, the text of suggested actions
  people sent, the working folders in telemetry, the names of Conversation
  Topics in the impact of company knowledge, problem reports filed from those
  pages, reassigning sessions that arrived without an account, and **View a
  page as them**. Without it these read *withheld* or are left out.
- **Audit log access** lets someone read the [Audit log](/admin/activity) of
  everyone, with its saved views. Everyone still reads their own entries.
- **Full data access** lets someone read every row of a table that has a row
  policy and every document, whatever the policy or the SharePoint permission
  says. Without it a Content admin is filtered by row policies and reads
  documents by their own SharePoint permissions, like anyone else, and the
  hybrid query and the policy preview pages are refused (*full data access
  required*). A Content admin still sees and manages every table and
  collection and still edits policies. A super admin does not hold this right
  until a super admin, themselves included, grants it. Every read that uses it
  is marked in the audit log, and so is an admin's read past a policy while
  super admin mode is off.

Anyone signed in can see who the super admins are, to know whom to ask when
something needs one: run `agnes super-admins`. The Artifacts page lists them
when it refuses the **All on instance** view.

A super admin grants a right to a group on [Access](/admin/access). For
Transcript access and Audit log access the group need not consist of admins: a
compliance group is the expected case. For one person, make a group of one.
Someone who holds one of those two rights but is not an admin gets read-only
access to exactly the pages of that right and nothing else of the admin area;
actions on those pages, such as saving a note on a session or starting a session
analysis, need admin as well as the right. Full data access goes to a group
whose members an admin added by hand, never to a directory or synced group, and
it adds nothing for someone who is not an admin. A super admin holds Transcript
access and Audit log access without being granted them, but not Full data access.

What you see when something is refused is a plain message: *super admin
required*, *transcript access required*, *audit log access required* or *full data access
required*. The
pages and menu entries a Content admin cannot use are hidden. **Report a
problem** on a transcript or audit log page sends no screenshot, such a report
is visible only to holders of the matching right, and it leaves {{ brand }} only
as a "Restricted report" post, without its text, in the chat channel new
reports are posted to.

How a super admin is named: the operator lists the first ones, by email, in the
instance configuration file (`access.super_admins`), and switches the mode on
there (`access.super_admin_enabled`). Neither can be changed from Instance
settings or by any admin, so an admin cannot switch the mode on or off, and
removing an address from that file removes the role at once. A listed person
becomes a super admin when they sign in as themselves; only a super admin
creates an account for a listed address. Further super admins are added from
[Access](/admin/access), by a super admin. If the operator switches the mode on
without listing anyone, it stays off and `/api/health` reports `misconfigured`;
it also stays off on an instance that does not keep its state in Postgres.

Sign-in links work differently for a Content admin. A password-reset link or an
invitation link is never shown to them: {{ brand }} emails it to the person, and
the [People](/admin/users) page confirms that it was sent instead of showing the
link. If your instance has no email set up, a Content admin cannot create the
link at all and sees "Email is not set up on this server, so only a super admin
can create this link" (`link_needs_super_admin` in the API). A super admin
always gets the link on screen, as before. Setting another person's password
directly is for super admins only. Listed super admins and protected accounts
cannot be invited or reset by a Content admin either; the same "only a super
admin can do this" message appears. Relinking anyone's sign-in identity, or
removing their SSO, Okta or Entra link, is for super admins only, because the
next sign-in would claim the account.

What {{ brand }} does not protect you from, so you can plan around it: anything
an admin puts on people's own computers (marketplace plugins, the workspace
template and their hooks and tools); marketplace plugins and the workspace
prompt that are delivered into chats run on the server; whoever has shell or
database access to the server; the administrators of your identity provider;
the memory review, which still shows the short quote behind a proposal to a
owner of its domain (a Content admin who is not a domain owner sees only how much
evidence there is, and only a super admin names domain owners), while the link to
the full conversation needs Transcript access; destructive actions such as
stopping someone's run, which return nothing of it; and scripts or command-line MCP sources that were
registered before the mode was turned on, which keep running. Your operator
reviews these when turning the mode on.

## What your chat may do with your admin rights

When your instance turns this on, a chat you open on the web can make admin changes with your admin rights. Your chat in a sandbox starts with no admin rights, and this is what widens that. It applies only to your own chat, and only while you are an admin. Chats in channels, shared conversations and other people's chats never get it.

Each admin change belongs to a category, and your instance sets what the chat does for each one:

- **Allow**: the chat does it at once.
- **Ask**: the chat waits for you. You decide on a card in the chat.
- **Deny**: the chat is refused.

These categories are allowed from the start: data apps, tables, routine jobs, knowledge and semantic models. These ask from the start: changes to other people's content, ownership transfers, groups and grants, people and accounts, secrets and sign-in, instance settings, the audit trail, deletes and purges, and every other admin change. Run and deploy of a script is in the last group, so it asks.

An admin changes these on [Instance settings](/admin/server-config), in the Chat section. The chat itself can never change them.

### The card

A change that asks shows a card in the chat. It says in one sentence what will happen, which category it is, and why it asks. Choose **Run it** to make exactly that change, or **Don't run** to stop it. In a conversation in the web app the chat stops and the card waits until you answer it, with no time limit, the same as a card that asks before a tool runs; once you answer, the chat carries on and is told what happened. If you leave the conversation before you answer, the card is in your [Inbox](/inbox) under Needs you, and it leaves the Inbox once you answer it. Elsewhere (the agent API, Slack, Teams) a card waits for five minutes, then it expires and nothing happens. If you do nothing, nothing is changed.

Only you can answer a card, in your own browser. The chat cannot answer it for you. If the request changes before you answer, you are asked to look again.

Outside the web app, while a card waits, the chat is told at once that the change waits for you, and it keeps checking for your answer. If it stops checking before you answer, it says the change is still waiting, and its next reply learns whether you ran it; it never reports a change as done before you chose **Run it**, and it does not send the change again. From the command line, a command that needs your answer stops at once and names the change, and `agnes chat admin-change wait <id>` keeps checking for your answer for about 50 seconds by default (`--timeout` sets another number of seconds, at least 1; a check already under way can finish a little later; run it again while it still waits).

### What you see when the chat acts alone

Every change a chat makes at once is shown. You get a row in the conversation that says what changed, one notification for each turn that made changes, and an entry in [Admin changes by your chats](/me/admin-changes). That list also shows the changes that waited for you, each with a link to its conversation. Each one is also in the audit log, with the chat marked as the channel.

### What never works from a chat

Some things are refused whatever your instance sets. Make them yourself in the web app:

- reading other people's conversations or the audit log as a super admin;
- creating tokens, passwords, sign-in codes or invitations that carry a sign-in link;
- actions that only a person may take, such as approving something or spending money;
- changing the settings of this feature, the trusted sources, who may sign in, or the rollout switches it depends on.

### Which sources are trusted

This check is off unless an admin turns on **Check content from untrusted sources** on [Instance settings](/admin/server-config), in the Chat section. While it is off, a chat's changes follow only the choices above, whatever it read.

A chat reads many things. Content from a source your organization trusts does not get in the way: {{ brand }}'s own data and tools, your own messages and uploads, the connectors an admin lists as trusted, mail from your organization's own domains, and web pages under the prefixes an admin lists. Everything else is untrusted: the public web, mail from other domains, and anything {{ brand }} could not tell. An admin lists the trusted sources on [Instance settings](/admin/server-config), in the Chat section.

When your chat reads untrusted content, a banner says so, and every change that would run at once waits for you on a card instead. Choose **I have checked the content** once you have looked at what it read. That lifts the wait for what was read so far. Reading more untrusted content brings the banner back. Only you can choose it, and clearing the chat's context also lifts it.

A card also appears when a change uses a value that first appeared in untrusted content, such as an email address in a web page. The card names the value. Choosing **I have checked the content** does not remove this, because that is the case where a second look helps most. A value you typed yourself in the chat is not flagged.

This is a safety net, not a guarantee. A trusted source can still hold text an outsider wrote, and a value that was reworded may get past the check. Keep sensitive categories on ask.

## Doing it from the CLI (technical)

```
agnes admin group list
agnes admin group create finance --description "Finance team"
agnes admin group add-member finance alice@example.com
agnes admin group remove-member finance alice@example.com

agnes admin data-package list                     # find the package id
agnes admin grant create finance data_package <package-id> --requirement required
agnes admin grant list --group finance
agnes admin grant delete <grant-id>
agnes admin grant batch grants.json               # several grants and revokes at once

agnes admin set-name alice@example.com "Alice Novak"   # correct a display name

agnes admin super-admin list                      # only with super admin mode on
agnes admin super-admin add alice@example.com
agnes admin super-admin remove alice@example.com

agnes admin table-policy show <table>
agnes admin table-policy preview <table> --as alice@example.com
```

From a chat, an MCP connector or a default `agnes init` workspace, an admin's
lists of collections and files to grant (and of facts, ingest runs and an
agent's reach) show only what that admin can open themselves; another person's
private collection is left out. Grants and revokes still work there. To see
and manage every collection and file, use the [Access](/admin/access) page in
the browser, a regular personal access token, a workspace set up with
`agnes init --as-admin`, or the CLI for an hour after `agnes auth elevate`.

`grant batch` applies a list of changes all together or not at all: if any item is
refused, nothing changes and every refused item is listed with the reason. The file
is a JSON list:

```
[
  {"op": "create", "group_id": "<group-id>", "resource_type": "data_package", "resource_id": "<package-id>"},
  {"op": "delete", "grant_id": "<grant-id>"}
]
```

`--requirement required` is **Automatic**. Leave it out for **Optional**.

Run these from your own terminal. Your chat agent works without admin
rights: it can read admin lists such as `agnes admin group list` or
`agnes admin grant list`, but it cannot make admin changes, and it sees data
only through the grants of your other groups. It still knows you are an
admin: `whoami` in a chat reports `person_is_admin`, and a refusal tells you
the chat acted without your admin rights rather than that you are not an
admin.

Unless your administrator has turned off admin reads in chat, your own web
chat with your default agent works with your admin rights: its tools and the
`agnes` command in the chat read admin lists and settings the way your own
`agnes` login does, `whoami` reports the chat as admin, and it can make admin
changes, some of which wait for you to approve them on a card in the chat.
Its admin tools that only read run without asking you. The two source previews
and the sensitivity backfill estimate count as changes, so they follow the
same rules as an admin change.
Your other agents have no admin tools until you turn on **Admin tools** in the
agent's panel, which applies to your own conversations with that agent only.
Only an agent with access to all your data, connections, memory and plugins
can have them. When you ask an agent without admin tools for something that
needs admin rights, it tells you where to turn them on.
Conversations you share with other people, someone else's agents, narrowed
agents, and Slack or Teams conversations keep working without admin rights.

## Best practices

- **Grant to groups, not people.** Even for one person, create a group
  named for the job, like `finance-close`. When someone joins or leaves, you
  change a membership and every grant follows.
- **Use least privilege.** Start from nothing and add. Be careful with
  grants to **Everyone**, because they reach every account, including ones
  created later.
- **Mirror your directory.** If your instance syncs Google or Microsoft
  groups, grant to those groups, so HR changes in the directory flow through
  on their own.
- **Keep Admin small.** Admins bypass every grant and see every table.
  An admin can pause their own admin mode from their
  [Access settings](/settings/access#admin-mode) to avoid using admin powers by accident.
  The pause belongs to that browser: pages and admin actions behave as the
  admin's groups allow, while commands signed in with a token keep admin
  powers. The pause also filters the admin's rows by every table access
  policy, like any other person, and the tables, plugins, decision rights,
  usage tables, hidden data packages and other people's collections the
  admin reaches follow the admin's groups too. Your access summary on the same page shows the
  tables and counts the pause leaves you while it lasts.
- **Keep super admins fewer still, and give the rights to groups.** If
  your instance uses super admin mode, name a few super admins and give
  Transcript access, Audit log access and Full data access to the small groups that need them,
  so reading people's conversations stays a decision somebody made.
- **Simulate before you promise.** Run [Simulate a
  person](/admin/users) before you tell anyone they have
  access, and again when they report that something is missing.
- **Give policied tables their own package.** Share it only with the groups
  the policy is written for. Then someone outside those groups is refused
  outright instead of getting a confusing empty table.
- **Remember what {{ brand }} cannot scope.** {{ brand }} controls who can
  use a connection. The connection's own account decides what it can see in
  the source system. To limit a group to one project or folder upstream,
  use a narrower connection.
