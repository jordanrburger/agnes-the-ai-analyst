# SharePoint document-level access

How Agnes decides who may read a SharePoint document, how fast a change in
SharePoint reaches Agnes, and how an admin switches an instance from the
collection model to the document model and back. This page is written from
the admin's and the API caller's view. The end-user version is the admin guide
shipped with the image (`app/user_docs/admin-sharepoint.md` → *SharePoint read
model* and *SharePoint document permissions*); this page adds the operational
detail and the known gaps. Design and decisions:
[`superpowers/specs/2026-09-30-sharepoint-document-level-access-design.md`](superpowers/specs/2026-09-30-sharepoint-document-level-access-design.md)
(v7; the `D`, `N` and `O` numbers below refer to it).

Words used here (see also [`GLOSSARY.md`](../GLOSSARY.md)):

| Word | Meaning |
|---|---|
| **Read model** | the instance setting `sharepoint.read_model`: `collection` or `document` |
| **Permission Walk** | one listing of a library that reads who may open every folder and file with its own permissions |
| **ACL Set** | one list of principals that may open an item; many documents share one set |
| **ACL Binding** | the link from one Agnes document to the ACL Set that applies to it; `verified` or `unverified` |
| **Membership Snapshot** | a person's Entra groups, owned Microsoft 365 groups and account state, read from Microsoft Graph; site groups have their own snapshots |
| **SharePoint Origin** | whether an Agnes document came from SharePoint (`sharepoint`) or not (`non_sharepoint`), stored as `corpus_files.sp_origin` |

## Two read models

The setting is `sharepoint.read_model` (*How SharePoint access is decided*,
under Privacy → Advanced in `/admin/server-config`). Default `collection`.

**Collection model (`collection`).** A SharePoint document is readable by
everyone who can read the collection it sits in. Collection grants
(`resource_grants`, see [`RBAC.md`](RBAC.md)) decide. SharePoint's own
permissions are read and shown on the connection panel, but they decide
nothing.

**Document model (`document`).** Each SharePoint document is checked
against its own SharePoint permissions. A person reads a document only when
**all** of these hold:

1. **Identity.** The person signed in through the instance's Entra SSO at
   least once, so their Agnes account is linked to one Entra user (same
   tenant, same object id). A person who signs in only in another way (Google,
   e-mail link) has no link and reads no SharePoint document.
2. **Membership Snapshot.** Their snapshot has completed at least once, is
   younger than `sharepoint.access.max_age_hours`, and the account is enabled
   in Entra.
3. **ACL Binding.** The document has a `verified` binding to an ACL Set.
   When two connections cover one drive, the binding stays with the
   connection whose ACL Set it uses, also after the other connection syncs an
   edit of the file, so that connection's permission updates keep reaching it.
4. **ACL Set.** The set was read successfully (status `ok`) within
   `max_age_hours`, and the library it belongs to had a completed walk or
   delta read within the same limit.
5. **Principal match.** The set names the person, one of their Entra or
   Microsoft 365 groups, a SharePoint site group that contains them, or a
   tenant-wide claim they hold.
6. **Collection.** They may also read the collection the document sits in.

Point 6 means the collection grant still applies, on top of SharePoint. A
SharePoint collection granted to **Everyone** therefore means "SharePoint
decides". A collection granted only to a narrower group is narrowed further
for everyone outside that group, even when SharePoint would allow them.

The tenant-wide claims ("Everyone", "Everyone except external users") are
given only to Entra users whose user type is `Member`. Guests do not get them.

Documents whose origin is `non_sharepoint` (uploads and other sources) keep
the usual collection rule in both models.

These surfaces follow the check: knowledge and collection search (snippets
included), the Library and its entity facets, file lists, previews, raw files,
chat document links, the knowledge graph (an entity exists for a person only
when they can read at least one of its documents, and every name shown comes
from a readable document), digests, corporate memory delivered to a person,
agent memory notes, the workspace prompt, and `agnes pull` (which ships no
SharePoint content in document mode). REST, CLI, MCP and the web chat agent
reach documents through the same check. A collection in which the person can
read no document is **not listed at all**, every count covers only
documents they can read, and the SharePoint folders a collection's source
names are only those that hold a document they can read. The admin guide has
the full list.

The check is in `src/sharepoint_access/predicate.py` and
`src/sharepoint_access/scope.py`. Readable ACL Sets are cached per person for
at most 60 seconds; every job that changes access data clears the cache on
all processes.

### Known gaps

Some features, mostly those that build something new from many documents, do
not yet follow each person's SharePoint permissions in every case:

