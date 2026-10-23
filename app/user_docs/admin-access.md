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
[People](/admin/users). For the first-day setup order, see [Admin guide:
setting up your instance](/documentation/admin-guide).

## Groups

Two groups exist on every instance and can't be renamed or deleted:

| Group | What it means |
|---|---|
| **Admin** | Members can do everything and reach everything, whatever the grants say. Keep this group small. |
| **Everyone** | Every account joins it automatically when the account is created. A grant to Everyone reaches the whole instance. |

Create any other group you need, such as `finance`, `sales-emea` or
`data-team`. You can create one on [Access](/admin/access), or straight
from the **+ Invite person** flow on [People](/admin/users) while you add
someone.

### Where members come from

Membership can come from more than one place, and [Access](/admin/access)
labels each member with its source:

- **Added by an admin**: on Access, on a person's own page reached from
  [People](/admin/users), or with the CLI. Only these memberships can be
  removed in {{ brand }}.
- **Synced from Google, Microsoft or Okta**: if your instance syncs
  directory groups at sign-in, a person's groups are refreshed every time
  they sign in. Okta groups are read from Okta in the background instead,
  about every 15 minutes while the person is active, either per person or,
  when Okta only allows reading groups, per group whose name starts with a
  chosen prefix (new matching groups appear on their own); an admin connects
  Okta on [Instance settings](/admin/server-config). Synced groups are
  read-only in {{ brand }}. To remove someone from one, change the group in
  your directory; the change applies at their next sign-in or refresh. A
  group that comes from Okta is shown by its key with the Okta name as its
  description, and search finds it by either. Microsoft group sync is off
  unless your instance turns it on. It has two separate switches on
  [Instance settings](/admin/server-config): one for Microsoft sign-in,
  one for external SSO sign-in with Microsoft Entra ID. Both put a person
  into the same groups. Microsoft Entra groups can also be read in the
  background, with an app registration an admin connects on
  [Instance settings](/admin/server-config); then a change in Entra
  reaches {{ brand }} within about 15 minutes whichever way the person
  signs in.
- **System-managed**: the automatic Everyone membership, and the first
  admin set up when the instance was deployed.

To make someone an admin, add them to the **Admin** group.

An admin can also name one Okta or Microsoft Entra ID group, by its group ID,
as the admin group on [Instance settings](/admin/server-config). Everyone in
that group is then in **Admin** too, labelled as synced from that directory,
and leaves it when they leave the group, within about 15 minutes. Access will
not remove that membership; change the group in the directory instead. Keep at
least one admin added by hand, who does not depend on a directory, as a way
back in.

## Grants

A grant gives one group one resource. Resources include data packages,
Library collections, knowledge (memory) domains, marketplace plugins, MCP
tools and more. On [Access](/admin/access), groups are listed beside the
open group: pick one to see its members and what it can use, add people (or
invite someone who has no account yet), change a grant's tier, revoke it, or
use **Grant access** to give the group more. To start from
the resource instead, open [Access by resource](/admin/access/resources): it
lists everything that can be granted with the groups that hold it. Open one to
change a group's tier, revoke a grant or share it with more groups.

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

## Check before you tell someone: Simulate a person

Open [People](/admin/users) and pick the person. Their page walks their
groups, the grants those groups hold and each tier (**Effective access** and
**What their Library shows**). It shows exactly what they get and names what
is **not** shared with them. This is the fastest way to answer "why can't Maria see the
revenue package?"

To go one step further, **View a page as them** opens {{ brand }} with that
person's access, read-only, behind a banner with an exit button. Admin
powers are switched off while you view, and every change is refused. It
shows their Library, catalog and empty states exactly as they see them.
Starting and stopping the view is recorded in the [Audit log](/admin/activity),
and so is each of the person's own records you open while viewing (their
conversations, uploads, profile and the like), under your name.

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
- **Preview before you trust it.** The editor previews the result as a
  specific person or as a set of groups. Try more than one person,
  including someone who should see nothing.
- **People are told.** Anyone who queries a policied table is told they are
  seeing a filtered slice, so they don't mistake it for the whole table.
- **Admins are not filtered** when they use the browser. An admin's own CLI
  workspace token usually is filtered, like an analyst's.

A policy protects future reads. It does not recall copies. If a table was
copied to laptops before you attached a policy, those copies are removed at
each person's next `agnes pull`. Snapshots and exports already taken stay
where they are.

## Offboarding and tokens

A person's page, reached from [People](/admin/users), lists their groups,
their effective access and their access tokens, so you can offboard someone
from one place. The same page lets you correct the person's display name.
Accounts are deactivated from [People](/admin/users). To review personal
access tokens across the whole instance, open [Tokens](/admin/tokens).
A service account that {{ brand }}'s operator has protected cannot be
deactivated, deleted or removed from a group from here: the change is refused
as a protected identity. Its tokens and what its groups grant stay yours to
change. Ask your operator if the account has to go.
Memberships synced from your directory are removed at the source, as
described above.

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

agnes admin table-policy show <table>
agnes admin table-policy preview <table> --as alice@example.com
```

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
only through the grants of your other groups.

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
