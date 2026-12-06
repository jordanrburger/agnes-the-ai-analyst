---
title: "Admin guide: service accounts"
summary: The accounts your automations run as, the only rights they may hold, and how to limit their tokens.
section: For admins
order: 25
requires: service_accounts_v2
audience: admin
---

A service account is an account a program uses instead of a person: a
nightly sync, a CI job, an integration. It never signs in, is never an
admin, and is not reached by grants to everyone. It reaches what the
groups you put it in are granted, what is shared with it directly and the
artifacts it creates itself, and its tokens keep working when the person who
set it up leaves.

## Create one

On [People](/admin/users), choose **+ New service account** and give it a
name, a slug, a purpose and an owner group, or use the CLI (below). Its
address becomes `<slug>@service.local`. The name is plain text with at least
one visible character and at most 120 characters. Line breaks, tabs and
invisible formatting characters are refused.

{{ brand }} also creates a group named `svc:<slug>` with the account as its
only member (untick **Create its own group** in the dialog, or `--no-group`
on the CLI, to skip it). Grant that group what the
automation needs on [Access](/admin/access), so everything the account can
reach is on one line. You can still add the account to other groups, for
example when a sync should read what a team reads.

Each service account names an **owner group**, the team answerable for it,
and a **purpose**, a sentence on what it is for. Set both when you create
the account, and change them later with **Edit** on its page or with
`agnes admin service-account update`. The owner group is Admin unless you
choose another; Everyone cannot be chosen as the owner. If the owner
group is deleted, the account has no owner until you set a new one.

## The service account's page