- **Scheduled runs, memory learned outside a web conversation, and continued
  chats** — #4063 "Security: data access wider than the data's own rules
  (owner-run triggers, Slack channel answers, admin bypass)". A schedule and
  **Run now** run with the agent owner's access and the approvals the owner
  gave in advance, so a scheduled run that holds an approval for a write tool
  can copy what the owner reads to a place others read. Knowledge from a
  session on an analyst's laptop, a note written outside an Agnes
  conversation, and memory items made before the document model have no
  record of the documents they came from, so they are delivered as before. A
  continued chat still has the earlier answers after the person lost access.
  Two cases of #4063 are closed: a run started by an inbound trigger or an
  artifact watch only reads and reports to its owner
  ([`agents.md`](agents.md#runs-started-by-outside-text)), and a Slack or
  Teams channel answer never uses a collection read in `document` mode. A
  channel thread from before that rule keeps its earlier answers.
- **Documents whose SharePoint origin is not proven** — #4670 "SharePoint
  Origin: GLOSSARY promises fail-closed for unproven origin, classifier marks
  only four cases". Such a document follows the collection rule only.
- **Memory review** — #4063, [sixth to eighth case](https://github.com/keboola/agnes-the-ai-analyst/issues/4063#issuecomment-6336285729). Curators and admins see the text of memory proposals and
  items, with their history and evidence, without the document check. A
  proposal that contradicts existing items copies their text into a decision
  request for the domain's owners and voters. The note counts in "remembered
  notes" notifications and in the admin summary count all notes.
- **Copies** — #4063, [ninth case](https://github.com/keboola/agnes-the-ai-analyst/issues/4063#issuecomment-6336285729), already decided in the #3787 design (D17). A chat file saved to the Library and a collection file
  published as an artifact are new content with their own access. Agnes does
  not record which SharePoint documents they came from; the person who saves
  or publishes the copy is responsible for who can read it.
- **Admin views of conversations** — #4063, [third case, extended](https://github.com/keboola/agnes-the-ai-analyst/issues/4063#issuecomment-6336285729). Session transcripts, session analysis and
  the conversation export are admin-only (with super admin mode on, they need
  Transcript access instead), and they show tool results with document
  passages without the document check, also to a reader whose credential is
  limited to the data stack.
- **Collection name and description** — #5243. A person who can read one document of a
  collection sees its name and description in full. For a collection an admin created
  from a SharePoint scope they carry that scope's folder path, and a collection fed
  by several scopes can carry another scope's.

In the `collection` model, Library entity facets and typeahead can show names
from collections the person cannot read and ignore corrections — #4341
"Library entity facets and typeahead show names from unreadable collections
and ignore corrections". The document model does not have this gap.

### Fail-closed cases

In the document model a SharePoint document is hidden (for everyone except an
admin with the `all` surface, see below) when:

| Case | Shows up as |
|---|---|
| the person has no Entra SSO link | no snapshot exists for them, so they are not counted in `membership_snapshots` |
| their snapshot belongs to an Entra object that none of their sign-in identities names | `membership_snapshots.no_identity` |
| their snapshot never completed | `membership_snapshots.never_complete` |
| their snapshot is older than `max_age_hours` | `membership_snapshots.stale` |
| their Entra account is disabled or deleted | `membership_snapshots.disabled` |
| Agnes does not know whether their Entra account is enabled | `membership_snapshots.state_unknown` |
| the document has no binding, or only an `unverified` one | `unbound_sharepoint_files`, `readiness.files_not_ready` |
| its ACL Set failed to read (`partial`) or is older than `max_age_hours` | `acl_sets` by status per drive |
| its library was never walked, or its permission data is older than `max_age_hours` | drive `not ready`, `not_walked_scopes` |

On the DuckDB app-state backend the document model is never enforced: the save
is refused (see Errors), and the collection model applies.

A failed refresh attempt alone hides nothing: the last complete snapshot or
ACL Set stays in use until it is older than `max_age_hours`. So a Microsoft
outage hides content only after about `max_age_hours` (default 24 h). A
site group whose members Agnes may not see (`forbidden`), or whose snapshot is
stale, adds no one, but the other entries of the same ACL Set still count.

## What Agnes does not model

- **Organization and anyone links grant nothing (N1, D11).** A person who
  opened an organization-wide link is a reader in SharePoint, but SharePoint
  search does not show them the document, and neither does Agnes. Links of
  the `users` kind grant access to the people named on them. The connection
  panel counts redeemed organization links (items, bound documents and
  redeemers), and the walk logs each one. To give such a person access, share
  the document with them directly in SharePoint.
- **Ignored permission entries (N9).** An entry Agnes cannot resolve grants
  nobody: a site group whose members only its members may see, an unknown
  link or principal shape, or a permission level that is not read, write or
  owner. The rest of the ACL Set still counts, because SharePoint item
  permissions only grant and never deny. The panel counts ignored entries by
  reason; each is logged with site, library, item and permission ids.
- **A person entry without its Entra user (`siteUser:login`).** Graph returns
  a person entry with only the SharePoint site-user part
  (`grantedToV2.siteUser`, login `i:0#.f|membership|<upn>`) and without the
  Entra user (`grantedToV2.user`). Agnes matches people by their Entra id, so
  it cannot map the entry and ignores it with reason `unmapped_shape`. Two
  causes are known, both verified on a test tenant:
  - **The Entra account was deleted.** SharePoint keeps its own site-user
    record and the old permissions. Graph drops the `user` part about 4
    minutes after the deletion and returns it about 3.5 minutes after a
    restore. A disabled account keeps its `user` part. A deleted site
    collection admin is a common case: its entry then appears on every item
    of the site.
  - **A guest who has not accepted the invitation yet** (the login contains
    `#ext#`).

  The effect only takes access away: the person cannot sign in to SharePoint
  either, so Agnes hides nothing that SharePoint would show them. Agnes
  deliberately does not match the entry by UPN, because a UPN can later be
  given to a new person, who would then get the old person's access. An
  admin does not need to do anything. To clean the entry up, remove the old
  permission, or the site collection admin entry, in SharePoint.
- **Restricted site access and restricted content discovery** (SharePoint
  Advanced Management) cannot be read with read-only consent, so a site counts
  as not restricted. Custom permission levels without "Open Items" may be
  reported as read. The customer's IT confirms before the switch that neither
  is in use; the panel lists sites with such levels.
- **Conditional Access** (device, location) is not evaluated.

## The admin bypass (N5)

An Agnes admin reads SharePoint content the same way they read tables
([`table-access-policies.md`](table-access-policies.md) → *The admin bypass*):

| Credential | Surface | SharePoint documents in the document model |
|---|---|---|
| browser session | `all` | all |
| PAT with surface `all` | `all` | all |
| PAT with surface `stack` (what `agnes init` and `agnes login` create) | `stack` | only what SharePoint allows the admin |
| web chat agent (its token has scope `chat`) | `stack` | only what SharePoint allows the admin |
| MCP OAuth token | `stack` | only what SharePoint allows the admin |

So an admin with no SharePoint access of their own loses SharePoint content
**in web chat** after the switch, while the browser pages and previews still
show it. This was seen in the dev rehearsal and is intended (N5): the chat
agent never runs with the bypass. Non-admins are always filtered.

The bypass has three limits, the same as for tables. An admin who paused admin
mode reads documents by their own SharePoint permissions for the length of the
pause. With super admin mode on, the "all" rows of the table above hold only
for a person granted the Full data access right
([`RBAC.md`](RBAC.md#full-data-access)); every other admin reads by their own
SharePoint permissions on every credential. And a read that uses the bypass is
marked in its audit row (`params.admin_bypass`, naming the collections), in
either mode. With super admin mode off, every member of `Admin` on a browser
session or an `all`-surface PAT still reads every document.

## Freshness and latency

How a change in SharePoint or Entra reaches Agnes, in the document model, at
the default settings. "Applied" means the next read in Agnes follows the
change.

| Change | Path | Typical | Bound |
|---|---|---|---|
| file permission changed, file moved under other permissions | drive security webhook → `sp-delta` | within about a minute of the notification | 5-minute dispatch if the notification is lost |
| folder, library or site permission changed | webhook → `sp-delta`, change log or path re-read, re-walk as fallback | minutes | the re-walk: about 45 minutes per million items |
| person added to or removed from a SharePoint **site group** | drive security webhook → site-group refresh of that site; 15-minute site-group refresh as backstop | about 1–2 minutes | notification delay + 30 s + job pickup; 15 minutes without a subscription |
| person added to or removed from an **Entra or Microsoft 365 group**, account disabled or deleted | Membership Change Tracking: a Graph change notification on `/groups` or `/users` starts the directory delta read at once, and the 5-minute read is the safety net; the people affected are refreshed 30 s after the read; an admin Refresh Now or the person's own *Refresh my access* applies it at once | about 1–2 minutes with change notifications; seconds after a refresh by hand | about **5.5 minutes** when a notification is lost or the instance has no public HTTPS URL; without `GroupMember.Read.All`, or in the `collection` read model: `membership_refresh_interval_hours` + one 15-minute tick, about 2 h 15 min |
| new person signs in through SSO for the first time, or signs in with a missing or stale snapshot | the sign-in marks the snapshot due and starts the users refresh (#4671, `document` read model) | seconds | 15 minutes in the `collection` read model |
| content edited, added, deleted | webhook → `sp-content-delta` | `extraction.webhook_min_interval_s` (300 s) + about 15 s | 5-minute dispatch |
| anything missed | ACL Set refresh (`refresh_interval_hours`), reconcile (`reconcile_interval_hours`), daily re-walk | — | — |

**What admins see.** When every drive of a connection is managed by the
content delta, its card in Admin → Data sources shows **Last sync**: the
oldest drive's last completed content round (`sp_drives.content_synced_at`),
"Not synced yet" while any drive has none. The crawl's Last run and Next run
are hidden there, because in the document model the crawl no longer runs on
a schedule (`extraction-run-due` skips such a connection) and its date stops
meaning anything. Run now still starts a crawl by hand, and the card's
Crawls list shows the crawls of the last 7 days ("No crawls in the last 7
days" when there are none). A Last sync older than an hour marks the source
**Stalled** in the Data sources list: the 5-minute dispatch reads every drive
far more often, so a gap that long means the content delta is not finishing.
The card's **Spent** is still the cost of the last crawl; the content delta's
own cost is not attributed to the connection yet.

**What operators see.** `GET /metrics` reports four gauges per connection,
read from the database at scrape time by the web process, so a hung worker does
not silence them: `agnes_sharepoint_content_stale_seconds` (age of the oldest
drive's last content round, the same value as Last sync),
`agnes_sharepoint_content_unsynced` (1 while a drive has no content round yet),
`agnes_sharepoint_acl_stale_seconds` (age of the oldest drive's last permission
read) and `agnes_sharepoint_crawl_stalled` (1 while a running crawl or shard is
Stalled by `extraction.stall_after_s`). A stall usually logs no error: a crawl
that renews its job lease without progress, or a content delta deferred behind a
running crawl, simply stops moving these numbers. The Keboola fleet alerts on
them in Datadog; on another deployment, scrape `/metrics` and alert on, for
example, `max by (connection_id) (agnes_sharepoint_content_stale_seconds) > 21600`
for 15 minutes, `agnes_sharepoint_content_unsynced == 1` for 6 hours,
`agnes_sharepoint_acl_stale_seconds > 3600` for 15 minutes and
`agnes_sharepoint_crawl_stalled == 1` for 30 minutes. Known causes besides a
fault: a crawl started by hand defers the content delta until it ends or its last checkpoint is older than `extraction.stall_after_s` (the content delta then logs `stalled crawl ignored`), and a
full re-listing of a large drive commits no round until it reaches the end of
the feed. A content-delta run that retries failed files (the periodic reconcile, or an
admin's retry) does so before it reads the feed, but stops after
`extraction.retry_replay_budget_s` (900 s by default) and logs `replayed failed items`
with `time_boxed=True`; the next retry starts with the files tried longest ago, so a
large backlog is worked through over several runs while new changes are not held up.
`agnes admin sharepoint access status <connection_id>` shows which
drive is behind.

**Permission changes** arrive through the drive's change-notification
subscriptions, created with security notifications included
(`includesecuritywebhooks`), and through delta reads. The webhook handler
(`connectors/sharepoint/access/webhook_route.py`) only records that the drive
needs a read and enqueues `sp-delta` (permissions), `sp-content-delta`
(content) and a site-group refresh of the drive's site (see below). A 5-minute dispatcher (`sp-freshness-dispatch`) is the backstop for
a lost notification. Microsoft must reach the instance's public URL; an
instance it cannot reach runs on the 5-minute dispatch alone.

**Content changes** come from one `sp-content-delta` run per connection and
drive. Each run reads the change feed of the whole drive, because Graph has no
per-folder feed for SharePoint libraries, and acts only on files inside the
connection's own folders. A file that moved out of those folders is removed
from the collection only if this connection indexed it, and only if no other
connection that writes to the same collection still tracks it; then that
connection decides. A file this connection never indexed is left alone, even
when another connection's run has indexed it a moment ago and not yet saved
that. A file that the
sync skips as unchanged is checked against the collection first, and is
indexed again when the collection no longer has it.

**Site group changes** do fire the drive security webhook. In the document
model, every notification for a walked library also queues a refresh of the
site groups of that library's site (an `sp-membership-part` job of kind
`site`, run 30 seconds later). Notifications that arrive while that refresh
is queued join it; one that arrives while it runs queues one more, because the
change may have landed after its read. So a burst gives at most one queued and
one running refresh per site. Microsoft sends the notification about 30–35
seconds after a site group change, and the change reaches Agnes in about 1–2
minutes: measured on a test tenant, 67 seconds for a removal and 76 seconds for
an addition (group assigned directly on a file). When the group is assigned on
a folder or the whole site, Microsoft answers the permission delta with `410`
instead, and that path also refreshes the site groups (41 seconds in the same
test). It needs no new consent; the cost is one site-group read plus one
members read per group of that site, at most once per site every 30 seconds.
In the collection model this does not run.

**Entra and Microsoft 365 group changes** do not come through the drive
webhooks: Microsoft sends no drive notification for them. Membership Change Tracking
(below) tells Agnes *who* changed; the new membership itself is always read
from Graph by the membership job `sp-membership-refresh`, which, like the
scheduled site-group backstop, runs every 15 minutes per connection and
enqueues one part per site and one part for users
(`app/worker/kinds_sharepoint_access.py`):

- the **site** parts re-read every SharePoint site group of the site on every
  run;
- the **users** part re-reads the people who are due
  (`refresh_due_users` in `connectors/sharepoint/access/memberships.py`).

A person is **due** when their snapshot is older than
`sharepoint.access.membership_refresh_interval_hours` (default 2), when they
have none, when their last attempt failed more than 10 minutes ago, or when
someone **marked them due now** (`refresh_requested_at` on
`sp_membership_snapshots`) after their last attempt started. Marked people go
first, the newest mark first; then people with no complete snapshot; then the
oldest snapshot. The users part asks for the next due person again before each
person, so a mark that lands while it runs is picked up at its next step. It
records the start of each attempt (`attempt_started_at`) before its Graph
calls: a mark that lands during a person's refresh is newer than that start,
so the person is refreshed once more. Only the people actually tried are
recorded as failed when a part fails. A part stops after 45 seconds and queues
its continuation.

The users part of a connection runs one at a time under its own lease
(`sp-membership-users:<connection>`), not under the slot shared with
permission walks and ACL refreshes, so it does not wait for a walk. Graph load
stays capped by `rate_limit_ru_per_minute`. In the `document` read model,
walks, ACL refreshes, deltas and site-group reads may use 90 % of it and the
users part the whole budget, so the last 10 % is always left for membership
snapshots; in the `collection` model, where snapshots are not read, every
caller may use the whole budget, as before. A request the limiter
turns away gives its units back, so callers waiting for the next minute do not
use up that reserve. Measured on the test tenant with the budget lowered to
120 resource units per minute so a walk ran for two minutes: before the
reserve, a Refresh Now during the walk took 116 seconds; with it, 1.9 seconds.
Site parts still share the slot.

A person whose Entra account was deleted (Graph answers `404` for
`/users/{id}`) gets an empty snapshot with `account_enabled = false` at their
next refresh, so they read nothing; before, the old snapshot was kept until
`max_age_hours`.

**Membership Change Tracking** (#4639) finds the people whose groups or
account changed and marks them due. In the `document` read model the 5-minute
dispatcher bumps a read request for every connection and queues
`sp-directory-delta`, which reads two Graph delta feeds of the connection's
tenant (`connectors/sharepoint/access/directory_delta.py`):

- `/groups/delta?$select=members,owners`: a person added to or removed from a
  group, as a member or an owner, is marked; a group added to or removed from
  another group is expanded (`/groups/{id}/transitiveMembers`) and its people
  are marked; a deleted group (a group row with `@removed`) marks every person
  whose snapshot holds that group, from the local snapshots; a group row with
  no member change (a restored group, a rename) is expanded and marks only the
  people whose snapshot lacks it, so a rename marks nobody;
- `/users/delta?$select=accountEnabled,userType`: a person whose account was
  disabled, deleted or changed type is marked.

Only people with a linked Entra identity in the connection's tenant are
marked; other directory objects are ignored. A mark from a directory change
becomes due **30 seconds later**, and the users part is queued for that time:
Graph's `transitiveMemberOf` can lag the delta feed by a few seconds (up to
14 s measured on the test tenant), and a refresh read before it catches up
would keep the old membership. The marks of one page and the delta cursor are
stored in one transaction, so a crash re-reads that page and marks again,
which is harmless. A read stops after 30 seconds and continues in the next job.
In the `document` read model, a marked person whose refresh fails is tried
again after one minute until a refresh completes, and every 5-minute dispatch
queues the users part again while marks are waiting, so a mark is not lost
when a job is.

The first read of a connection, and a cursor Graph no longer accepts (`410`,
after about 7 days without a read), start from the latest state
(`$deltatoken=latest`) and mark every linked person of the tenant due, since
changes in between are unknown. A stale page link (`400` or `410` on a stored
`next_link`) is dropped and the read resumes from the last complete cursor.
A `403` means the app lacks the consent: tracking for that feed is **off** and
retried after an hour, and it turns live again by itself once the consent is
granted. An admin's `consent-check` whose delta probe succeeds ends that hour
at once and queues a read, so tracking is live again within seconds of the
grant. The groups feed needs Graph application `GroupMember.Read.All` (new
for this feature); the users feed needs `User.Read.All`, which the document
model already has. Each connection reads its own feeds, also when several
connections share a tenant. The state is per connection and feed in
`sp_directory_sync`, and `access status` shows it as
`membership_change_tracking` (`live`, `delayed` or `off`, last successful
read). A feed is **delayed** when a read it was asked for (by a notification or
the 5-minute dispatcher) has not finished within 5 minutes, also the first
read of a new connection, or when its last successful read is older than 15
minutes; a feed coming back from `off` is not delayed for its old last read,
and the 5 minutes of a request that waited out a backoff count from the end of
the backoff.
The next 5-minute dispatch after a feed turns delayed marks every linked
person of the tenant due once, since the changes it missed are unknown, and
queues the read and the users part again; it does not mark everyone again for
the same unfinished request. While a connection's tracking is delayed or off,
admins get one Notification, *Membership Change Tracking needs attention on N
connections*, which resolves itself once every connection is live; it is sent
only while the `document` read model is on. In
the `collection` read model tracking does not run. Cost on an idle tenant: two
delta reads per connection every 5 minutes, about 24 Graph requests (48 resource units) an hour.

**Change notifications.** Each connection also keeps two Graph change
notification subscriptions, on `/groups` and on `/users` (`changeType`
`updated,deleted`), pointed at the same receiver as the drive webhooks
(`POST /api/webhooks/sharepoint/{connection_id}`) with the same `clientState`.
A notification only starts the directory delta read: the receiver checks the
`clientState`, records the read request in `sp_directory_sync` and queues
`sp-directory-delta` before it answers `202`, and the delta feed, never the
notification, says who changed. If the request cannot be recorded, the
receiver answers `503` and Graph sends the notification again. A directory
notification never starts a content crawl. The read job creates the
subscriptions when they are missing, renews them within 3 days of expiry
(they are asked for 25 days, `AGNES_SP_SUBSCRIPTION_DAYS`), and re-creates
them after a webhook secret rotation. Before it creates one, it deletes this
connection's directory subscriptions that Graph still has but Agnes does not
know about (after a lost database or a failed run); it never touches drive
subscriptions. A `reauthorizationRequired` lifecycle notification renews the
subscription in the next read, a `subscriptionRemoved` one makes the next
read create a new one. Subscriptions need the webhook secret, `sharepoint.
enabled`, and a public HTTPS origin (`AGNES_BASE_URL` or `SERVER_URL`): without
them only the 5-minute read runs. They are removed when the `document` read
model is switched off (at the next 5-minute dispatch) and when the connection
is deleted. `access status` lists them under
`membership_change_tracking.subscriptions` (resource and expiry).

So an Entra or Microsoft 365 group change is applied within about 1–2 minutes
with change notifications: Microsoft's notification delay (13–67 seconds
measured on the test tenant), the delta read, the 30-second wait, and the
refresh itself. When a notification is lost, or the instance has no public
HTTPS URL, it is applied within about 5.5 minutes: up to 5 minutes until the
next delta read, Microsoft's own delay of 2–17 seconds before the delta shows
it, the 30-second wait, and the refresh itself. Without the consent, or in the `collection` read model, it is applied
at that person's next due refresh: after up to
`membership_refresh_interval_hours` plus one 15-minute tick. Measured on a dev
instance in the R1 rehearsal (2026-10-15), before tracking, at the default 2
hours: a removal from a Microsoft 365 group took **58 minutes**, a grant back
**83 minutes**, worst case about **2 h 15 min**. A grant and a removal take
the same path and the same time.

**Refresh Now** (#4617) marks people due now. For one person:
`agnes admin sharepoint access membership-refresh --user <user-id>` (`POST
/api/admin/sharepoint/users/{user_id}/membership-refresh`); it starts the users
part of every SharePoint connection in that person's tenant. For everyone:
`agnes admin sharepoint access membership-refresh <connection-id>`, or
**Refresh memberships now** in the connection's **Document permissions**
drawer on the data sources page; it marks every linked person of the
connection's tenant due and re-reads the site groups. A person refreshed this
way reads by the new snapshot within seconds; the read-time cache of who may
read what is cleared after each part. Deactivating the person in Agnes
(`agnes admin deactivate <email>`) still cuts sign-in and existing tokens at
once.

**At sign-in** (#4671), in the `document` read model, an Entra SSO sign-in
whose Membership Snapshot is missing (first sign-in, a relink to another
Entra account) or due on schedule (older than
`membership_refresh_interval_hours`) marks it due and starts the users part of
every SharePoint connection in the person's tenant, so the person reads their
documents seconds after the first sign-in. A fresh snapshot is left alone.
The sign-in never waits for it and never fails because of it. The audit record
is `sharepoint.membership_refresh_sign_in`. In the `collection` read model
nothing changes: the first snapshot comes with the next 15-minute run.

**Refresh my access** lets a person do the same for themselves, once a minute:
the *SharePoint documents* section of `/settings/access` (shown in the `document`
read model to a person with a linked Entra identity whose tenant a SharePoint
connection reads), `agnes auth sharepoint-refresh`, or `POST
/api/me/sharepoint-access/membership-refresh`. A second request within a minute gets
`429` with `retry_after_seconds`. The limit is a coordination lease per person,
so it holds across replicas; without a coordination backend it falls back to a
per-process limit. The audit record is `sharepoint.membership_refresh_self`.

Background research on push and delta for group membership is in issue #4639.

### Settings

All under `sharepoint.access` in `/admin/server-config` (Privacy). Read on
every use, no restart.

| Key | Default | Range | Meaning |
|---|---|---|---|
| `refresh_interval_hours` | 2 | 1–24 | how old an ACL Set may get before it is read again |
| `membership_refresh_interval_hours` | 2 | 1–24 | how old a person's membership snapshot may get before it is read again on schedule |
| `max_age_hours` | 24 | 1–72 | permission data older than this hides the content (fail closed) |
| `reconcile_interval_hours` | 3 | 1–24 | how often each library is fully reconciled |
| `rate_limit_ru_per_minute` | 1000 | 60–100000 | Graph resource units Agnes may use per minute per tenant |
| `drive_lock_wait_ms` | 2000 | 100–10000 | how long a change notification or scheduled check waits for a library a permission walk is committing before it skips; the walk's own commit or a following scheduled check makes up the skipped read later |

A save is refused with `sharepoint_access_invalid` unless
`refresh_interval_hours × 1.2 + 5 minutes < max_age_hours` (20 % jitter on
the ACL Set refresh, plus the 5-minute dispatch), and the same holds for
`membership_refresh_interval_hours`. The older `acl_sync.*`
settings drive the legacy mirrored-scope sync and play no role in the document
model.

## Switching to the document model

Rehearsed end to end on a dev instance (R1, 2026-10-15): ten libraries, about
1,700 files, six Entra test users. No document leaked and nobody was wrongly
denied in either model, and the rollback gave the same result as before the
switch.

### Before you switch

1. **Consent.** The connection's app needs read-only `Sites.Selected` (site
   role `read`) on Graph and on SharePoint for every connected site, plus Graph
   `User.Read.All`, and must use a certificate. For Membership Change Tracking
   it also needs Graph application `GroupMember.Read.All`; without it, group
   changes reach Agnes only on the membership schedule. If you already granted
   `GroupMember.Read.All` to the app of an Entra group source, grant it to the
   SharePoint app too, or use one app registration for both. Check with
   `agnes admin sharepoint access consent-check <connection-id>` (the
   `graph_group_delta` and `graph_user_delta` checks).
2. **Scopes.** Scope a whole library as a library (drive) scope, through the
   connection wizard. `agnes admin sharepoint scope bulk-add --path /` is
   accepted, but the crawl then finds 0 files (#4614).
3. **SSO.** Set up the Entra SSO sign-in, and have every person sign in once
   so their identity is linked. On an instance with a BigQuery connection in
   passthrough mode, the first sign-in may send an Entra user on to Google
   account linking; their Agnes session is already valid (#4618).
4. **Walk every connection.** Run `agnes admin sharepoint access walk
   <connection-id>` for **every** SharePoint connection, also old ones. The
   walk starts the membership job. Origin classification is instance-wide (see
   below): documents of a connection that was never walked, and documents left
   behind by a deleted connection, become invisible to everyone at the switch.
5. **Webhooks.** Make sure every connection has a webhook secret and
   subscriptions. The switch does **not** create them for a connection that
   never had any (#4616); it only upgrades existing subscriptions to include
   permission changes. To create them:
   - `agnes admin sharepoint webhook-secret rotate <connection-id>` (or
     `POST /api/admin/sharepoint/connections/{id}/webhook`);
   - then `POST /api/admin/sharepoint/connections/{id}/subscriptions/ensure`
     (no CLI verb yet). It creates one subscription per library, valid for
     about 25 days and renewed automatically.

   You can also do this right after the switch; until then permission changes
   arrive only through the 5-minute dispatch.
6. **Graph names.** Run `agnes admin graph alias-provenance rebuild` once, so
   entity names recorded before this feature are matched to their documents.
7. **Restricted sites.** Confirm with the tenant's IT that restricted site
   access, restricted content discovery and custom levels without "Open Items"
   are not used on the connected sites.
8. **Fact extraction budget.** If you run fact extraction on the content,
   decide the budget first: a running pass cannot be stopped cleanly (#4615).
   `extraction.facts.run_timeout_s` (default 3600 s) bounds one pass; there is
   no cost cap.

### The readiness check

`agnes admin sharepoint access status <connection-id>` (or `--json`,
`GET /api/admin/sharepoint/connections/{id}/access`) shows the same figures as
the connection's *Document permissions* panel. The switch screen itself shows
no readiness numbers. Before the switch, for every connection:

| Field | Ready when |
|---|---|
| each drive | `ready` (walk completed within `max_age_hours`) |
| `not_walked_scopes` | empty |
| `readiness.drives_walked`, `readiness.drives_fresh` | `true` |
| `readiness.unbound_sharepoint_files`, `readiness.files_not_ready` | 0, or a number you understand |
| `membership_snapshots` | `complete` equals the number of people who should read; each snapshot is counted once, in the first state that applies (see *Fail-closed cases*), and only `complete` ones can read |
| `entries.ignored_total`, redeemed organization links | numbers you understand (they grant nothing) |
| `site_groups` | `forbidden` groups are expected for SharePoint system groups (sharing-link and limited-access groups) |
| `subscriptions` | one per library, `security: true` |
| `readiness.origin_classification_pending` | any number; it is instance-wide, see below |

### The switch

Save `sharepoint.read_model: document` in `/admin/server-config`, or with
`agnes admin config apply`.

- If any document still waits for origin classification, the first save is
  refused with **422 `sharepoint_origin_classification_pending`** and starts
  the classification job. Save again a little later. On dev the job took about
  a second, and the second save applied.
- Within about 5 minutes the dispatcher takes over the content of every walked
  library, re-creates existing subscriptions with permission changes included,
  and moves an existing webhook secret into the vault.
- From the next read, users see only what SharePoint allows: collection lists
  and file lists both shrink, and a person with no SharePoint access sees no
  SharePoint collection. A chat question about a document the person cannot
  read gets "not found" with no citation.

**Origin classification is instance-wide.** The classification job
(`sharepoint-origin-classify`) marks a document `sharepoint` when it has a
Graph source id, sits in a collection that is a scope of **any** SharePoint
connection, has no source id but sits in a collection with Graph-sourced
documents, or is a file inside a SharePoint archive. Other documents stay
`non_sharepoint`. A `sharepoint` document of a connection with no walk has no
verified binding, so it is hidden from everyone except an admin on the `all`
surface. On dev this hit 16 files of a deleted and an old, broken connection.

### Rollback

Save `sharepoint.read_model: collection`. It is never refused and applies at
once; collection grants decide again. Existing subscriptions are re-created
without permission changes, the webhook secret stays in the vault, and the
first extraction may list each library in full once. On dev the rollback gave
the same results as the baseline before the switch, including admin web chat.

## Removing a connection

`agnes admin connection remove <id>` (`DELETE
/api/admin/source-connections/{id}`) cleans up the connection's SharePoint
state (#4612, #4619): its rows in the `sp_*` access tables, its crawl state
and crawl items. Its SharePoint jobs end with `connection_removed` on their
next run, and the 5-minute dispatcher also prunes the state of connections
that are already gone. The run history (`extraction_runs`) stays.

What happens to the connection's collections (#4620; a collection another
SharePoint connection still routes to is left as it is):

- a collection that holds documents is **kept**, as on a scope untick;
- an empty collection, or one an earlier failed removal already soft-deleted,
  is soft-deleted;
- in both cases, the grants the permission sync created are deleted; grants
  an admin made stay.

Nobody new gains access. With the bindings gone, no document of the removed
connection passes the document-model check:

| Read model | Before removal | After removal |
|---|---|---|
| Collection | admins, holders of sync-made grants, holders of admin-made grants | admins, holders of admin-made grants |
| Document | admins, people SharePoint allows | admins only |

Delete a kept collection in the Library when you no longer need it. Known gap:
the knowledge graph still shows facts and citations from a soft-deleted
collection to admins and, in the collection model, to holders of an
admin-made grant on it (#4663). Delete the drive subscriptions (`DELETE
/api/admin/sharepoint/connections/{id}/subscriptions`) and the webhook secret
(`agnes admin sharepoint webhook-secret delete <id>`) before you remove the
connection; its `/groups` and `/users` subscriptions are deleted with it.

## Errors

| Code | Where | Meaning and fix |
|---|---|---|
| `sharepoint_origin_classification_pending` (422) | saving `document` | classification started; save again in a few minutes |
| `requires_postgres_backend` (422) | saving `document` | the document model needs the Postgres app-state backend |
| `sharepoint_access_invalid` (422) | saving `sharepoint.access.*` | a value is out of range, or the refresh and max-age rule fails |
| `sso_identity_conflict` | SSO sign-in | the account is linked to another Entra identity (other tenant, reused e-mail); `agnes admin relink-identity <email>` if intended |
| `sharepoint_package_withdrawn` (403) | `agnes pull` | a knowledge package built with SharePoint content before the switch; the next packaging run rebuilds it |
| `no_drive_found` (409) | consent check | the app sees no library in the scoped sites; check the site grant |
| `webhook_secret_missing`, `public_url_not_configured`, `sharepoint_cert_unresolved`, `sharepoint_disabled` (409) | subscriptions ensure | set the secret, the instance's public URL, the certificate, or turn SharePoint on |
| `sharepoint_graph_error` (502) | subscriptions ensure | Microsoft Graph refused the call; retry, check consent |
| `vault_not_writable` (409) | webhook secret rotate | the vault cannot store the secret |

An admin endpoint called with a `stack`-surface PAT answers 403: it needs an
admin credential with the `all` surface.

## Troubleshooting

**A user sees no SharePoint content at all.** Check, in order:

1. Did they sign in through Entra SSO? Without the link there is no snapshot.
2. `membership_snapshots` in `access status`: is theirs `complete`, or
   `no_identity` / `never_complete` / `stale` / `disabled` / `state_unknown`? In the `document` read model a new
   person gets one seconds after the first SSO sign-in; otherwise within about
   15 minutes.
3. Do they use web chat as an admin? Web chat is filtered even for admins.
4. Is the collection granted to them (or to Everyone)? The collection grant
   still applies on top of SharePoint.
5. Is the library `ready`? A library with no completed walk, or with data
   older than `max_age_hours`, is hidden from everyone.

**One user sees too much or too little after a group change.** Group changes
in Entra or Microsoft 365 take about 1–2 minutes while
`membership_change_tracking` in `access status` is `live` and lists its
`subscriptions`, up to about 5.5 minutes when it lists none (no webhook secret
or public HTTPS URL), and up to about
2 h 15 min at default settings while it is `off` (no `GroupMember.Read.All`;
the line says which permission is missing) or in the `collection` read model.
Site group changes take about 1–2 minutes when the library has a security
subscription, and up to 15 minutes without one. To apply a change now, run
`agnes admin sharepoint access membership-refresh --user <user-id>`; the
person's snapshot is read again within seconds, also while a permission walk
runs. The person can do it themselves with *Refresh my access* on
`/settings/access` or `agnes auth sharepoint-refresh`. To cut sign-in and tokens too, `agnes admin deactivate <email>`.

**A library shows `not ready`.** It was never walked, or its permission data
is older than `max_age_hours`. Run `agnes admin sharepoint access walk
<connection-id>`; a running walk shows in `access status`. If reads keep
failing, check consent with `consent-check` and the drive's `last error`.

**Snapshots are stale or show `last_attempt_failed`.** The last complete
snapshot is still used until it is older than `max_age_hours`. Check that the
worker runs and that Graph `User.Read.All` is consented. Fix the cause; the
next 15-minute run retries, or run `agnes admin sharepoint access
membership-refresh <connection-id>` to retry everyone now.

**Many documents are hidden after the switch.** Look at
`unbound_sharepoint_files` and `not_walked_scopes`, and walk every connection,
also old ones. Documents of a deleted connection stay hidden in the document
model (only admins on the `all` surface read them).

**Permission changes arrive only every few minutes.** The connection has no
security subscriptions. Create them as in *Before you switch*, step 5, and
check `subscriptions` in `access status`.

**A fact extraction pass costs more than planned.** It cannot be stopped
cleanly (#4615). Setting `extraction.facts.enabled` to false only stops the
next pass, and a graceful worker restart lets the running pass continue. Set
`extraction.facts.run_timeout_s` before a large pass. On dev, fact
extraction cost about $0.004 per document with a small model.

## See also

- `app/user_docs/admin-sharepoint.md` → *SharePoint read model*, *SharePoint
  document permissions* (ships with the image)
- [`sharepoint-extraction.md`](sharepoint-extraction.md) — crawling SharePoint
- [`sharepoint-delta-and-permissions.md`](sharepoint-delta-and-permissions.md)
- [`table-access-policies.md`](table-access-policies.md) — the same bypass and
  surface rules for tables
- [`RBAC.md`](RBAC.md) — groups and grants