On [People](/admin/users), select a service account's name to open its page.
It shows its owner group and purpose, the groups it is in (its own group
marked), everything those groups are granted, and its tokens with what each
can do, when it expires and when and from which address it was last used.
When the account has [job rights](#job-rights), the page shows them too.
Where apps run as the account, **Apps running as this account** lists them,
each linked to its page, with the last run of each of their jobs. From there you mint and revoke its tokens, edit it, and deactivate or
activate it. `agnes admin service-account show <slug>` lists the same.

## What a service account may hold

A service account may hold only data-sharing grants:

- data packages,
- collections and the files in them,
- MCP servers,
- artifacts.

Every other right is refused, among them Transcript access, Audit log
access, memory curation, Build apps and the Agent Wallet. Adding a service
account to a group that holds such a right is refused, and so is granting
such a right to a group a service account is in; the refusal names the
account, the group and the right. Remove the account from the group, or
grant the right to a group without it. A service account cannot join the
Admin or the Everyone group either: a grant to everyone never reaches it, so
grant what it needs to its own group.

These checks apply while **Service accounts for automations** is on in
Instance settings. Turning it on does not re-check what an account was given
while it was off, so run `agnes admin service-account show` for each account
then and review its groups and grants.

## Tokens

Mint a token with **Mint token** on the account's page or its row on
[People](/admin/users). A token is minted only from your signed-in session in
the browser, never with another token, so `agnes admin service-account token`,
which signs in with a token, is refused and points you to the dialog. It is shown once, so copy it
into the automation's secret store right away. Deactivating the account
stops every token it holds at once. A token's name is plain text of at most
200 characters: line breaks, tabs and invisible formatting characters are
refused.

A token lasts 90 days unless you set an expiry when you mint it (at most a
year). Change the 90 days for every new token with **Service account token
lifetime** in [Instance settings](/admin/server-config). Every admin gets an
item in Needs you 14 days before a token expires, naming the account, the
token and when and from which address it was last used, and opens the account's page, so you can replace
it in time: mint the new token, put it in the automation's secret store,
then revoke the old one. Change the 14 days with **Warn before a service
account token expires**.

## Token scopes

A token can do less than its account. Mint it with **token scopes** and it
reaches only the routes they name, so a copy that leaks from a CI system
cannot do anything else. A token scope never gives the account more than its
groups are granted.

- `read:data` reads data: queries, the catalog, table schemas and samples,
  downloads, metrics and the glossary. Nothing else, not even its own
  account details.
- `directory-import:<source>` lets a job refresh one directory source, for
  example `directory-import:hr`, through `PUT /api/directory/sources/hr` and
  that source's absences through `PUT /api/directory/sources/hr/absences`, and
  nothing else (see [Admin guide: the
  directory](/documentation/admin-directory#refresh-from-a-job)). Mint it in
  the **Mint token** dialog with the kind **Directory import**. The import is
  planned and applied in one step and the directory's guards apply to it.
- `write:own-groups` lets a job create owned groups and change the ones its
  account owns: members and deletion.
- `read:user-lookup` lets a job find the user id of a person by exact id,
  email or linked identity.
- `write:service-problems` lets a job tell every admin about a problem it
  cannot fix itself, such as a failed run.
- `write:access-policies` lets a job replace the access policy of the tables
  you allowed it to write.

You cannot mint the last four listed here yourself. They are [job rights](#job-rights):
{{ brand }} puts them only on the token of one job run.

In the **Mint token** dialog, **Only read data** is ticked, so a new token
gets `read:data`; untick it only when the automation needs more. A token
without token scopes reaches everything its account may. A request
the scopes do not cover is refused with "Token scope does not allow this
request".

With `features.sharepoint_site_registration` on, the dialog also has the kind
**SharePoint site registration**: pick a SharePoint connection that names the
account as a site registrar, and the token can only add, remove and list that
connection's sites. See [SharePoint](/documentation/admin-sharepoint).

The kind **Directory import** mints a token with `directory-import:<source>`
for the source you pick: one the directory already imports, or a new name,
which becomes a source with the job's first import. The token has a name and
an expiry like any other; `admin` and names starting with `sync:` are kept for
{{ brand }}.

## Running an app as a service account

A hosted [app](/documentation/data-apps) that does a job for everyone, such
as a nightly sync, can run as a service account instead of as the person who
built it. Where your admin has turned on **Service apps**, an admin opens the
app's page, picks **Service account** and the account in **Data identity**,
and saves. {{ brand }} redeploys the app with a token that belongs to the
account: the app reads with the account's grants and keeps working when its
owner leaves. Only an admin binds an app or moves it back to its owner or to
each viewer. `agnes admin service-account show` lists the apps that run as an
account.

Such an app is a service app. People see it in their apps only when it is
shared with them, marked **Service app** with the account's name; admins find
every one in Admin › Apps and under **Apps running as this account** on the
account's page. Only an admin shares it with a group or with everyone, after
confirming that everyone in that group will see what the account may see.
Binding an app that is already shared asks for the same confirmation.

Deactivating the account revokes the tokens of every app that runs as it, so
those apps stop reading data. The Deactivate and Delete dialogs name those
apps before you confirm. Turning the account back on does not restore
them: an admin redeploys the app, or the app gets a new token at its next
daily credential renewal.

## Job rights

Where your admin has turned on **App jobs**, the [jobs](/documentation/data-apps#running-jobs-on-a-schedule)
of an app bound to a service account can do a little more than read data.
Tick **Job rights** when you create the account or with **Edit** on its page:

- **Manage its own groups** (`write:own-groups`): create owned groups that
  only it changes, set their members and delete them. It can take any free
  group name, and directory syncs skip its groups.
- **Find users** (`read:user-lookup`): find the user id of a person by exact
  id, email or linked identity, and nothing else about them. Someone who has
  never signed in is not found until their first SSO sign-in.
- **Report service problems** (`write:service-problems`): tell every admin
  in their inbox about a problem the job cannot fix itself. New problems in
  one report share one post to the instance alert webhook, even when earlier
  problems remain open. Repeating or closing a problem sends no further post.
  A post the webhook does not take is tried again for about two hours, unless
  its problems are closed by then.
- **Write access policies** (`write:access-policies`): replace the access
  policy of the tables you allowed the account to write, with the same checks
  as your own edit: the table must not be distributed, the policy needs a note,
  and every change keeps a revision. The account then decides which rows
  people see on those tables, including all of them, so give it only to an app
  you trust with that. One job should write a table; two jobs writing the same
  table overwrite each other.

An integration that runs outside {{ brand }} cannot use job rights: you cannot
mint them on a token, so it has to run as a hosted app job.

An account has no job rights until you give them. Changing them deletes
the tokens of the jobs that are running for its apps at once: those runs lose
their access to {{ brand }} and fail, and the next runs get the new rights. {{ brand }} puts them only
on the token of one job run of an app bound to the account, never on the
app's web part and never on a token you mint. Each job run token also names
its app: it reads data and its own app's tables and files, and nothing of
another app. It stops working as soon as the run ends.

Job rights belong to the account, not to one app. Two apps bound to the same
account get the same job rights, so bind an app that should not have them to
another account.

## Access policy tables

On a service account's page, **Access policy tables** lists the tables whose
rules its jobs may write. Add a remote or server-only table there, and give the
account the **Write access policies** job right. Allowing a table does not let
the account read its data: data-package grants remain separate.

A table has one allowed writer account. Remove that account's allowance before
assigning another. New allowances apply from the next job run, even if the
current run has not yet received its token. Removing an allowance takes effect
as soon as the removal finishes; a write already holding the table lock finishes
first. Adding it back does not let an old run resume writing.

Configure only one writing job per table. Two apps bound to the same allowed
account can otherwise overwrite each other's rule. You can prepare or remove
allowances while **Synced row rules** is off; jobs write only while it is on.

```bash
agnes admin service-account policy-tables list sync-dw
agnes admin service-account policy-tables add sync-dw orders
agnes admin service-account policy-tables remove sync-dw orders
```

## Tips

- **One account per automation.** A leaked token then reaches only what one
  job needs, and the audit trail names the job.
- **Grant to its own group.** Add a service account to a team's group only
  when the automation really should read everything that team reads.
- **Write the purpose.** Whoever finds the account in a year reads there
  what it is for and which team to ask.
- **Publishing a report on a schedule?** Mint its token without token
  scopes; [Publishing an artifact on a schedule](/documentation/artifact-scheduled-publishing)
  walks through the whole job.

## From the CLI (technical)

```bash
agnes admin service-account create "Warehouse sync" --slug sync-dw \
  --purpose "Nightly warehouse load" --owner-group "Data team"
agnes admin service-account show sync-dw
agnes admin service-account update sync-dw --purpose "Nightly load and checks"
agnes admin service-account update sync-dw --owner-group ""
agnes admin service-account update sync-dw --job-right write:service-problems
agnes admin service-account update sync-dw --no-job-rights
agnes admin service-account revoke-token <token id>
agnes admin service-account deactivate sync-dw
```

Mint tokens with **Mint token** in the browser: the CLI signs in with a
token, so `agnes admin service-account token` is refused there.
`--owner-group` takes a group's name or id; an empty value gives the account
back to Admin. `--job-right` can be given several times, on `create` and on
`update`; on `update` it replaces the account's job rights, and
`--no-job-rights` takes them all away.
