# Access control (v14)

Two-layer authorization model:

- **App-level access** = membership in the seeded `Admin` user-group. Admins can do everything; everyone else is gated through resource grants. With the opt-in [super admin mode](#super-admin-mode) on, that group is called Content admin and no longer does everything: a smaller role, the super admin, decides who is an admin and holds the server configuration and system secrets, and reading other people's conversations and the audit log are two rights of their own.
- **Resource-level access** = generic `(group, resource_type, resource_id)` grants. A user has access to a specific resource if any of their groups holds a matching grant.

There is no role hierarchy, no session cache, no implies expansion, no module-author registration step. Every protected endpoint resolves authorization with one or two DuckDB queries.

---

## What this model does *not* govern

Agnes authorizes **its own entities** — registered tables, data packages, marketplace plugins, memory domains, and the other `ResourceType` values. It does not reach inside the systems it connects to.

A frequent and consequential misreading is that Agnes can scope a connected system's contents — "restrict this agent to one Confluence space", "let this group see only the tickets in project X". It cannot. When Agnes talks to an upstream system it does so as whatever principal the connection was configured with (a service account, an API token, a workload identity), and **that principal's permissions in the target system are the real boundary**. Agnes governs who may reach a connection; the target system governs what that connection can see.

The practical consequences:

- **Scope at the source.** If a group must not see a Confluence space or a Jira project, that restriction belongs on the service account in Confluence/Jira — typically as a second, narrower connection. Granting or withholding the Agnes-side resource is all-or-nothing over whatever the credential can reach.
- **A shared service account flattens identity.** Everyone reaching a system through one connection is the same principal upstream, which is the point (people without a seat in the upstream tool can still read through it) and also the cost: the upstream audit log records the service account, not the human. Agnes's own audit trail is where per-user attribution survives.
- **Grants are deterministic and flat.** No nesting, no inheritance, no negative grants. A user's access is the union over their groups — there is no way to express "everything in this package except one table". Split the package instead.
- **Grants are table-level.** A group either can or cannot see a whole registered table — there is no row- or column-grain grant in this model. The internal `agnes_sessions` / `agnes_telemetry` / `agnes_audit` tables additionally carry a hard-coded per-row filter, applied at query time on top of whatever the grant said (`connectors/internal/access.py`); that mechanism is specific to those tables, not a general primitive. Reaching those tables at all is an ordinary Data-Package grant — see [Internal usage tables](#internal-usage-tables-the-agnes-usage-package).

To limit what an *agent* can reach, use agent scopes (an agent's effective authority is owner grants ∩ agent scope, and additionally ∩ the caller's own grants when someone other than the owner runs it, enforced live at every brokered request) — but the same boundary applies underneath: the agent inherits whatever the connection's upstream principal can see.

### Table grants: the agent-scope ceiling

A direct `resource_grants(group, 'table', id)` row does **not** grant an
analyst visibility into that table. Ordinary analyst access goes through data
packages, plus the collection-derived and app-owned paths below
(`src/rbac.py::can_access_table` / `get_accessible_tables`).
What a direct `TABLE` grant still does is set the ceiling that **agent
scoping** (`tables_mode='selected'`, `src/agent_scope_intersection.py::
resolve_agent_authority`) narrows against —
it reads `app.auth.access._allowed_ids_for_user(owner_id, 'table')`, a raw
`resource_grants` lookup that never expands through a Data Package.

**Corrected 2026-09-02.** This section used to say a scoped agent could
reach a table ONLY via a direct `TABLE` grant, so an admin had to grant the
table "in addition to — never instead of" the package. That stopped being
true with the one-agent-model change (`docs/superpowers/plans/
2026-08-26-one-agent-model.md`), and the claim outlived it.

What is true: the data axis resolves to `raw TABLE grants ∪ tables in the
identity's data packages ∪ tables derived from the collections the identity
holds ∪ tables owned by the data apps the identity owns`
(`src/agent_scope_intersection.py::identity_ids_for_type`). The last two are
the same two extra paths `src/rbac.py::can_access_table` opens for a person
reading directly: a collection-derived table (`source_type='collection'`) for
anyone who holds its collection through a group grant or as its creator, and
an app-owned table (`source_type='data_app'`) for the app's owner only. Like
the rest of the axis they are god-mode-free: an admin identity contributes the
collections and apps it holds, never every one. The same reach measures the
agent's owner, each `granted_by` granter, a non-owner caller
(`resolve_caller_authority`) and both sides of a data-app viewer
(`src/grant_intersection.py::compute_viewer_intersection`), so no one reaches
a table through an agent or an app that they could not read directly.
A person on a stack-scoped credential (an `agnes init` token, an MCP connector,
the web chat) is held to the same god-mode-free rule for the tables on
these two paths, admins included: an admin there reads the tables derived from the
collections they created or are granted, not every collection's. The collections
and their files still follow admin god-mode on that credential.

A declared `data_package` scope row stands for its member tables, and a
declared `collection` row stands for the tables derived from it, both expanded
LIVE per request, so a package edit or a new upload reaches every agent scoped
to it without a re-save. A declared row only counts when the agent resolves it
(its granter holds it, or an admin granted it). The agent panel and the agent's chat only ever
declares packages, memory domains and collections — never bare table ids — so
an app-owned table reaches a `'selected'` agent only through a package.

Practical consequence, restated: putting a table in a Data Package the
owner holds is normally sufficient for a scoped agent to reach it. A direct
`TABLE` grant is only needed to ADD a table beyond the owner's packages —
and since analyst visibility is package-mediated too, such a grant reaches
nobody except through this one union. If nobody in the instance uses agent
scoping, a `TABLE` grant has no live effect at all.

### Internal usage tables: the `agnes-usage` package

The internal tables — `agnes_sessions` (Claude Code sessions),
`agnes_telemetry` (tool/skill invocations), `agnes_audit` (the audit trail),
and, on Postgres-backed instances, `agnes_turns` (per-assistant-turn token
usage), `agnes_extraction_runs` (per built-in extraction/crawl run) and
`agnes_facts_ingest_runs` (per fact-graph ingest batch) — are registered like
any other table and are **members of a seeded data package with the stable
slug `agnes-usage`** ("Agnes Usage"). Access works exactly like any other
table for the visibility half, and forks in two for the row half:

- **Visibility of the table** = the `agnes-usage` package is in the caller's
  stack (a `resource_grants(group, 'data_package', <agnes-usage id>)` row on
  one of their groups, `required` or subscribed). Without it the tables do
  not appear in `agnes catalog` / `/api/v2/catalog`, and `SELECT … FROM
  agnes_sessions` returns **403** on `/api/query` (and through the CLI and
  the MCP `query` tool, which proxy to it).
- **Which rows, own-rows tables** (`agnes_sessions`, `agnes_telemetry`,
  `agnes_turns`) = unchanged and independent of the grant: a non-admin sees
  only their own rows, an admin on a full-surface credential sees the
  unscoped table. There is no "grantee sees everyone" tier — granting the
  package never widens row scope. Everyone's usage lives in two separate
  tables, `agnes_sessions_everyone` and `agnes_telemetry_everyone`, which
  exist only while the `usage_visible_to_everyone` rollout switch is on:
  every signed-in person reads every session and event there except those
  of a session another person marked private, while `agnes_sessions` and
  `agnes_telemetry` keep their own-rows scope (never `agnes_turns`,
  `agnes_llm_calls`, `agnes_audit` or the issue tables); principals get 403
  on them and service accounts and system identities read only their own
  rows in them ([`feature-flags.md`](feature-flags.md)).
- **Sensitive sessions.** While the `session_sensitivity` switch is on, a rated
  session (analyst sessions and chats) is read by people other than its
  participants only under its decision: `normal` up to its checked part, by
  whoever could read it before; `restrict` and `erase` (until erased) and an
  error-marked session only by a super admin with super admin mode on, in
  full and audited; a session not rated yet by nobody else. Participants (the
  person who ran an analyst session; a chat's owner, people who joined or wrote
  in it, the owner and starter of an agent run in it and the owner of the agent
  it is held with) read it unless `owner_reads_restricted` is off and it is
  held. Under view-as these rights follow the viewing admin, never the person
  viewed. With super admin mode off nobody but the participants reads a held
  session, and nobody can change a decision, so a sensitive session never falls
  back to every admin. Other admins see the row and its label, never the
  scores. See
  [`session-analysis.md`](session-analysis.md#session-sensitivity).
- **Which rows, `agnes_audit`** = the whole table for a person on a
  full-surface credential who holds the audit log right, and their own rows
  for everyone else. With super admin mode off the right is the admin role,
  so this is the rule above. With it on, a non-admin who holds the right
  sees the whole table, and an admin without it, or one narrowed by view-as
  or a paused elevation, sees only their own rows.
- **Which rows, admin-only tables** (`agnes_extraction_runs`,
  `agnes_facts_ingest_runs`) = a DIFFERENT model, deliberately: neither
  table has a per-row owner column. A crawl run is keyed on a data-source
  connection (an admin-managed entity with no per-user access model of its
  own); a fact-ingest run is keyed on a set of collections it touched, and
  the route that creates the row (`POST /api/graph/ingest`) is itself
  admin-only. Inventing a per-user filter here would claim a scoping
  guarantee the columns cannot back up, so instead every non-admin caller
  gets an unconditional zero-row result — the query still succeeds (the
  grant makes the TABLE visible), it simply never returns a row. A
  full-surface admin needs no grant and sees every run, including the
  LLM-token-usage columns (`usage` / `llm_usage`) this table pair exists to
  make queryable — see
  [`observability.md`](observability.md#self-service-usage-data-the-agnes-usage-package).
- **Full-surface admins** (a browser session, a regular PAT,
  `agnes init --as-admin`, the short-lived token `agnes auth elevate` adds) need no grant (god-mode short-circuit), so admin
  usage dashboards are unaffected.
- **A narrowed admin credential** (`surface='stack'`: the PAT `agnes init` /
  `agnes login` mint by default, the web-chat sandbox, a Claude Desktop or
  claude.ai MCP connector) is treated like any analyst on both halves: the
  table is visible only through the `agnes-usage` package in the admin's
  stack, and the rows are filtered exactly as for a non-admin — own rows on
  the own-rows tables, zero rows on the admin-only ones — on `/api/query`
  (and the CLI and MCP `query` tool behind it), its dry run (which reports
  the same `row_scope`) and `/api/v2/sample`. This is the same rule every
  other admin bypass follows
  ([`table-access-policies.md`](table-access-policies.md#the-admin-bypass));
  to read everyone's rows, use a full-surface credential.
- **Agents** (`AgentPrincipal`) keep
  reaching the internal tables without the package — a deliberate carve-out:
  a principal has no personal stack, its authority is already owner grants ∩
  agent scope, and the row filter binds it to the rows it is entitled to
  (which, on the admin-only tables, is none — the carve-out grants table
  visibility, not a wider row scope).

The tables are server-side only: `agnes pull` never downloads them, and the
sync API refuses to sign their parquet URLs, so a package grant is a query
grant and nothing more.

**Upgrade step (breaking change).** Before this change every authenticated
user could read their own usage rows implicitly. After upgrading, an admin
must grant `agnes-usage` to the groups that should keep that access:

```bash
# the grant command takes the package id, not the slug — look it up first
agnes admin data-package list --search agnes-usage
agnes admin grant create "Everyone" data_package <pkg-id> --requirement required
```

or, in the UI, `/admin/access` → the *Agnes Usage* package → grant it to the
group (mark it **Required** to land it in stacks without a subscribe step).
Granting it to `Everyone` restores the previous behaviour exactly, since the
row filter was — and remains — the thing that kept one user out of another's
rows.

### A third layer: row and column access policies

Grants and agent scopes both answer "can this group/agent reach the table at all". A **separate, optional layer** answers a narrower question on top of that: once a group can reach a table, an admin may attach **one SQL policy** that Agnes substitutes for the table on every server-side read — filtering rows and masking columns by the caller's identity (`$user_email` / `$user_id` / `$user_groups`). It only applies to tables that never leave the server (`query_mode='remote'` or `server_only=true`, so a policy can't be routed around via `agnes pull`), and it is off by default behind the `access_policies.enabled` feature flag. Full reference — authoring, the mapping-table pattern, disclosure, and known v1 limitations: [`table-access-policies.md`](table-access-policies.md).

---

## Tables

| Table | Purpose |
|---|---|
| `user_groups` | Named groups. Two rows seeded as `is_system=TRUE`: **Admin** (god mode) and **Everyone** (auto-membership at creation for every new user; it also carries every everyone-scoped grant — see `scope` below). |
| `user_group_members` | `(user_id, group_id, source)`. `source ∈ {admin, google_sync, microsoft_sync, system_seed}` so each writer only manipulates its own rows — a sync's DELETE+INSERT never clobbers admin-added members or another provider's synced rows. `microsoft_sync` is config-gated and off by default — see [`auth-microsoft-oauth.md`](auth-microsoft-oauth.md#entra-group-sync-off-by-default). **v14**: FK constraint on `group_id` referencing `user_groups.id` (cascade delete). |
| `resource_grants` | `(group_id, resource_type, resource_id)`. The grant table the resolver hits when Admin short-circuit doesn't apply. **v14**: FK constraint on `group_id` referencing `user_groups.id` (cascade delete). **`0098`**: nullable `scope` — see below. |

### `scope` — who a grant reaches (Postgres only, `0097`)

- **NULL** — the members of `group_id`. Every grant written before `0098`.
- **`'everyone'`** — every account on the instance, including one that
  belongs to no group at all.

An everyone-scoped row keeps a `group_id` (the column is NOT NULL) pointed at
the **carrier**: the seeded `Everyone` group, resolved by
`src.grant_scopes.carrier_group_id`. The carrier is forced by the writer, not
chosen by the caller — `POST /api/admin/grants` overrides whatever `group_id`
was sent when `scope` is given. Two reasons: `UNIQUE (group_id,
resource_type, resource_id)` is what stops a resource collecting two
everyone-grants, and identifying "reaches everyone" by the carrier is the one
spelling that works on both backends.

"Give this to everyone" is **withheld** — absent from the choice, and a 422
if sent — for the four types where it is not a coherent audience
(`grant_scopes.SCOPE_WITHHELD_TYPES`): `slack_channel`, `table`,
`memory_domain`, `memory_item`. Each has its own reason; the constant
documents them.

**Postgres only**, like `resource_grants.source`. The DuckDB app-state ladder
is frozen (A3), so that backend accepts `scope=` and drops it: the row is an
ordinary grant on the carrier group, and reaching it there DOES require
membership. Reads that are ABOUT the column (`count_everyone_scoped`,
`list_everyone_scoped`) raise `RequiresPostgresBackend` → 501 rather than
answering "nobody".

So the two backends do not mean quite the same thing by "everyone", and the
gap is closed by data rather than by the column:
`src/system_plugin_reconcile.py` runs at boot on DuckDB only and is that
ladder's stand-in for `0098` — it converts the Workspace narrowing, then
makes the carrier group genuinely hold every account (in that order; the
reverse hands the narrowed group's grants to the whole instance), then turns
each `is_system` plugin into a required grant on it. After it has run,
"everyone" means every account on both backends.

What still differs: an account created on DuckDB and then removed from the
carrier group stops receiving everyone-scoped grants, where on Postgres it
would keep them. In practice no admin path can do that — `remove_member`
takes `require_source='admin'` and cannot strip the `system_seed` auto-join
(see [Group membership sources](#group-membership-sources)) — so it takes
direct SQL. It is a real difference, not a reassuring one; it is just not
one an operator can reach by accident.

`count_for_group` excludes everyone-scoped rows: the carrier holds them but
does not decide their reach.

`resource_type` is a string from the `app.resource_types.ResourceType` `StrEnum`. `resource_id` is a path string whose format is owned by the registering module — for `marketplace_plugin` it's `<marketplace_slug>/<plugin_name>`.

### Owner-writable grants (Library sharing)

Most `resource_grants` rows are admin-written (`/admin/access`), but the types
registered with the owner-sharing service (`app/services/library_sharing.py`:
collections, agents, corpus files, **data apps**) can also be granted by the
resource's *owner* through the Library's Share dialog — same rows, narrower
writer (the owner may only share what they own; admins pass for everything,
including linked data apps whose synthetic `system` owner matches no real
user).

**Agent sharing needs admin approval, on Postgres (Track C6).** A user may
build an agent freely, but sharing one is the one owner-writable grant that
isn't instant: when a NON-ADMIN actor shares an `agent` with a group it
hasn't already reached, the write lands in a `share_requests` queue instead
of `resource_grants` directly, and an admin decides via
`GET /api/admin/share-requests` + `PATCH .../{id}` (approve writes the exact
same `ensure_grant` an admin-curated `/admin/access` write would). An admin
actor and any un-share both stay instant. The queue table is Postgres-only
(A3 ratchet); on a DuckDB-backed instance the approval step is inactive and
a non-admin's agent share falls back to the pre-C6 instant grant rather than
failing — see `docs/api-reference.md` → `/api/admin/share-requests`.

### Authoring an app is its own capability, separate from reading one

`data_app` grants a view of ONE existing app. Creating an app, pushing code to
its repository and deploying it are granted by `data_app_authoring`, a
singleton capability with one resource id, `data_app_authoring`.

It is separate because the two sides are not the same risk. Opening someone's
app renders a page; authoring one ends in arbitrary code running in a
container that holds the app's own `AGNES_TOKEN`, its viewer secret and its
git credential — so the authoring right is, in practice, code execution under
the identity that app's queries run as. It used to be carried by every
authenticated account (TEAG-138 / AGN-001 in the 2026 internal penetration
test); it is now default-deny, with the `Admin` group short-circuiting as
everywhere else, and an admin grants it on `/admin/access` under Capabilities.

Six surfaces check it, all of them write paths: `POST /api/data-apps` (hosted
modes only), `POST /api/data-apps/{slug}/deploy`,
`POST /api/data-apps/{slug}/git-credential`, `POST /api/data-apps/{slug}/drafts`,
`PATCH /api/data-apps/{slug}` when it changes `data_identity` (that branch
redeploys), and `git-receive-pack` on `/data-apps.git/{slug}`
(`app/api/data_apps_git.py`). Ownership is still required on the five that name
an app — the capability is an additional condition, never a replacement for the
owner check — and it is re-read per request, so withdrawing it stops the owner's
next push rather than waiting for the 24-hour authoring credential they already
hold to expire. Reading, listing, stopping and deleting an app are not authoring
and are unchanged, and so is editing a description.

"Withdrawing it" has one move that always works and one that does not always
apply. **Removing the grant from the group** takes effect on the group's next
request, whatever the group's source. **Removing the member** only works for a
membership an admin added: `DELETE /api/admin/groups/{id}/members/{user}` passes
`require_source='admin'`, so a membership that came from Google or Entra sync
answers "No admin-managed membership for this user in this group" and stays.

That matters because removing someone from the upstream **Google or Entra** group
is not immediate either: the local membership snapshot is what gets read, and it
refreshes on sign-in or on a resync that only runs after an access check has
already MISSED — so a stale snapshot that still grants is never re-checked. For a
synced group, the move that bites now is removing the grant.

**What it does not reach: an existing `repo_mode='external'` app.** Its code
lives in a repository Agnes does not host, and the container clones the branch
HEAD each time it boots — `deploy` refuses an explicit `sha` with
`external_repo_sha_unsupported`, because there is no ref for Agnes to pin
(sha pinning is future work, noted in `app/api/data_apps.py`). Withdrawing the
capability therefore stops the owner from deploying or re-pointing the app, but
not from changing what that branch contains and having the next idle-wake pick
it up. Creating such an app needs the capability, so this reaches only apps
whose owner held it at the time; an operator who needs it to stop now should
delete the app rather than rely on the grant.

Governance note for `data_app`, decided deliberately (Devin Review on #1321):
sharing a hosted app shares its **rendered output**. The app executes under
its own service credentials regardless of who views it, so a grant — `Everyone`
included — widens who can see whatever data the app displays, independent of
the viewers' own table/package grants. This is the same publish-what-you-built
model as sharing a collection or a file (those too can embed data the grantee
could not query directly); the owner had access to the data when building the
app, and sharing is their call to publish that view. Admins retain full
oversight: every grant is visible and revocable in `/admin/access`, and grant
writes are audited like any other.

**Sharing itself has three surfaces**, all thin wrappers over the same
owner-scoped `GET/PUT /api/sharing/data_app/<slug>` (+ `GET
/api/sharing/groups`) this section describes: `agnes app share <slug>`
(CLI), MCP `data_app_share_get`/`data_app_share` (the authoring agent's path
— `agnes-data-apps-extras` SKILL.md §3b prompts the user for who should see
a just-published app rather than deciding on its own), and a Share control
on `/apps/detail/<slug>`.

**A narrower knob sits below sharing: `data_identity`.** The governance note
above is unconditional for the *default* mode — a hosted app always
publishes the owner's view of the data to whoever it's granted to. An owner
may opt an app into `data_identity: viewer` so each viewer's *own* grants
additionally bound the app's queries (evaluated as owner ∩ viewer, live, no
admin god-mode on either side) — this narrows what a grant exposes, it never
widens it, and it changes nothing about the grant mechanism itself: sharing
the app still requires the same `resource_grants(data_app, …)` row as
always. Postgres-backed instances only (A3 ratchet); see
[`docs/superpowers/specs/2026-09-09-data-app-viewer-identity-and-sharing-design.md`](superpowers/specs/2026-09-09-data-app-viewer-identity-and-sharing-design.md).

### App collaborators: who may change a hosted or linked app

Besides the owner, an app can name **collaborators**: users or groups
(`data_app_collaborators`, PG-only, set with `PUT /api/data-apps/{slug}/collaborators`,
`agnes app collaborators`, MCP `data_app_collaborator_*`). A collaborator
can open the app and do everything the owner can except delete it, which stays
owner/Admin; they can also change who it is shared with (the `data_app` grants)
and manage other collaborators. Changing the app's data identity stays
owner/Admin (403 `collaborator_cannot_change_data_identity`). Changing the data
packages an owner-identity app declares, by `PATCH` or in `agnes-config/tables.json` at deploy,
is owner/Admin too (403 `collaborator_cannot_change_data_packages`; a deploy applies its tables and reports
`data_packages_refused`); in viewer mode and on a linked app a collaborator may. One definition decides it: `can_edit_data_app` in
`app/auth/data_app_viewer.py` (owner, Admin, a direct user collaborator, or a
member of a collaborator group), used by `_require_app_editor` on every
control-plane route and by the git surface for pushes; `_require_owner_or_admin`
remains for the owner/Admin-only actions. The collaborator's own identity signs
the git credential, never the owner's. A service account is never a
collaborator, system groups (`Admin`, `Everyone`) cannot be one, and on an app
in `owner` data identity adding a collaborator needs
`confirm_owner_data_access` because their code runs with the owner's data
access (audited as `data_app.collaborator_add`). A collaborator also reads the
app's own tables, below, and, like the owner and an Admin, lists the app's
jobs, starts a run of one and reads what a run printed
(`/api/data-apps/{slug}/jobs*`, `403` for anyone the app is only shared with);
the app's own token reaches none of those routes, and a run executes with the
app's data identity (the bound service account, otherwise the owner), not with
the identity of whoever started it.

### App-owned tables: a `data_app` grant does not carry to its tables

A hosted app can declare tables and append rows to them (see
[`architecture.md`](architecture.md#hosted-data-apps) → *App-owned tables*).
Reading those tables' declarations, stats, or rows is deliberately **not**
part of the `data_app` grant above: only the app's owner, its collaborators and an Admin can
reach `GET`/`PUT`/`POST rows` on `/api/data-apps/{slug}/tables*`, so granting
someone (or `Everyone`) access to *open* an app does not also hand them every
respondent's raw submissions the way it hands them the app's rendered output.
Wider sharing goes through the ordinary table path instead: an admin adds the
table (registered `server_only`, `source_type=data_app`) to a data package
and grants that package to a group, same as any other table — a caller who
can query it that way then shows up in `get_accessible_tables` regardless of
whether they can open the app itself.

### Collection access levels: read and edit

A `resource_grants` row on a `collection` carries `access_level`: `read`
(the column default, and every grant written before migration
`0437_grants_access_level`) or `edit`. A CHECK constraint allows
`edit` on collection rows only.

| Action on a collection's files | read grant | edit grant | owner (`created_by`) | admin |
|---|---|---|---|---|
| list, show, search, preview, download, publish as an artifact, SharePoint folder reindex | yes | yes | yes | yes |
| upload, replace in place (re-upload to the same path), move out of or into, delete, re-ingest | no | yes | yes | yes |
| rename, edit the description, delete the collection, change its sharing | no | no | yes | yes |

The read gate is `require_collection_access`; the write routes
(`POST /api/collections/{id}/files`, `POST …/files/{fid}/move` for both the
source and the target, `DELETE …/files/{fid}`, `POST …/files/{fid}/reingest`)
use `require_collection_edit`, which runs the read gate first and then
`can_user_edit_collection`. A refusal is `403` with
`{"reason": "collection_edit_required", "collection_id", "hint"}`. The MCP
tools reach these routes through REST and inherit the gate.

Moving the last file out of a collection deletes the emptied collection and its
grants only when the caller may delete it (its owner or an admin) and no source
connection feeds it. For an edit grantee the empty collection stays with its
owner.

A file's derived table (`source_type='collection'`) moves with the file: it
keeps its id and is re-filed under the target collection (`bucket`), so
collection grants, purge and the owner-visibility rule follow the new
collection. Grants made on the table itself, data-package memberships and an
access policy stay with the table id; they were set on the table, not obtained
through the collection. Its parquet and `extract.duckdb` entry stay where they
were written; purge and delete find them by table id, not by the collection.

Restricted principals: an `AgentPrincipal` may edit only when the collection
is in its intersection and its owner (and its caller, when it has one) can
edit without the admin short-circuit; every other principal is read-only.

Who sets it: an admin with `POST /api/admin/grants` / `PUT
/api/admin/grants/{grant_id}` (`access_level`, also `agnes admin grant create
… --level edit`), and the owner in the Share dialog (`PUT
/api/sharing/collection/{id}` with `levels: {group_id: "read"|"edit"}`). An
everyone-scoped grant is always `read`. On the DuckDB app-state backend the
column does not exist: every grant is `read`, owners and admins keep edit, and
asking for `edit` answers the typed `501`.

A grant on an individual Document makes it discoverable in the Library and
in document search. Collection listings, folder browsing and collection Stack
membership still require access to the collection. Document-mode SharePoint
permissions and audience-class text gates also apply to search.

### Auto-share for admin uploads (opt-in)

Collections are private to their creator by default — without a grant, only
the owner (and admins on a full-surface credential, via god-mode; a
narrowed `surface='stack'` admin credential reaches collections like any
analyst, so the Library offers it no Share or Manage control and the
web-chat sandbox prompt does not name the collection) can see an upload, in every surface at
once: the Library (both `/library`'s index and each collection's own
`/library/{slug}` page — an admin-only-visible row on the index carries a
"Not shared with you" note, so an admin can tell it apart from an ordinary
grant at a glance), the chat agent's `collections_*`/`knowledge_search`
tools, and the `agnes pull` knowledge artifacts. A collection an admin
creates is private to them like anyone else's until they share it.

---

## Authorization API

```python
from app.auth.access import require_admin, require_resource_access
from app.resource_types import ResourceType

# App-level — admin actions, settings, user management.
@router.post("/admin/users")
async def create_user(user = Depends(require_admin)): ...

# Resource-level — entity-scoped reads/writes.
@router.get("/marketplace/{slug}/plugins/{name}")
async def get_plugin(
    slug: str, name: str,
    user = Depends(require_resource_access(
        ResourceType.MARKETPLACE_PLUGIN, "{slug}/{name}",
    )),
): ...
```

The `path_template` argument is a Python format string resolved against the request's `path_params` at gate time — `"{slug}/{name}"` becomes the `resource_id` for the grant lookup.

Admin short-circuits both helpers — admins never need explicit grants.

### Admin routes and feature switches

An admin route checks that the caller is an admin before it checks the
route's feature switch. A non-admin gets `403` whether the feature is on or
off, so an admin route never tells them which features are switched off; an
admin gets the feature-off answer (`404 <feature>_disabled`, or
`409 feature_disabled`). Put `Depends(require_admin)` first in the route's
`dependencies`, or serve the admin routes of a feature from an admin router
whose dependencies start with it; a router-level feature gate resolves before
anything the route declares.
`tests/test_route_auth_guard.py::test_admin_check_resolves_before_feature_gates_on_admin_routes`
fails when anything other than authentication resolves before the admin check.

### Exists but not shared: what a refused caller learns

A member who opens a table, data package, memory domain or data app that
exists but is not shared with them gets 403 `not_shared:<kind>:<id>`, and an
unknown one gets 404 (`table_not_found`, `data_package_not_found`,
`memory_domain_not_found`, `data_app_not_found`). The routes are
`GET /api/catalog/tables/{table_id}`, `GET /api/data-packages/{slug}` and
`/detail`, and the pages `/catalog/t/{id}`, `/catalog/p/{slug}`,
`/memory/d/{slug}` and `/apps/detail/{slug}`, which render the 403 as the
"Not shared with you yet" page with a request the member copies to an admin.

Telling the two apart is intended: it is what lets a member who followed a
shared link ask for access. The detail carries only the id or slug the caller
sent, never the object's name, so a guessed id confirms that the object exists
and nothing more. `GET /api/memory/domains/{slug}` (403
`access_denied:memory_domain:<slug>`), `GET /api/chat/citation` with
`kind=table` (403 naming the cited id, 200 with `status: missing` for an
unregistered one), and `GET /api/v2/schema/{table_id}` and
`GET /api/v2/sample/{table_id}` with the MCP `schema` and `describe` tools and
`agnes schema` (403 "not in your stack", 404 not found) draw the same line.

Collections do not. A collection's slug is built from its name, and a folder
is often named after a client, so confirming that a slug exists can disclose
who the organization works for. A caller who cannot open a collection gets the
same status and detail whether or not it exists: 404 on `/library/{slug}`,
its file pages, the file preview, raw and publish routes, `PATCH` and
`DELETE /api/collections/{id}` and `POST /api/stack/artefacts/{corpus_id}`,
and the `require_collection_access` 403 (whose detail echoes only the id the
caller sent) on the other entity-scoped collection routes. A caller who can
open a collection but is neither its owner nor an admin keeps `PATCH` and
`DELETE`'s 403 `collection_not_owned`. A non-admin who opens
`/admin/data-packages/{pkg_id}` gets a link to the package's catalog page only
when they can read the package.

A metric draws the same line without naming its tables:
`GET /api/metrics/{metric_id}` and `GET /api/chat/citation` with `kind=metric`
answer 403 "Metric '<id>' reads data that is not shared with you" when the
caller cannot read one of the metric's tables, and 404 (or `status: missing`)
for an unknown metric. The metric approval routes refuse anyone but the
metric's owner or an admin with 403 `approval_forbidden` first; an owner or
admin who cannot read one of the tables gets the same metric sentence. The
detail names only the metric id the caller sent, never the backing table,
which the caller did not ask about and the metric list hides from them.

`POST /api/query`, `/api/data/{table_id}/check-access`,
`/api/catalog/profile/{table_name}`, `/api/collections/{collection_id}` and the
MCP `effective_access` tool answer an object the caller may not read and a
missing one the same way.

### Content exemption: personal Memory Notes

The first content exemption from the Admin short-circuit, and a deliberate
one: an admin does **not** read a person's own Memory Notes (scope
`user:<id>`) or the notes a caller's runs wrote in an agent
(`agent:<id>/user:<caller>`). The notebook routes answer an admin exactly as
they answer any other non-owner (`404 agent_not_found` on someone's default
agent). An admin sees counts and can erase one person's personal memory
(`GET /api/admin/users/{user_id}/memory/summary`,
`DELETE /api/admin/users/{user_id}/memory`, `agnes admin user memory
summary|erase`), both audited. An admin still reads an agent's shared notes
(`agent:<id>`), which every caller of the agent receives, for governance.
Do not restore the short-circuit for these notes: the reads go through a
`MemoryReader` that admits only the owner, and the memory isolation sweep
(`tests/db_pg/test_memory_isolation_sweep_pg.py`) fails if any route or
repository read returns one to anyone else.

### Content exemption: Personal Knowledge Repositories

The second content exemption from the Admin short-circuit. A person's
Personal Knowledge Repository (the git copy of their Scout vault Agnes hosts
for them, `/knowledge-repository.git`, `/api/me/knowledge-repository`) is read
only by its owner. Every route resolves the caller's own repository from the
caller's own identity, and none names a user, so another person, an admin or a
paused admin reaches only their own repository, never someone else's; an admin
under view-as, an agent token, a chat-sandbox or connector token and a service
account get `404`. There is no `ResourceType` for it, so there
is nothing to grant and nothing for god-mode to match. An admin sees counts
and sizes (`GET /api/admin/knowledge-repositories`, `agnes admin
knowledge-repo list`) and can erase one person's repository without reading it
(`DELETE /api/admin/users/{user_id}/knowledge-repository`, `agnes admin user
knowledge-repo erase`), both audited, and neither returns a path. Do not add an
admin read: repository data is read through a `RepositoryReader`
(`src/knowledge_repository/reader.py`) that has an owner reader and a
counts-only reader and no admin reader, and the isolation sweep
(`tests/db_pg/test_knowledge_repository_isolation_pg.py`) fails if any route
returns repository content to anyone but its owner.

The search index of a repository (`knowledge_repository_files`, `_chunks`,
`_links`) is read through the same reader: by the owner on their own
credential, or inside a chat session through `RepositoryReader.private_session`,
which exists only after the session has been claimed private to the owner
(`docs/source-permissions.md` → *Personal Knowledge Repository reads*). A
session on someone else's agent, a shared conversation, a channel,
and an agent-to-agent origin are refused `403 session_not_private`; an admin,
a paused admin and view-as reach only their own repository or `404`
(`tests/db_pg/test_knowledge_repository_index_pg.py`). Admin transcript routes
withhold the messages of a session that read a repository.

The Repository Writer Lease (`/api/me/knowledge-repository/lease`) follows the
same rule: only the owner takes, renews, releases or force-releases it, through
the owner reader. There is no admin route to it, so an admin can neither free
nor take a person's lease; their own calls reach only their own repository.

### Contributed channels and Collaborative Sessions: who runs the channel's agent

In a contributed channel (`context_mode: contributed`, which every
Collaborative Session is; switch `channel_shared_context`), any current member
may make the channel's agent answer, without a grant of their own on that
agent. This was ruled on 31 Oct 2026 and differs from a team channel, where a
member without access to the agent gets `403 mention_requires_agent_access`.
It does not widen anyone's access:

- **The agent's own authority is never used.** In such a channel the agent's
  reach is replaced by what the members contribute (`contributed_reach` in
  `src/chat_channels/contributions.py`). It sees none of the agent's or its
  owner's data, only the items members brought.
- **The agent's owner must opt in.** The owner must have allowed the agent in
  channels (`allow_in_channels`). Promotion never turns that on for them.
- **Each contribution runs as its contributor, checked at every use.** A lent
  harness offers only the read-only tools, tables, collections and Store
  skills its lender picked, and each use is decided against the lender's guard
  rails. It never carries the lender's memory notes, standing instructions or
  Personal Knowledge Repository, and no channel accepts a memory note captured
  from a repository.
- **Member sessions are private.** A Collaborative Session's member session is
  read only by its member (`404 thread_not_found` for anyone else).

### Admin elevation consent gate

The short-circuit is subject to a per-browser consent gate
(`app/auth/elevation.py`): an admin can **pause** their own elevation via
`POST /api/me/elevation` (UI on `/profile`), and while paused the
short-circuit is skipped — `can_access` falls through to the explicit
group-grant path and `require_admin` refuses with the distinct detail
`admin_elevation_paused`. State rides the `agnes_elevation` cookie, read
into a request contextvar by middleware; the cookie can only ever
*reduce* privilege (enforcement remains the server-side Admin-membership
check), so this is a guard against accidental god-mode use plus an audit
hook (`admin_elevation_paused`/`admin_elevation_resumed` audit actions),
not a containment boundary — a paused admin can re-elevate at will.

Scope, precisely: the gate sits in `can_access`, `require_admin` and
`app/auth/elevation.py::admin_reach`, the one admin decision every read
path asks instead of `is_user_admin`: Admin membership (so a read-only
view-as and the closed admin gate narrow it), the credential surface when
the path passes the user dict (a `surface='stack'` PAT never has admin
reach there; `get_accessible_ids`, the plugin leg and decision rights pass
the user id and consult membership alone, as before) and the pause. Memory delivery
(`src/corporate_memory/delivery.py::audience_for`), `StackResolver.stack`
and the memory overview ask it as is, so a paused admin receives, browses
and counts only their groups' memory domains, as since #4720. So do the table access policy bypass (`src/access_policy.py::is_admin_bypass`,
`app/auth/access.py::is_unrestricted_admin` and `app/api/query.py`'s
`_caller_is_unrestricted_admin`), the SharePoint document read scope, table
visibility (`src/rbac.py::can_access_table`, `get_accessible_tables`, which
then returns the stack-resolved list instead of the admin sentinel, and
`get_accessible_ids`), the marketplace plugins knowledge search searches,
decision rights (`src/company_decisions/rights.py::user_holds_rights`) and
the owner-or-admin checks on collections all ask it, so a paused admin is
filtered by every [table access policy](table-access-policies.md#the-admin-bypass) like
an analyst, the same way a `surface='stack'` PAT already is, sees only the
tables, plugins and collections their groups reach, reads the usage tables
and hidden data packages only as their groups allow, and
`GET /api/me/effective-access` shows them that stack-resolved, filtered
view. `tests/test_admin_elevation.py`
ratchets the direct `is_user_admin` and `is_admin_bypass` calls under
`app/` and `src/` to the modules that hold them today (`require_admin`,
curation, the pause toggle, admin pages and actions), so a new read path
has to ask `admin_reach`. Outside the gate on purpose: `require_admin`
routes and curation refuse a paused admin as before, and the toggle itself
(`POST /api/me/elevation`) asks raw membership so a paused admin can always
resume; the admin-only policy preview endpoints stay unfiltered; WebSocket
routes are unaffected, because the stamping middleware is
`@app.middleware("http")` and never runs for a `ws` scope, so those
connections read the contextvar default (elevated). Each case fails toward
the historical behavior and none can grant a non-admin anything.

Agents ask it too, with the caller's id. `_load_agent`
(`app/api/agents_admin.py`), which every `/api/v1/agents/{agent_id}` route
passes through, the agent panel, the usage and runs fallback
(`require_agent_usage_principal`) and the voice and instruction settings all
decide with `admin_reach`, so a paused admin reaches another person's agent
only as far as it is shared with them, gets `404 agent_not_found` otherwise
like anyone else, and cannot manage a system-owned profile. Run cancel asks
it too: a paused admin stops a run they started or a run of their own agent,
and gets `404 run_not_found` for any other. The card's `management` block reads `AuthContext.admin_elevated`, so
it never offers what the route refuses. A `surface='stack'` credential keeps
the agent metadata it had.

Artifacts follow the same rule. On a `surface='stack'` credential an admin has
no Admin level on an artifact (`app/artifacts/access.py::admin_sees_every_artifact`,
which `effective_level`, the list and the facets all ask): they reach what they
own, what is shared with them or their groups, and what is open to everyone. Someone
else's private artifact answers `404` on the API, the CLI and every MCP tool, and
`view=instance` answers `403 admin_required`. The same credential cannot share
that artifact, answer its access requests, list everyone's watches on it, or
change its reach. A chat about an artifact is refused at the door by the same
test even from a browser session (`sandbox_read_level`), because the chat's agent
reads under the sandbox's stack credential and could not open it. `require_admin`
routes stay available to a stack credential as everywhere else: this keeps agents
and tools from reaching private content on an admin's behalf, it does not contain
the admin. A browser session, a regular PAT and `agnes init --as-admin` keep the
Admin level.

The admin access-management lists narrow the same way, in collection mode and
in SharePoint document mode alike. On a `surface='stack'` credential
`GET /api/admin/access/resources/{resource_type}/search` (the grant picker) and
the `collection` and `corpus_file` blocks of `GET /api/admin/access-overview`
list only the collections and files the credential reaches;
`GET /api/graph/corrections` and `GET /api/graph/ingest-runs` withhold
subjects and run details from collections it cannot read, and
`PUT /api/graph/corrections/{subject_kind}/{subject_id}` answers
`404 subject_not_found` for such a subject;
`GET /api/admin/sharepoint/connections/{connection_id}/facts-graph-counts`
answers `graph_counts_kind: "unavailable"`; and
`GET /api/v1/agents/{agent_id}/reach` and `GET /api/v1/agents/{agent_id}/panel`
name only the agent's items the credential reaches and count the rest. A
narrowed admin's lists are therefore partial: the grants themselves
(`grants` in the overview, `GET /api/admin/grants`) stay listed, and the grant
write routes are unchanged, but an item it cannot reach does not appear in the
picker, and `GET /api/admin/users/{user_id}/effective-access` and the
overview's `grant_names` show such an item by its id instead of its name.
In collection mode `GET /api/me/effective-access` still names a file shared
with the caller on its own, outside any collection they can open. Complete grant management needs
a full-surface credential: a browser session (the `/admin/access` page), a
regular PAT or `agnes init --as-admin`. A full-surface admin whose collection
reach is narrowed anyway (a paused admin, or an admin who is not a super admin while super-admin mode is on) gets
the same partial lists.

Sharing someone else's item follows too (`app/api/sharing.py::_admin_shares_for_others`,
every shareable type): on a stack credential an admin shares only what they own,
or what no person owns and the credential can read through that type's own read
check, such as a linked data app. A stack credential never shares what it cannot
read, so sharing cannot become a way to read. Owners keep sharing their own items
from any credential.

Writing access with admin authority is for a person. A chat or agent sandbox token
and an MCP connector token (`scope=chat` or `mcp-oauth`) get `403
sandbox_credential_not_allowed` on the routes that write a grant or a group
membership, delete a group, change super admins, decide a share request or
transfer ownership (`refuse_agent_surface_credential`). A stack PAT keeps them
for `agnes admin grant` and `agnes admin group`. The three ownership-transfer MCP
tools therefore work only over a person's own token, not from a chat agent or a
connector. The other `require_admin` routes are not covered by this refusal.

The same refusal covers one route that is not admin-gated:
`POST /api/data-apps/{slug}/git-credential`, when the token belongs to an admin
who does not own the app, even if that admin is also a collaborator. The
credential it issues carries the app owner's identity for 24 hours, so an agent
token must not obtain it. `POST /api/data-apps/{slug}/drafts` still creates the
draft on such a token but returns a URL with no credential. The app's owner and a
collaborator who is not an admin keep both routes on their own connector and sandbox
tokens, and a browser session and a stack PAT are unchanged.

The pause belongs to the admin who set it. `can_access` is also asked about
OTHER users (an admin page checks another user), so the request also carries
whose pause it is — a paused admin's own checks fall through to their grants
while a question about a colleague is answered from the colleague's own
permissions.

The instance default is `access.admin_default_elevation: "elevated"`
(historical behavior); set `"paused"` for consent-first deployments.
The default applies to **browser sessions only**: Bearer-authenticated
requests (CLI, PATs, service tokens) carrying no elevation cookie always
run elevated — automation has no cookie jar to re-elevate with, so a
paused default must not 403 every `agnes admin …` call (an explicit
`paused` cookie is still honored even alongside a Bearer header).
Non-HTTP contexts (scheduler internals, background jobs) likewise run
elevated via the contextvar default. Each god-mode grant of a
resource the admin holds no explicit grant for emits a deduplicated
`god_mode_bypass` log line — the observability data for deciding where
explicit grants should replace god-mode reliance.

### Admin rights in a chat

A chat sandbox's own credential (the replay identity the broker mints for the
`agnes` CLI, and the token the `agnes-foundation` tools call the API with)
carries the `admin_gate_closed` claim for a person's solo chat, so the chat
acts without that person's admin rights: `require_admin` refuses it and the
Admin god-mode on grants does not apply (ADR
[0012](adr/0012-native-sandbox-foundation-mcp.md)). The one existing opening
is a read-only admin route the broker replays under `chat_broker_admin_reads`.
Co-sessions (participant intersection), agent sessions (`AgentPrincipal`) and
channel threads never carry an admin identity at all.

The person's admin status is reported separately from the chat's: `GET
/api/me` (`whoami`) and `server_info` carry `person_is_admin` beside
`is_admin`, and a refusal of a chat credential whose person is an admin says
the chat acts without their admin rights (`require_admin`, and
`access_denied_detail` for a grant check such as Build apps) instead of "not
enabled for your account".

With `chat_broker_admin_reads` on,
`app.auth.admin_gate.chat_admin_reads_open` lifts the closure for one request
when all hold: the method is GET or HEAD; the token is a plain identity token
(`typ` `session`, `scope=chat`) carrying the claim and a `chat_session_id`; and
that session is the person's own single-person web chat (surface `web`, not a
co-session, no channel thread, not delegated, not an action-mode or workflow
step, its user is the token's subject) and its agent has admin tools on for
that person (`src/agent_admin_tools.py`): an agent the person owns that is not
narrowed (every mode `all`), with **Admin tools** turned on in its agent panel
(`PUT /api/me/preferences/admin-tools/agents/{agent_id}`, stored per person and
agent in `user_agent_admin_tools`). A person's default agent starts with them
on, every other agent with them off, and a session with no agent follows the
default agent; a narrowed agent or someone else's agent never has them. The
same predicate decides admin writes and the broker's replay of read-only admin
routes for the sandbox CLI, so the switch takes effect on the next request; the
conversation's tool list and the agent's instructions follow on the next
message (the Copilot session's context fingerprint carries the effective state,
and a turn note tells the agent: on, read only, off on this instance, off, or
not available for this agent). The outside-content observer keeps classifying a
conversation's tool results while admin tools are off, so turning them back on
does not skip content it read in the meantime. `AdminGateClosedMiddleware` and the token resolver ask
this one function, so the CLI's replays and the tools' calls agree, and the
`agnes-foundation` listing shows the admin tools marked read-only. The data
surface stays `stack`. Each tool call writes `mcp.tool_call` with
`params.chat_session_id`; a brokered CLI read writes its rows with
`client_kind` `broker` and `params.broker_session_id`.

Any other method keeps the closure unless admin changes from a chat are
available. The runner's approval card inside the sandbox is not a
server-side guarantee, because a process the agent starts can reach the broker
without it. So a write is decided on the server, as described next (ADR
[0019](adr/0019-chat-admin-delegation.md)).

#### Categories and defaults

When admin changes from a chat are available (they need
`chat_broker_admin_reads` on and are unavailable while
`data_apps.allow_same_origin` is on), every admin write from an eligible chat
falls into one category. Each category has a policy read live from
`chat_admin_policy.<category>` in `instance.yaml` (one switch each,
`chat_admin_policy_<category>`, see [`feature-flags.md`](feature-flags.md)):
`allow` runs it at once, `ask` holds it for the person, `deny` refuses it. The
classification is the exact route table in `src/chat_admin_categories.py`
(`ROUTE_CATEGORIES`), with `POST /api/jobs` classified by the job kind, so a
new admin route fails `tests/test_chat_admin_categories.py` until it has a
category.

| Category | Default | Covers |
|---|---|---|
| `data_apps` | allow | create, change, deploy, restart and configure data apps, including creating one when Build apps comes only from the Admin role |
| `tables` | allow | register, edit and sync tables and their metadata |
| `jobs_routine` | allow | job kinds that only add or refresh |
| `knowledge` | allow | corporate memory items, reviews, triage |
| `semantic` | allow | semantic sources, links, metrics, certified queries |
| `other_peoples_content` | ask | admin authority over other people's content (a setting only; no route maps here yet) |
| `ownership_transfers` | ask | moving an agent, artifact or data app to another person |
| `authority_graph` | ask | grants, group membership, Admin designation, data packages |
| `accounts` | ask | people, service accounts, token revocation |
| `secrets_and_sign_in` | ask | vault, connection and source secrets, sign-in configuration |
| `instance_config` | ask | server configuration and switches |
| `audit_trail` | ask | audit retention and export settings |
| `deletes_and_purges` | ask | deletes, purges, garbage collection, and a job enqueue whose payload asks for a reset (`brain-pages-sync` with `reset: true`, the same check the job runs) |
| `other_admin` | ask | every other admin write, including running and deploying scripts |

#### The fixed core

No policy opens these; the middleware answers 403 with "This cannot be done
from a chat. Make the change yourself in the web app." A category set to
`deny` answers "Your administrator does not let a chat make `<category>`
changes. Make the change yourself in the web app."

1. Break-glass super-admin authority: routes behind `require_transcript_access`
   or `require_audit_log_access`, and `require_super_admin` routes while
   super-admin mode is on (read live, so the answer follows the mode).
2. Durable credentials: routes behind `require_session_token`, plus
   `reset-password`, `set-password` and an invite through `POST /api/users`.
3. Person-only actions: routes behind `require_human_credential` or
   `require_own_person_credential`, or that call `_refuse_sandbox(` or
   `person_agent_credential(` inline, which includes this feature's own
   decision and clearing routes.
4. Routes behind `require_admin_all_surface`, which answer 403 on a chat's
   `stack` surface anyway.
5. No self-escalation: a write to `chat_admin_policy`, `chat_admin_trust`,
   `features.approval_levels`, `chat.broker_admin_reads`,
   `data_apps.allow_same_origin` or `auth.allowed_domain` through
   `POST /api/admin/server-config` or `POST /api/admin/configure`. A patch
   that touches one of them is refused whole.

#### Evaluation

Deny, then ask, then allow; the most restrictive answer wins. A change is
`ask` even when its category is `allow` while any of these holds:

- the conversation is tainted (below);
- the request uses an outside value (below);
- it widens the calling chat's own reach: a grant to a group the person is in,
  adding the person to a group, an ownership transfer naming the person, any
  `authority_graph` route without a specific rule, or a write to an MCP source
  listed in `trusted_connectors`;
- the body cannot be parsed, or one of the checks fails (it fails to `ask`).

Eligibility is the person's own single-person web chat (the same session
admin reads accept), a live session, an admin person, a Postgres
backend and a vault key; anything else gets today's refusal and no record.

#### Trusted sources, taint and the value check

All of this runs only while `chat_admin_trust.enabled` (Instance settings →
Chat → **Check content from untrusted sources**, switch
`chat_admin_outside_content`) is on. It is off by default: then nothing is
classified or recorded, no banner shows, and the category policy, the
own-reach floor and the other `ask` reasons alone decide.

Everything the model reads is classified where it passes the broker's model
leg (`app/chat/outside_observer.py`, `app/chat/outside_content.py`). Trusted:
Agnes's own data and tools, the person's own messages and uploads, connectors
in `chat_admin_trust.trusted_connectors`, mail whose senders are all in
`chat_admin_trust.trusted_email_domains` (default: the sign-in domains) from a
connector in `mail_connectors`, and web pages and repositories under
`chat_admin_trust.trusted_web_prefixes`. Everything else is untrusted,
including a tool nobody classified. Reading untrusted content taints the
conversation for the rest of it, and every `allow` becomes `ask`. Only the
person can lift that, with **I have checked the content** (`POST
/api/chat/sessions/{id}/outside-content/clear`, browser-only); clearing the
chat's context also clears it.

The value check (`app/chat/outside_values.py`) records, per conversation, the
emails, hosts, identifiers and UUIDs that first appeared in untrusted results,
as 8-byte truncated SHA-256 hashes of the first 256 KiB, at most 20,000 per
conversation (reaching the cap fails closed). A request that carries one of
them in a path, query or non-free-text body field goes to the card, unless the
person typed it. Clearing the taint does not clear the values. It does not stop
a paraphrased or re-encoded value, or a value the model assembled; see the ADR
for the residual risks.

#### The card, the trace and the routes

An `ask` answers the chat `202` with `X-Agnes-Admin-Change: <id>` and holds the
exact request, encrypted. In a web conversation on the Copilot engine
(`parks_on_card` in `app/chat/admin_changes.py`) the hold has no expiry and the
turn parks the way a parked tool approval does: the manager sends
`admin_change_park` to the runner, which stops the turn (`local_cause`
`awaiting_approval`), and once the change is decided and has run, the manager
starts a resume turn whose message carries the outcome note. Its Inbox item
(`admin_change_request`) shows after the same grace as a tool approval's
(`card_inbox.GRACE_S`) and is resolved when the change is run, declined, fails
or expires. Everywhere else the hold lasts `chat.approval_timeout_seconds`
(default 300). The
card is rendered on the server and decided only by the person's browser session
(`POST /api/chat/admin-changes/{id}/decision` with the shown digest: **Run it**
or **Don't run**). A decision on a stale digest is 409, a second **Run it** is
409 and nothing runs twice. Limits: three pending per conversation, ten per
person, 20 holds per conversation per hour, a declined digest refused for ten
minutes, three declines pause `ask` in that conversation for 30 minutes, bodies
up to 64 KiB of JSON or empty.

The chat's clients answer the agent at once and do not hold the call while the
card waits, so no engine's per-call limit (`chat.per_tool_call_seconds`, which
the Copilot engine applies to every MCP call and the sandbox applies to every
command) can cut a change the person has not decided yet. A foundation tool
answers `409 admin_change_waiting_on_card` with the request id. For a parked
hold (`parks: true` in the pending body) it tells the agent to end its turn;
otherwise it tells the agent to follow it with `admin_change_wait` (one wait of
up to 25 seconds per call). The `agnes` CLI exits `2` with the same id and the
same advice, and `agnes chat admin-change wait <id>` waits up to 50 seconds. When the person decides after the agent
stopped checking, its next message starts with what happened to each card it
was waiting on (`app/chat/admin_change_outcomes.py`: ran, declined, expired or
did not complete, the last five in 48 hours).

Every `allow` writes an admin change record, `chat.admin_change.run` with
`policy=allow` and the category, a row in the conversation, one notification
per turn, and an entry in `GET /api/me/admin-changes`. The six routes are in
`app/api/chat_admin_changes.py`: the decision, `GET /api/chat/admin-changes/{id}`
(the chat's long poll for the result), the per-conversation and per-person
lists, and the outside-content state and clear routes. While admin changes from a chat
are unavailable, every one of them answers `404 chat_admin_writes_disabled`,
and so do `agnes chat admin-change wait` and the `admin_change_wait` tool that
read through them.

---

## Super admin mode

Opt-in split of the `Admin` role. Off by default and behind one rollout switch
(`super_admin`, [`feature-flags.md`](feature-flags.md)); with it off every check
below collapses to today's `require_admin` and nothing in this section applies.
With it on, the people who run the instance (**Content admin**) are no longer
the people who decide who runs it, and they no longer read what colleagues
typed into it. Two things change, and nothing more:

1. Only a **super admin** decides who is a content admin or a super admin.
2. **Transcript access** (other people's conversations and what is derived
   from them) and **Audit log access** (the audit trail of everyone) are
   rights that only a super admin hands out. A content admin keeps seeing
   Agnes usage: sessions, turns, tokens, cost, tools, adoption, the
   leaderboard and issue reports.
3. **Full data access** (reading past a table's row policy and a document's
   SharePoint permission) is a third right a super admin hands out, and
   nobody holds it without a grant. See [Full data access](#full-data-access).

**Naming.** The stored group is still `Admin` (`SYSTEM_ADMIN_GROUP`), so
existing grants, `is_user_admin`, token scopes and directory mappings
(`AGNES_GROUP_ADMIN_EMAIL` or the managed Google source's `admin_group`, Okta and Entra `admin_group`) keep working. With
the mode on, the UI, user docs and error messages call it **Content admin**;
group payloads keep `name: "Admin"` and add `display_name`, the label to show
("Content admin" and "Super admin" with the mode on, the stored name
otherwise). With the mode off the role is still shown as "Admin", because it
still holds everything. URLs `/admin/*`, `agnes admin …` and
`agnes init --as-admin` do not change.

### Turning it on (operator)

Both keys live in `instance.yaml`, are read on every call (no restart) and are
operator-owned: no API writes the `access` section. `POST /api/admin/server-config`
and `agnes admin config apply` refuse it (`422 switch_locked`), so an admin can
neither prepare the role in advance nor switch the mode off. On a fleet VM edit
`/data/state/instance.yaml`, the file on the data disk that a VM replacement
keeps. See [`CONFIGURATION.md`](CONFIGURATION.md#super-admin-mode-accesssuper_admins-and-accesssuper_admin_enabled).

```yaml
access:
  super_admins:
    - root@example.com
  super_admin_enabled: true
```

The mode is **on** only when the switch is on, at least one email is listed and
the instance runs on the Postgres backend. Otherwise the app logs an error,
behaves exactly as off, and `GET /api/health` says why in `super_admin`: `off`,
`on`, `misconfigured` (switch on, nobody listed) or `unsupported_backend`
(DuckDB app-state). Nobody can be locked out by turning the switch on without a
super admin.

Checklist before turning it on:

- Review the sign-in configuration (SSO tenant, allowed email domains, Okta and
  Entra `admin_group`, the Google admin mapping). An admin could have changed
  it while the mode was off; from then on only a super admin can.
- Review `GET /api/scripts` and the stdio MCP sources. Scripts and stdio
  sources registered before the mode turned on keep running; from then on only
  a super admin registers or changes them.
- If the mode was on before, was switched off and is being switched on again,
  review the members of every group that holds a right. While the mode is off
  nobody can grant or revoke the two rights, but an admin can still edit the
  members of a group that holds one, and its grant takes effect again when the
  mode does.

### Who is a super admin

- **Listed**: an email in `access.super_admins` (compared lowercased). Removing
  it revokes at once; the UI cannot remove a listed person. A listed email
  confers nothing until the person signs in as themselves: only a super admin
  (or, with the mode off, a listed person) may create an account for a listed
  email, and an admin never invites, resets or sets the password of one
  (`guard_listed_email`, which applies whether the switch is on or off).
- **Added**: a member of the system group `Super Admin` whose membership source
  is `super_admin` (written by `POST /api/admin/super-admins`,
  `agnes admin super-admin add` and `/admin/access`), `system_seed`
  (`/auth/bootstrap` on a fresh instance makes the first user both an admin and
  a super admin) or `cli_break_glass` (`agnes admin break-glass
  grant-super-admin`; shell on the server is the operator, the same trust as
  editing `instance.yaml`). Memberships with source `admin` or any
  directory-sync source never confer the role, so a directory group named
  `Super Admin` cannot.
- **The scheduler principal** (`scheduler@system.local`, authenticated by the
  operator-held `SCHEDULER_API_TOKEN`) counts as a super admin.

The `Super Admin` group is seeded at every boot, in both modes, and is protected
like `Admin` and `Everyone` (no rename, no delete). Its name is reserved in both
modes: creating or renaming a group to "Super Admin", in any letter case,
answers 409, so nobody can claim it before the switch flips. With the mode off
the group lists, the grant picker, the CLI and MCP leave the group out.

A super admin is an admin for every existing check: `is_user_admin`, the
`can_access` Admin pass-through, artifact audiences and approved live-data
authors all admit one without membership in `Admin`. A super admin can remove
any non-listed super admin, whatever the membership source; only listed
addresses are the operator's lock.

Anyone may find out who the super admins are, so a person refused with
`super_admin_required` knows whom to ask: `GET /api/me/super-admins` and
`agnes super-admins` return each super admin's name and email and nothing else
(no membership source), and say `mode: off` while the mode is off. They are
open to every signed-in person with their own session or personal access
token; an agent, a service account or a chat or MCP credential is refused. The
`super_admin_required` refusals on the artifact routes carry a `hint` that
points there.

### Full data access

`full_data_access` is a third `ResourceType` of the same kind as the two rights
below (family *capability*, `offered_on_access=False`, a singleton), granted
only by a super admin through `guard_right_grant`, and it makes its holders
protected accounts like the other two. It differs in one way: **a super admin
does not hold it implicitly**. A super admin can grant it, also to themselves;
the grant row is the record, and granting is audited like the other rights.

With super admin mode on, the row-policy and document bypass holds only for a
person with the right (`app/auth/super_admin.py::holds_full_data_access`, read
by `src/access_policy.py::is_admin_bypass`, which also decides the SharePoint
document read scope). Every other admin is filtered by [table access
policies](table-access-policies.md#the-admin-bypass) and by their own
SharePoint permissions, like any user. The grant bypass is a separate decision
and stays: through `admin_reach`, an admin still sees and manages every table
and collection without a package grant, and still edits a policy. The paths
that read rows past a policy need the right too: the five policy preview
routes (`app/api/admin.py`), `POST /api/query/hybrid`, and the direct `bq.`,
`sf.`, `kbc.` and `dbx.` paths of `/api/query`, where an admin without the
right is refused a policied target with the `*_path_policied` reason, exactly
like an analyst. The routes refuse with `403 full_data_access_required`
(`app/auth/access.py::require_full_data_access`). With super admin mode off
nothing changes: `Admin` keeps the bypass. Every audit row written while a
request reads past a policy or a document permission carries
`params.admin_bypass` naming the tables or collections
(`src/audit_context.py::note_admin_bypass`), in either mode: the policied
tables of a query, a direct `bq.`, `sf.`, `kbc.` or `dbx.` path, `POST
/api/query/hybrid` and the five preview routes, and the collections a
SharePoint document read, a tiered collection's audience classes or a file
preview passed. A read with no request has no audit row to carry the mark: a
workflow run owned by an admin reads past a policy unmarked, because
`src/workflows/data_sources.py` runs the query outside a request. The catalog
profile route (`GET /api/catalog/profile/{table}`) does not use the bypass: it
withholds the statistics of a policied table from an admin as from anyone. The
hard boundary needs super admin mode.

`full_data_access` is held only through a group whose members an admin chose.
`holds_full_data_access` counts a membership only when its `source` is `admin`,
`super_admin` or `cli_break_glass`; a member a directory sync, a Keboola or
Okta sync, an owned group's owner or provisioning wrote does not hold it, and a
grant to a group that has an owner or such a member is refused with `409
unit_group_protected_right` (`refuse_full_data_access_on_unchosen_group`). An
everyone-scoped grant does not count. The two older rights are unchanged. A
holder who is not an admin gets nothing from the right: the bypass needs
`admin_reach` as well.

An admin writes row policies, so an admin can widen their own slice; that is an
explicit change with a revision and an audit row. For SharePoint in document
mode the boundary is hard, since Agnes cannot change SharePoint permissions.

### The two rights

`transcript_access` and `audit_log_access` are `ResourceType` values (family
*capability*, `offered_on_access=False`, a singleton resource whose id equals
the type). They are granted to a group with an ordinary grant, by a super admin
only (`guard_right_grant`: refused for everyone while the mode is off, refused
for an admin with it on), and they appear on `/admin/access` only to super
admins. A synced group may hold one (a compliance group from the directory is
the expected case), because the right lives on the grant, which only a super
admin writes. For a single person, make a group of one. Super admins hold both
rights without a grant.

They are checked **without the Admin pass-through**: `holds_right(user_id,
right)`, `can_read_transcripts` and `can_read_audit_log`, and the dependencies
`require_transcript_access` and `require_audit_log_access` in
`app/auth/super_admin.py`. Never gate on them with `require_resource_access` or
`can_access`: the pass-through would let every admin in. With the mode off each
dependency is `require_admin`. Agent and service-account principals
never pass, and view-as narrows the subject to the person being viewed.

A holder who is not an admin gets **read-only** access to exactly the surfaces
of that right and nothing else of the admin shell: one navigation row per right.
Actions on those surfaces (annotations, saved views, session-analysis runs,
reextract, refit, taxonomy edits, download-all) need `require_admin` as well as
the right. `require_super_admin` honours the elevation pause
(`admin_elevation_paused`); the two rights gates do not, so pausing admin mode
does not close them for a super admin's implicit right.

| Right | Opens |
|---|---|
| Transcript access | `/admin/sessions` (list, kpis, facets, search, transcript, download), per-user session lists and downloads, the conversation corpus export, every session-analysis route and page except `/audit`, the `/admin/chat` tail and debug routes, agent run transcripts, `GET /api/memory/signals`, Open Knowledge Questions (`/api/memory/open-questions*`), the transcript links in memory review, issues that session analysis files and reports filed from a transcript or audit log page, the prompt, input, result and metadata of job payloads (`/api/jobs`), the text of accepted suggested actions, `cwd` and `friction_tags` of other people's `agnes_telemetry` rows (query, sample, export, `agnes admin ask`), Conversation Topic, Category and Theme names in `/api/memory/impact`, the searched, cited and candidate-miss counts in `/api/memory/use-report`, reassigning unassigned telemetry sessions, view-as, and the CLI commands `agnes admin sessions` and `agnes admin memory signals` |
| Audit log access | `/admin/activity` and `/api/admin/activity*`, `/api/admin/observability/*`, `GET /api/admin/users/{id}/activity`, `/api/admin/session-analysis/audit`, `agnes admin activity`, the MCP `activity` tool, and other people's rows of the internal table `agnes_audit` |

### What a content admin keeps and loses

| Area | Content admin without the rights | Needs |
|---|---|---|
| Agnes usage: `/admin/telemetry`, adoption, costs, leaderboard, `agnes admin telemetry …`, `agnes admin ask` (`usage_*` tables only), internal tables other than `agnes_audit` | unchanged | none |
| Issue reports and user feedback comments | unchanged, except reports filed from a transcript or audit log page (`/admin/sessions`, `/admin/session-analysis`, `/admin/chat/…`, `/admin/improvement/questions`, `/admin/activity`): hidden in the queue, in `agnes_issues` and `agnes_issue_comments`; the operator webhook gets a neutral "restricted report" line without title, text, page or screenshot, the public screenshot link answers 404, the support tracker gets nothing; and the dialog offers no screenshot on those pages | Transcript access (Audit log access for audit pages) |
| Job payloads (`GET /api/jobs`, `admin_jobs_list`, `agnes admin jobs`) | listed; `prompt`, `effective_input`, `input`, `result` and `metadata` read `withheld` | Transcript access |
| Starting or following an `agent_response` job (`POST /api/jobs`) for another person or another person's chat | refused | Super admin |
| Suggested-action texts (`/api/admin/telemetry/next-actions`), `cwd` and `friction_tags` of other people's telemetry rows | withheld (`null`); `agnes admin ask` refuses SQL that reads them | Transcript access |
| Open Knowledge Questions; Conversation Topic names in `/api/memory/impact` | refused; topic names read `null` | Transcript access |
| Searched, cited and candidate-miss counts in `/api/memory/use-report` | withheld (`null`, `transcript_derived: false`) | Transcript access |
| The transcript surfaces in the table above | refused (`403 transcript_access_required`) and hidden in navigation | Transcript access |
| View-as: entering it at all, and never into a protected account | refused | Transcript access, and an admin; a super admin may view a protected account |
| Reassigning unassigned telemetry sessions (`PUT /api/admin/telemetry/identities/{id}`) | refused | Transcript access |
| Issues that session analysis files automatically | hidden, in the issue queue and in `agnes_issues` and `agnes_issue_comments`, and never mirrored to the operator webhook or the support tracker (a queued one is taken out of the queue with the reason recorded) | Transcript access |
| The audit surfaces in the table above | refused (`403 audit_log_access_required`) and hidden; their own audit rows stay readable | Audit log access |
| History built from audit rows for one object (agent share and approval history, marketplace history, store submission audit) and usage aggregates computed from `audit_log` | unchanged: they describe one object or an aggregate, not everyone's trail | none |
| Members of `Admin` and of the super admin set; grants of the two rights; groups that carry them, including their rename and delete | refused (`403 super_admin_required`); other groups unchanged | Super admin |
| Server configuration: `POST /api/admin/server-config`, `POST /api/admin/configure`, every overlay writer, `agnes admin config apply`, feature switches | refused; reading stays allowed with secrets masked | Super admin |
| Sign-in: SSO configuration, `auth.*`, Okta, Entra and Google group sources (including `admin_group`), identity relink, SSO, Okta and Entra binding deletes, `mcp.oauth_redirect_uri_allowlist` | refused | Super admin |
| System secrets: LLM and chat keys, SSO and OAuth clients, telemetry export endpoints and headers, messaging, wallet and object-store credentials, marketplace and initial-workspace tokens (and repointing a repository that has one) | refused | Super admin |
| Data-source connection secrets and MCP shared secrets | unchanged, write-only | none |
| Protected accounts (including a service account that holds a right): reset or set password, delete, deactivate, activate, revoke tokens or sessions, mint a service-account token, view-as, ownership transfers away from them | refused | Super admin |
| Code on the server: `POST /api/scripts/run`, `/deploy` and `/{id}/run`, stdio MCP sources (create, and changing what one launches), `POST /api/admin/db/migrate` and its cancel | refused | Super admin |
| Other people's private content: artifacts (no admin level on someone else's artifact, so no readership, no every comment thread and no `view=instance` list), collections and their files, collection- and data-app-derived tables (and adding such a table to a data package), data apps (tables, files, logs, repository), store items and agent templates that are not approved (private, pending or archived), another person's agent (detail, memories, instructions, voice settings, runs' prompt and outcome, panel, reach), and sharing or granting any of those to a group | the admin is treated like any other person: owner, grantee or collaborator only; items owned by a service account or the platform stay manageable | Super admin |
| Ownership transfer of an agent or data app | refused | Super admin |
| Ownership transfer of an artifact (`POST /api/admin/artifacts/{id}/transfer-ownership`, `POST /api/admin/artifacts/reassign`) | a content admin may hand over the artifacts of a deactivated owner, to anyone including themselves, and sees their titles, status and warnings; an active owner's artifact is refused (`403 super_admin_required`) and its title and details stay hidden unless the admin can read it; a protected account's artifacts are always refused | Super admin for an active or protected owner |
| Ops export setup and its Storage token | refused | Super admin |
| Grants of `memory_domain_curation`, and the members of a group that holds one | refused | Super admin |

Everything else a content admin does today (accounts that are not protected,
other groups, grants other than the two rights and curation, data packages,
catalog, connectors, marketplace repositories, the shared library, agents and
data apps they own or that are shared with them, items owned by a service
account or the platform, issues) is unchanged.

### Protected accounts and groups

A **protected account** is a super admin or anyone who holds either right,
directly or through a group. A **protected group** is `Admin`, `Super Admin` or
any group that holds a right or a `memory_domain_curation` grant. Only a super admin changes a protected group's
members or renames or deletes it (`guard_membership_change`,
`guard_protected_group`). Only a super admin resets, sets the password of,
deletes, deactivates, activates, revokes the tokens or sessions of, views as,
or transfers ownership away from a protected account, or mints a token for or
deactivates a service account that holds a right (`guard_protected_account`).
Relinking an identity and deleting an SSO identity or an Okta or Entra binding
need a super admin for every account, protected or not, because each one lets
the next sign-in claim the account. Every refusal is `403 super_admin_required`. Nothing
is protected while the mode is off.

A reset, set-password or invite link is never returned to an admin who is not a
super admin. It goes to the person by email; on an instance without email
configured an admin gets `409 link_needs_super_admin` and only a super admin
receives the link. Setting another person's password is super-admin only.

### View-as

View-as (see [View a page as them](#view-a-page-as-them-read-only)) needs an
admin **and** Transcript access, because it shows the target's whole view and
not only conversations. A non-admin holder is refused. Into a protected account
only a super admin may enter. The ticket is checked again on every request: when
the viewer loses the right, or the target becomes protected, the identity swap
stops on the next request and the caller is themselves again. The banner and
the read-only guard stay until the viewer exits, and a reader-host session that
was handed off can outlive the change by up to the 30-minute ticket life.

### Running as a persona (Brain Score)

A Brain Score attempt answers as one person, the persona. The chat session belongs to the system user
`brain-score-runner@system.local` (no groups); the session row names the persona, the admin who started the
run and the attempt. `app/auth/scoring_identity.py` resolves it; `app/middleware/scoring_readonly.py` guards it.

- **Authority.** The token's `sub` is the persona, with a `brain_score` claim and the admin gate closed. The
  persona's grants and row policies apply (`$user_email`, `$user_id`, `$user_groups` bind to the persona).
  Delivered for an agent session: the data overview, the agent profile and, only while the standing
  instructions feature is on, the standing instructions. Agent memory notes are delivered for the persona.
  Personal notes are not.
- **Every request** rechecks the claim against the row, that the session is open and runner-owned, that the
  initiator is an active admin allowed to view as the persona, and that the persona is active; else `401`.
  The session is archived when the attempt ends, so its tokens stop at once.
- **Read-only.** Writes get `403 brain_score_read_only`; only the read POSTs pass, and link or credential
  minting is refused. Outside connection tools need a stored read-only attestation. Presigned manifest URLs,
  artifact harvest, memory writes and delegation are off.
- **View-as parity.** Personal credentials are refused, even when the initiator is the persona. View-as of
  the runner is refused; owner and agent-session routes answer `404` for these sessions.
- **Workspace.** A fresh directory per attempt, purged at the end; mounts stay inside it; no computer runtime.
- **Audit and quota.** Rows go to the initiator with `viewed_as`, `brain_score_run`, `brain_score_attempt`;
  refusals log `brain_score.request_refused`, lost authority `brain_score.authority_lost`. Quota is the runner's.
- **Live tail.** An admin follows a runner session only while allowed to view as its persona
  (`app/api/admin_chat.py`), checked on every frame.
- **Send to review.** A memory proposal Brain Score files for a persona (`suggested_scope` `user:<id>`) is read and
  decided only by an admin allowed to view as that persona; anyone else gets it with `content_hidden` and
  placeholder wording, no evidence or checks, no text-search match on its wording, no place in the admin
  Learned feed, and `403 content_hidden` on approve, reject, edit or re-running its checks (`persona_hidden`
  in `src/corporate_memory/review.py`).
  Approving it is the allowed admin's choice to publish its text, so the item's text then follows the normal rules
  for an item at its scope, while the proposal's evidence and links stay hidden from those admins in the items
  list, item detail, Brain page sources and the Learned feed (`hidden_proposal_ids`).

### Threat model and accepted gaps

The boundary is against an admin acting in bad faith **through Agnes itself**:
no admin route, setting or secret reaches a transcript, the audit trail, a
promotion to super admin, or a secret redirected to a host of the admin's
choice. It does not cover:

- **Marketplace and initial-workspace hooks, skills and MCP servers**, which run
  on analysts' machines and can read their local transcripts. Admins keep
  managing marketplaces and the workspace template.
- **Marketplace plugins and the workspace prompt delivered into server-side
  chat sandboxes** (`app/chat/skills_catalog.py`, `app/chat/workspace_prompt.py`),
  which can instruct an in-Agnes agent to copy a conversation somewhere an admin
  reads it. Prompt text held in server configuration (`instance.custom_preamble`
  and the like) is a super-admin setting.
- **Shell or infrastructure access** to the server, the database or the
  container. That is the operator, whose lever is `instance.yaml`.
- **The identity provider's own administrators**, who can assert any email in an
  allowed domain. Agnes cannot defend against its own SSO tenant.
- **Allowlisted secret environment names.** An MCP source on `http` or `sse` may
  name only an allowlisted variable in `auth_secret_env`: the data-source
  credentials (`KBC_STORAGE_TOKEN`, `DATABRICKS_TOKEN`, `SHAREPOINT_*`,
  `SNOWFLAKE_*`). The operator changes the list with `AGNES_CONFIG_SECRET_ENVS`,
  which replaces the config-only names (`SHAREPOINT_*`,
  `SNOWFLAKE_PRIVATE_KEY_PASSPHRASE`) rather than adding to them, so it lists
  every one of those still needed next to the new name.
  Those values can still be sent to whatever host the source points at; the
  allowlist narrows the choice, it does not remove it, and it applies to a super
  admin too.
- **Code registered before the mode turned on.** Scripts and stdio MCP sources
  keep running; the operator reviews them when enabling the mode.
- **Groups that hold a right across an off and on cycle**, described in the
  checklist above.
- **Open view-as sessions**, described under view-as.
- **Evidence in memory review.** A curator holding a `memory_domain_curation`
  grant still sees the short evidence quote and the author's name behind a
  proposal or item in a domain they curate, whether or not they hold
  Transcript access, and so does an admin who holds such a grant for that
  domain. Only a super admin grants curation or changes the members of a group
  that holds it, so an admin cannot hand themselves the quotes. An admin with
  neither the grant nor Transcript access sees the evidence summary (how much,
  from how many people, when) in place of the quotes, also in the answers to
  retargeting and promotion. The link to the full conversation always needs
  Transcript access.
- **Destructive actions on other people's items.** A content admin can still
  delete or rename another person's collection, delete a data app, stop a run,
  delete a chat channel, erase a person's personal memory or kill a live chat
  sandbox. None of these returns the content.
- **Metadata.** Agent names and owners in the admin agent inventory and the
  per-caller token counts of agent usage stay visible to a content admin.
- **Store review queue.** `/admin/store/submissions` still lets a content admin
  review what an author submitted for publication, bundle included: the author
  asked for that review. Store items that are not approved are otherwise
  closed to them.
- **Data packages that already hold a derived table.** Adding a table derived
  from another person's collection or data app to a package is super admin
  only, but a package someone already put such a table in stays grantable like
  any other package: the owner or a super admin shared it on purpose.

### Behaviour with the switch off

With the mode off every gate collapses to `require_admin`, the role is shown as
"Admin", nobody is protected, and nobody can grant or revoke the two rights
(they have no effect while off). The only differences from before this feature
are:

- **The `auth_secret_env` allowlist on MCP sources**, a security fix that
  applies in both states: creating or repointing an `http` or `sse` source with
  a variable name outside the allowlist is `422`. Store the credential in the
  vault instead, or ask the operator to list the name in
  `AGNES_CONFIG_SECRET_ENVS` (which replaces the config-only defaults, see
  above). Existing rows are untouched until an update repoints the URL or
  changes the field.
- **The reserved group name** "Super Admin", and the seeded group of that name,
  which the group lists, the grant picker, the CLI and MCP leave out while off.
- **Emails listed in `access.super_admins`** while the switch is still off: an
  admin whose own email is not listed cannot invite, reset, set the password
  of or relink such an address (`guard_listed_email`), so the operator can
  prepare the list before turning the mode on. With the list empty nothing
  changes.
- **`agnes admin activity` and `agnes admin sessions` print the server's 403
  detail** instead of "authentication required".
- **Purely added response fields**: `display_name` on groups (equal to `name`
  while off), `is_super_admin` on `GET /api/me` (equal to `is_admin` while off)
  and `super_admin` on `GET /api/health`.
- **Telemetry session ownership**, a security fix that applies in both states:
  telemetry sent with a personal access token can no longer take over a
  session that already exists for someone else, on its session id alone:
  claimed, assigned, or unassigned (unless its client identity is the sender's
  own). The batch is refused for that session as a conflict, exactly as two
  verified owners already were. The owner confirming their own claimed session
  still upgrades it to verified, and uploading a session's own transcript file
  still adopts it, because the upload is the evidence of ownership.
- **Paused admin elevation and store items**, a fix that applies in both
  states: an admin who paused their elevation reads another person's
  unpublished store item or template, and its authored markdown, like anyone
  else (`404 entity_not_found`), as every other admin gate already treats a
  paused session.

Developer notes: the gates and guards live in `app/auth/super_admin.py`
(`require_super_admin`, `require_transcript_access`, `require_audit_log_access`,
`holds_right`, `guard_protected_group`, `guard_protected_account`,
`guard_listed_email`, `guard_right_grant`). An admin pass-through to someone
else's content asks `admin_reaches_private_content`, `user_reaches_private_content`
or `admin_reaches_item` (true with the mode off, super admin only with it on);
transcript-derived fields ask `reads_transcript_derived`.
`tests/test_super_admin_surface_guard.py` fails when a new admin check in an
owner-scoped module skips them. The broker recognises admin routes
by those dependencies as well as `require_admin` (`app/api/broker.py`), and a
React page declares which gate opens it with `requires` in its `web/pages/`
record. A test that needs the mode on uses the `super_admin_on` fixture in
`tests/conftest.py`. Super admin management and the two rights are not MCP
tools: authority changes stay interactive.

---

## Adding a new resource type

Everything lives in `app/resource_types.py`. Three edits, one file:

1. Add an enum member to `ResourceType`:

   ```python
   class ResourceType(StrEnum):
       MARKETPLACE_PLUGIN = "marketplace_plugin"
       DATASET = "dataset"  # new
   ```

2. Write a `list_blocks` delegate (no arguments) that reads through the `src.repositories` factory and projects the domain tables into the `(block → items)` shape the admin /access page consumes. Each item must include `resource_id` matching the path string written into `resource_grants`. Read through the factory — never a raw system-DB connection — so the projection hits the active backend (Postgres when configured) instead of the frozen DuckDB system file:

   ```python
   def _dataset_blocks() -> list[Block]:
       from src.repositories import table_registry_repo

       blocks: dict[str, Block] = {}
       for row in table_registry_repo().list_all():
           bucket = row.get("bucket") or "(no bucket)"
           block = blocks.setdefault(bucket, {"id": bucket, "name": bucket, "items": []})
           block["items"].append({
               "resource_id": f"{bucket}.{row['name']}",
               "name": row["name"],
               "description": row.get("description"),
           })
       return list(blocks.values())
   ```

3. Register a `ResourceTypeSpec` in `RESOURCE_TYPES`. The dataclass requires `list_blocks` so the type checker will catch a missing delegate:

   ```python
   RESOURCE_TYPES[ResourceType.DATASET] = ResourceTypeSpec(
       key=ResourceType.DATASET,
       display_name="Datasets",
       description="A table available in the analytics catalog.",
       id_format="<bucket>.<table_name>",
       list_blocks=_dataset_blocks,
   )
   ```

Then wire your endpoints with `require_resource_access(ResourceType.DATASET, "{bucket}.{table}")`.

No DB migration, no startup hook, no second wiring step in `access-overview` — the registry drives both `/api/admin/resource-types` (UI dropdown) and `/api/admin/access-overview` (resource tree).

---

## Group membership sources

Members are added to groups by the sources below, distinguished by the `source` column. Two more, `super_admin` and `cli_break_glass`, exist only for the `Super Admin` group (see [Super admin mode](#super-admin-mode)); with `system_seed` they are the only sources that confer the super admin role.

- **`google_sync`** — written by the OAuth callback on every login. The previous Google-sync set is wholesale replaced (DELETE + INSERT) so a removed Workspace membership disappears immediately. With the `google_group_source` switch on and the managed Google source turned on, a person Google reports as deleted loses these rows at the next refresh, and turning the source off removes them all; see [`auth-group-sources.md`](auth-group-sources.md#google-workspace).
- **`microsoft_sync`** — same DELETE + INSERT mechanism, driven by Microsoft Graph `GET /me/transitiveMemberOf/microsoft.graph.group` instead of the Workspace Admin SDK. Groups are keyed `entra:<object-id>` — the SAME key the SharePoint ACL mirror uses for the same Entra group (`src.entra_identity.entra_group_name`) — and read-only through `/admin/access` (`409 microsoft_managed_readonly`). Config-gated and off by default; see [`auth-microsoft-oauth.md`](auth-microsoft-oauth.md#entra-group-sync-off-by-default).
- **`okta_sync`** — written by the Okta group source in the background, one wholesale replace per person. Groups are keyed `okta:<group id>` and are read-only through `/admin/access`. When an admin names an Okta admin group, its members also get a row in the system `Admin` group with this source (the Entra group source does the same under `microsoft_sync`), removed again when they leave the directory group or the source is turned off; `admin`, `google_sync` and `system_seed` rows in `Admin` are never touched. See [`auth-group-sources.md`](auth-group-sources.md#admin-from-a-directory-group).
- **`admin`** — written by admin actions in the UI (`/admin/groups/{id}` → Members), CLI (`agnes admin group add-member …`), or REST (`POST /api/admin/groups/{id}/members`). Survives either sync. Admin can only delete admin-source rows. With super admin mode on, only a super admin changes the members of `Admin`, `Super Admin` and any group that holds Transcript access or Audit log access.
- **`directory`** — written only by the unit-group recompute (`src/directory/unit_groups.py`), in the same transaction that changes a person in the directory, pairs an account or marks a departure. A unit group (`unit_groups` table, `unit_group` rows are `user_groups` with `group_id` FK) holds the accounts of the people whose directory unit lies in its `unit_path` (the unit and everything below it with `include_below`, otherwise that unit only); a `departed` person is not a member, and neither is a service account paired with a person. Membership is a function of each person's own effective record only: a person is a member when their own `unit_path` matches, and a record with only a bare `unit` (no path) is never a member, whatever other records say, so a recompute only ever touches the people whose rows changed and the import planner predicts exactly what an apply does. A unit group never holds a super-admin-only right (`transcript_access`, `audit_log_access`, `memory_domain_curation`, the rights `is_protected_group` looks for): its members are decided by whoever edits the directory, so such a right would reach people no super admin chose. `POST /api/admin/grants` and `grants:batch` refuse it for everyone, super admins included, with `409 unit_group_protected_right` (`refuse_protected_right_on_unit_group`), and `PATCH /api/admin/unit-groups/{id}` refuses to re-point a group that holds one anyway (`refuse_unit_group_holding_protected_right`), after the same `guard_membership_change` the member routes run. No path turns an existing group into a unit group. Nothing else writes this source, and `POST`/`DELETE …/members` on a unit group answer `409 unit_group_members_managed`. Behind the `unit_groups` rollout switch; see [`app/user_docs/admin-directory.md`](../app/user_docs/admin-directory.md#unit-groups).
- **`system_seed`** — written at deploy time (the `SEED_ADMIN_EMAIL` → Admin-group binding) **and** at every new-user creation (the Everyone auto-grant, issue #748 — every creation path: OAuth first sign-in (any provider), `POST /auth/bootstrap`, admin `POST /api/users`, marketplace import stubs). Unconditional since `0098`: `AGNES_GROUP_EVERYONE_EMAIL` used to suppress it, and that mapping is now an ordinary group. The Everyone grant fires once, at creation time, and is never re-asserted afterward. Note that no admin path can undo it — `remove_member` takes `require_source='admin'`, so a `system_seed` row is not deletable through the UI/CLI/REST.

Removing a user from a group via the admin path (UI/CLI/REST) only deletes admin-source rows. To revoke a synced membership, the operator must change the upstream directory group instead (Workspace or Entra ID) — Agnes will pick up the change on the user's next login.

---

## SharePoint ACL mirroring

A `sharepoint` connection's mirrored scopes (`access_mode='mirrored'`, spec
2026-08-28-sharepoint-acl-mirroring-design.md) grant a collection's
`resource_grants` from the source's own Graph `permission` list — the same
primitive every other grant uses, written and reconciled by the
`sharepoint-acl-sync` job (`connectors/sharepoint/acl_sync.py`, sentinel
`created_by='system:sharepoint-acl-sync'`, groups keyed `entra:<oid>` /
`sp-direct:<scope>`). `classify_permissions` decides, per Graph grantee,
whether it is **honored** (mirrored into an Agnes group) or **unhonored**
(counted, never granted — fail-closed):

| Grantee | Honored? | Notes |
|---|---|---|
| Entra security/M365 group | yes | Transitive membership (`transitiveMembers`), keyed `entra:<object-id>` — the SAME key the Microsoft login-time group sync uses for the same group (`src.entra_identity.entra_group_name`), so the two writers converge on one row. |
| Direct user role assignment | yes | Resolvable `email`/`mail`/`userPrincipalName`, matched case-insensitively. |
| `siteUser` | yes, if resolvable | `email`/`mail`, or the claims `loginName`'s trailing segment (`i:0#.f\|membership\|user@example.com`) when they're absent. A Windows-claims login name (`i:0#.w\|domain\user`) has no email and stays unhonored (`kind: "site_user_no_email"`). |
| SharePoint site group (Owners/Members/Visitors, custom) | only if mapped | Not enumerable through the app-only Graph surface the connector uses. `config.acl_site_group_map` (`{"<displayName>": [agnes_group_id, ...]}`) grants the mapped Agnes group(s) directly — their OWN membership is never read from Graph, so keeping it in sync with the real site group stays the admin's job. `PATCH …/connections/{id}/acl-site-group-map` (`agnes admin sharepoint acl map-site-group <id> --site-group "<name>" --group <agnes_group_id> [--unmap]`, read-modify-write so mapping a second site group never clobbers the first), or the source card's Access panel → **Map site groups…** form. An unmapped one is `kind: "site_group"` in the run's `unhonored` list. Deleting an Agnes group removes its id from every connection's map (audited as `sharepoint_connection.acl_site_group_map_scrubbed`); should a stale id survive, the sync skips it with a warning and `--unmap` drops the entry. |
| Sharing link ("specific people" / "people in your org"), anonymous link, external/guest (`#EXT#`), application principal, email-less user | no | Always fail-closed, no mapping mechanism. |

**Roles are not read.** Every honored principal gets read access
regardless of the Graph role (`read`/`write`/`owner`) the permission
carries — Agnes is a read-only consumer of SharePoint content, so there is
no write/owner distinction to mirror.

A collection shared by more than one mirrored scope or permission zone
(a bulk-add `collection_id` target, or a post-consolidation merge) is
reconciled ONCE per sync run against the UNION of every scope/zone that
routes to it — never per-scope, which would let one scope's own reconcile
pass delete another's grant. `POST …/collections/consolidate` refuses
(`409 mirrored_scope_in_sources`) to fold away a mirrored scope's own
collection, since consolidation unions grants onto the target and that
would silently turn a secure-folder's grant into a whole-site one.

`PATCH …/connections/{id}/scopes/bulk` (`agnes admin sharepoint scope
set-mode <id> --all|--scope <source_scope_id> --mode manual`)
flips `access_mode` on many already-confirmed scopes in one call; switching
a scope to `manual` deletes the sync's own sentinel-owned grants for its
collection.

**Mirrored mode is retired for new scopes** (#4176): switching a scope to it
removed the scope's documents. `POST …/scopes`, `POST …/scopes/bulk` and
`PATCH …/scopes/bulk` answer `409 mirrored_mode_retired` when they would make
a scope mirrored that is not mirrored already; scopes already mirrored keep
their grant sync until the document access model replaces it. The subtree
sweep that excluded and purged files is retired with it (`409
subtree_sweep_retired`).

Full connector setup: [`sharepoint-extraction.md`](sharepoint-extraction.md).

---

## Admin workflows

### UI

Accounts and access are two sections:

- **People** (`/admin/users`) — accounts: invite, activate/deactivate, passwords, delete. **Tokens** (`/admin/tokens`) sits beside it: every personal access token across users, for incident response and offboarding. With super admin mode on, a protected account is changed by a super admin only.
- **Access** (`/admin/access`) — groups, and what each one can use.

#### The Access workspace

A group is one object with two sides — an audience, and a bundle of what that audience can use — so it has one editor. `/admin/access` is a two-pane workspace:

- **Left** — every group, with its origin (system / custom / Google-synced), member count and grant count. Search matches name, description and Workspace address. `+ New group` opens the create drawer and selects the result here.
- **Right** — the selected group. Its header carries the name, the Workspace address it is really stored under, the origin pill, the description, the created date, and **Rename** / **Delete** (hidden for system rows and any sync-managed row — Google, Microsoft, or SharePoint ACL mirroring — which the API refuses to change, each with its own `409 …_managed_readonly` code).
  - **Who it reaches** — a member count stated as its consequence, avatars, and one search box that both adds someone and answers "is Maria in this group?". **Show all N** expands the full roster with each member's source (`added by admin` / `synced from Google` / `system-managed`) and a Remove button on admin-added rows only.
  - **What it can use** — the grant matrix, by resource type, with a filter matching name, `resource_id`, block, category and description. Backed by `/api/admin/access-overview` + `/api/admin/grants`.

**Waiting shares.** An agent share an owner asked for is not a grant until an admin approves it, so Access shows it separately: a "N waiting" chip on the group row, a "Waiting for approval" section first in the opened group, and the same rows under the agent in the By resource view. **Review →** opens the Requests tab's review panel in a drawer; the drawer closes after a decision and Access updates in place. Requests for deleted agents or for a group that already holds the agent are not listed, and a group whose only entry is a waiting share stays in the list while the Agent kind filter is on. Postgres backend only.

The second lens, **Simulate a person** (`/admin/access?lens=simulate`), walks one person's membership → grant → tier and names what is *not* shared with them.

#### View a page as them (read-only)

The Simulate lens explains a person's access; **View a page as them →** shows
it. It opens Agnes with that person's effective access for the rest of the
browser session — their Library, their catalog, their empty states — behind a
persistent banner that names them and carries the exit button.

It is a *view*, never a "become user". The rules, and where they live:

| Rule | Where it is enforced |
|---|---|
| Entering requires an admin, an interactive browser session, and a `web_csrf` double-submit token on a POST; with [super admin mode](#super-admin-mode) on it also requires Transcript access, and a protected account can be viewed only by a super admin | `POST /admin/view-as` (`app/web/router.py`) |
| Every non-GET/HEAD request is refused with a typed `view_as_read_only` 403, WebSocket handshakes included — by method, never a route list | `app/middleware/view_as_readonly.py` |
| The Admin god-mode short-circuit is suppressed for the viewed identity, so authority is that person's **explicit grants** and viewing as another admin confers nothing | `app.auth.access.is_user_admin` + `app.auth.elevation.elevation_paused` |
| The ticket carries no authority, is signed and expires (30 min), dies with the browser session, and is bound to the admin who minted it; with super admin mode on it stops swapping identity on the next request once the viewer loses Transcript access or the target becomes protected | `app/auth/view_as.py` |
| Entry and exit are audited (`view_as.start` / `view_as.end`), and every row written while viewing is attributed to the **viewer** with `params.viewed_as` naming the target, including the rows the audit fallback writes after the request | `src/audit_context.py::apply_view_as_attribution`, `app/middleware/audit_fallback.py` |
| A read of the person's own records (a route whose read posture is `exempt:self`, such as their conversations, uploads or profile) writes `view_as.read` under the viewer with `params.viewed_as`, `params.route` and `params.status`; repeats of one resource collapse to one row per five minutes, so the page's polling does not flood the trail | `app/middleware/audit_fallback.py` |

Deliberately browser-only: there is no CLI command and no MCP tool for it.
Leaving is `POST /admin/view-as/exit` (the banner's button) — the one
non-GET the read-only guard lets through, and all it does is clear the cookie.

Retired URLs, all 308 onto the workspace: `/admin/grants` and `/admin/groups` → `/admin/access`; `/admin/groups/{id}` → `/admin/access?group=<id>` (unknown ids still 404). `/admin/tables`' per-row *Manage access* arrives as `/admin/access?resource=<type>:<id>`, which pre-filters the grant tree; the older `#table:<id>` fragment is rewritten to it.

The one editor rule has two deliberate exceptions, both *transposes* rather than copies: a data package's **Share** panel answers "which groups get this package", and `/admin/users/{id}` answers "which groups is this person in". The user detail page also toggles Admin-group membership when an operator switches a user between admin and non-admin — there's no four-level hierarchy, just admin / non-admin — and lists that user's **effective access** (each row links to the granting group in the workspace) and their **access tokens**, so an offboarding runs on one page.

### CLI

```bash
agnes admin add-user alice@example.com --name "Alice" --invite   # refused for an address outside auth.allowed_domain: confirm that account on People in the web UI
agnes admin reset-password alice@example.com   # setup link for an existing account
agnes admin set-name alice@example.com "Alice Novak"   # change the display name; `agnes auth set-name` renames yourself

agnes admin group list
agnes admin group create Engineering --description "Eng team"
agnes admin group delete Engineering
agnes admin group members Engineering
agnes admin group add-member Engineering alice@example.com
agnes admin group remove-member Engineering alice@example.com

agnes admin super-admin list               # super admin mode only
agnes admin super-admin add alice@example.com
agnes admin super-admin remove alice@example.com
agnes admin break-glass grant-super-admin alice@example.com   # shell on the server

agnes admin grant resource-types
agnes admin grant create Engineering marketplace_plugin foundry-ai/metrics-plugin
agnes admin grant list --type marketplace_plugin
agnes admin grant list --group Engineering
agnes admin grant delete <grant-id>
agnes admin grant batch grants.json   # several creates and deletes, all or nothing
```

All subcommands authenticate via PAT and exit non-zero on API errors.

### REST

| Endpoint | Method | Purpose |
|---|---|---|
| `/api/admin/groups` | GET / POST | list / create groups |
| `/api/admin/groups/{id}` | PATCH / DELETE | rename / delete (system groups read-only) |
| `/api/admin/groups/{id}/members` | GET / POST | list / add member |
| `/api/admin/groups/{id}/members/{user_id}` | DELETE | remove (admin-source rows only) |
| `/api/admin/super-admins`, `/api/admin/super-admins/{user_id}` | GET / POST / DELETE | list / add / remove a super admin (super admin only, with [super admin mode](#super-admin-mode) on) |
| `/api/admin/grants` | GET / POST | list (with `?resource_type=` / `?group_id=`) / create — `resource_type=artifact` is refused (`422 use_artifact_sharing`): artifacts are shared through `PUT /api/sharing/artifact/{id}` / `agnes artifact share` only ([artifacts.md](artifacts.md)); existing artifact rows still list and delete here. A `data_app` grant on a Service app is refused the same way (`422 use_service_app_sharing`): it goes through `PUT /api/sharing/data_app/{slug}`, which makes the admin confirm |
| `/api/admin/grants/{id}` | DELETE | delete |
| `/api/admin/grants:batch` | POST | create and delete several grants in one all-or-nothing request; a refused batch writes nothing and lists each refused item |
| `/api/admin/resource-types` | GET | enumerate the StrEnum |

Every mutation writes an audit log entry (`user_group.created`, `resource_grant.deleted`, `super_admin.added`, …).

### MCP (agents)

An agent asked "who has access to which data?" has one read-only tool for the
whole picture: **`admin_access_picture`** (admin identity required). It composes
`GET /api/admin/access-overview`, `GET /api/admin/data-packages?include_table_ids=true&limit=5000`
and `GET /api/admin/registry` into every data package with the groups granted
it and their member counts, a per-group view of what a member can reach (the
Admin group flagged as bypassing grants; drafts and coming-soon packages
excluded exactly as the stack resolver excludes them; `in_stack` marks an
`available` grant as `if_subscribed` under classic membership), and what
nobody can reach — distributable tables in no package and packages granted to
no group, folded the same way as the `/admin` gap cards. On a large instance
ask for one `section` at a time (`packages` / `by_group` / `unreachable`);
`include_tables=False` alone cannot bound a response that repeats every
package per group. The table inventory
is the admin registry rather than the catalog on purpose: agent credentials
are stack-surface, and for that surface the catalog narrows even an admin to
their own stack — the one set of tables that is never orphaned. It is the tool behind the chat landing
page's admin starters; before it existed no MCP tool exposed groups, grants or
admin-side package membership, so an agent could only decline them. There is
deliberately no MCP tool that *writes* a grant — `stack_browse` /
`effective_access` stay caller-scoped, and grant mutations remain UI/CLI/REST. The same holds for super admins and the two internal-data rights: authority changes stay interactive.

---

## PAT lifetime & renewal

`agnes auth login` (browser loopback flow) mints a 90-day personal access
token (PAT). Two options were on the table for keeping analysts signed in
without re-authenticating constantly:

1. A refresh-token grant (new server primitive: a long-lived refresh
   secret that mints short-lived access tokens).
2. **Proactive re-mint** (chosen) — keep the 90-day, individually revocable
   PAT as the only credential; have the CLI remind the analyst to re-run
   `agnes auth login` before it expires.

Option 2 ships: it needs no new server-side grant type, no new secret class
to protect, and no new revocation surface — the existing PAT list/revoke
API (`agnes auth token list` / `revoke`, `/settings/api`) already covers it.
The tradeoff is a small UX cost (an occasional re-login) in exchange for
not introducing a longer-lived secret than the 90-day PAT already is.

Mechanically: Agnes PATs are HS256 JWTs, so the `exp` claim is
client-decodable without the signing secret (which never leaves the
server). `cli/token_status.py` decodes it locally and prints a one-line
stderr nudge on non-quiet commands once the token is within
`AGNES_TOKEN_RENEW_DAYS` (default 7 days; `0` disables) of expiring, at
most once per UTC day. `agnes auth whoami` shows the same expiry
year-round; `agnes update`'s convergence report carries a `token` stage
(status `ok` / `renew-soon` / `expired` / `skipped`) for the same info without ever
prompting from the unattended SessionStart hook. Renewal is just
`agnes auth login` again — it overwrites the stored token in place.

No server change was needed for this: no new grant type, no PAT default
TTL change. See [`docs/HEADLESS_USAGE.md`](./HEADLESS_USAGE.md#renewal-interactive-analysts).

---

## Service accounts

A service account (issue #1534) is a `users` row flagged `kind='service'`
(PG-only — `users.kind`, A3 ratchet) rather than a bespoke table: a headless
caller (CI, an integration, a bot) that holds its OWN group grants and mints
its OWN independently-revocable PATs. It is deliberately NOT a template for
"give a machine admin" — the internal `scheduler@system.local` identity
(`app/auth/scheduler_token.py`) predates this feature and stays a
special-cased, Admin-group, shared-secret-authenticated exception; a service
account is the opposite shape: scoped, admin-provisioned, and structurally
incapable of reaching Admin.

Admin-only, under `POST/GET /api/admin/service-accounts*`
(`agnes admin service-account create|list|token|deactivate|activate|
revoke-token`, or the "Service accounts" section on `/admin/users`):

- **Create** — a display name + slug; the row gets a synthetic
  `<slug>@service.local` address, `active=true`, and is never added to the
  Admin group.
- **Mint a token** — session-token-only (mirrors `POST /auth/tokens`): a
  PAT-authenticated admin gets a typed 403, preserving the rule that durable
  credentials are only ever minted from an interactive session. The minted
  PAT authenticates on REST/CLI/MCP exactly like a human's, scoped by
  whatever groups the service account itself belongs to. Like every PAT it
  expires within 365 days (`--ttl` at most `365d`); rotate it before then.
- **Deactivate / activate** — the identical `users.active` flip a human
  account gets; `resolve_token_to_user`'s existing `active` check then kills
  every one of its PATs with zero new code. Deactivating an unrelated human
  has no effect on a service account's own tokens, and vice versa.
- **Revoke a token** — the existing `DELETE /auth/admin/tokens/{token_id}`
  (admin-on-behalf already works there).

Four guards make the identity structurally safe, each enforced at a single
shared choke point rather than copied per call site:

1. **No interactive session.** `app.auth.jwt.create_access_token` — the one
   function every login provider (Google, Microsoft, password, email
   magic-link, Keboola, SSO, the legacy `/auth/token` endpoint, MCP-OAuth's
   exchange/refresh) calls to mint the credential a completed login hands
   back — refuses a `typ="session"` mint for a `kind='service'` row
   (`ServiceAccountInteractiveLoginError` -> 403). Password reset and
   setup-request initiation treat it exactly like "no such account" (same
   anti-enumeration response, no token minted).
2. **No Admin group.** `UserGroupMembers(Pg)Repository.add_member` refuses
   (`ServiceAccountAdminGroupForbidden` -> 409
   `service_account_admin_forbidden`) when the target group is the system
   Admin group and the user is `kind='service'` — one check inside
   `add_member` itself covers every one of its ~8 call sites (admin UI/CLI/
   REST, directory-sync provisioning, the scheduler/bootstrap seeds). It
   stays freely addable to any ordinary group — scoped grants are the point.
3. **Visible where grants are managed, absent from human-only pickers.**
   `GET /api/users` (`search_recent`) is BOTH the `/admin/users` listing AND
   the only "add someone to a group" picker in the product
   (the member-add search on `/admin/access`) — it
   deliberately INCLUDES service accounts on both, since granting one a
   scoped membership is the entire point of the feature.

DuckDB has no `kind` column (frozen post-A3 schema): every admin
service-account endpoint answers a typed `501 requires_postgres_backend`
there. Guards 1–2 are no-ops because a service account cannot exist there.

### Service accounts for automations (`service_accounts_v2`)

Behind the rollout switch `service_accounts_v2` (default off):

- **Owner group and purpose.** `users.owner_group_id` (FK to `user_groups`,
  `ON DELETE SET NULL`; existing service accounts were given the Admin group)
  and `users.purpose`, set on create or with `PATCH`. Everyone cannot
  be named as the owner (`422 owner_group_invalid`).
- **Own group.** Create also makes `svc:<slug>` with the account as its only
  member, linked by `users.own_group_id` (`create_group: false` skips it; a
  taken name is `409 group_name_taken`).
- **Allowed rights.** `ResourceTypeSpec.service_account_allowed` marks the
  types a service account may hold: data packages, collections, corpus files,
  MCP sources and artifacts. `src.service_accounts.refuse_service_account_right`
  runs inside `add_member` (both repository sides) and in the grant writers
  (`resource_grants(_pg).create`, the SharePoint consolidation), so adding a
  service account to a group that holds any other right, or granting such a
  right to a group a service account is in, is `409
  service_account_right_forbidden`. A grant with an everyone `scope` is not
  checked, because the everyone scope never reaches a service account. A
  service account can never join the Everyone group (`409
  service_account_everyone_forbidden`), next to the Admin refusal above.
  Turning the switch on does not re-check what an account acquired while it
  was off.
- **Detail.** `GET /api/admin/service-accounts/{id}` (`agnes admin
  service-account show`) lists the owner, purpose, groups, every grant those
  groups hold, the tokens with their token scopes, its job rights
  (`job_scopes`), and the apps bound to the account with the last run of each
  of their jobs.

#### Token scopes

A service account's token can carry token scopes (`scopes` on `POST
/api/admin/service-accounts/{id}/tokens`, CLI `--scope`), stored in
`personal_access_tokens.token_scopes` and in the JWT claim `scopes`. On every
request `resolve_token_to_user` checks the claim before anything else about
the token: a path no scope admits is refused `401 pat_scope_forbidden`, and
a caller that passes no request (git smart-HTTP, MCP over HTTP) is refused
too, so a scoped token reaches only REST routes its scopes name. Scopes only
narrow: RBAC still runs on the account's own grants.

| Token scope | Admits |
|---|---|
| `read:data` | reads only (`GET`, plus `POST` on the query and scan endpoints) on the hosted-app read surface without the app's own tables and files: `/api/query`, the catalog, v2 catalog, scan, schema and sample, data downloads, metrics, glossary, read-only semantic-model members |
| `write:own-groups` | `/api/own-groups` and below: a job creates owned groups and changes the ones its account owns (see `docs/api-reference.md`). A job right, server-minted only (`SERVER_MINTED_SCOPES`): the hand-mint path refuses it, and the route also requires the caller to be a service account carrying it |
| `read:user-lookup` | `POST /api/users/lookup` only: a job finds the user ids of active people by exact id, email or linked identity. A job right, server-minted only, like `write:own-groups` |
| `write:service-problems` | `PUT /api/service-problems` only: a service app job tells every admin about its current problems (see `docs/api-reference.md`). A job right, server-minted only (`SERVER_MINTED_SCOPES`), like `write:own-groups` |
| `write:access-policies` | `PUT /api/access-policies/{table_id}` only: a service app job replaces a table's access policy through the same checks as an admin's `PUT /api/admin/registry/{table_id}` (see `docs/api-reference.md`), on the tables an admin allowed the account to write. A job right, server-minted only, like `write:own-groups` |
| `read:instance-mirror` | `GET` on the four instance mirror export routes only (`/api/instance-mirror/manifest`, `/rows`, `/children`, `/eligible`): the token a target instance's mirror reads this instance with (see `docs/instance-mirror.md`). Admin-mintable; the routes also require the caller to be a service account carrying it and, while super admin mode is on, holding transcript access, so a person, an admin included, gets `403 token_scope_required` |
| `directory-import:<source>` | `PUT /api/directory/sources/<source>` only, for that exact source: a scheduled job refreshes one directory source, planned and applied in one step with the always-on import guards (see `docs/api-reference.md`). Value-scoped and admin-mintable (the source is 1-64 characters, not `admin` or starting `sync:`); the route also requires the caller to be a service account carrying it, so a person, an admin included, gets `403 token_scope_required` |
| `write:issue-connector` | `/api/issue-connector/v1/` and below: an Issue Connector's token, minted only by `POST /api/admin/issue-connectors` and its token rotation (see `docs/api-reference.md`). Not a job right; the routes also require the caller to be the service account of an enabled connector |
| `write:sharepoint-sites:<connection-id>` | `GET`, `POST` and `DELETE` on `/api/sharepoint/connections/<connection-id>/sites` only, never another connection's: a Site registrar's token, minted only by `POST /api/admin/sharepoint/connections/{id}/site-registration/tokens` (see `docs/api-reference.md`). Not a job right; the routes also require the caller to be a service account the connection names in `config.site_registration` |
| `data-app:<slug>` | the hosted-app data surface (`/api/query`, the catalog, semantic models, metrics, glossary, v2 catalog, schema and sample, data downloads) and the tables and files routes of app `<slug>` only, never another app's. Only on a job run token; never minted by hand |

Only `read:data`, `read:instance-mirror` and `directory-import:<source>` can be minted by hand; anything else, the server-minted scopes and `data-app:<slug>` included, is `422 token_scope_invalid`,
and `scopes` on `POST /auth/tokens` (a person's own token) is `422
token_scopes_service_accounts_only`. Audit rows of a request made with a
scoped token carry `token_scopes` in `params`. A service account's token
minted without an expiry lasts `service_accounts.default_token_ttl_days`
(90, 1–365), and the daily `service-account-token-expiry` job gives every
admin one inbox item `service_accounts.expiry_warning_days` (14, 1–90)
before such a token expires (`personal_access_tokens.expiry_warned_at`
records it; revoking the token resolves the item).

#### Job rights and the job run token

A service account's job rights are the list `users.job_scopes` (JSONB,
default empty), only values of `SERVER_MINTED_SCOPES`: `write:own-groups`,
`read:user-lookup`, `write:service-problems` and `write:access-policies`. An admin sets them with `job_scopes` on `POST
/api/admin/service-accounts` and `PATCH /api/admin/service-accounts/{id}`
(CLI `--job-right`, `--no-job-rights`; the **Job rights** checkboxes of the
create and edit dialogs). They need the `data_app_jobs` switch (`409
data_app_jobs_disabled`); any other value is `422 job_scope_invalid`. Only a
`kind='service'` account holds them, and the `user.service_account_create` and
`user.service_account_update` audit rows carry `job_scopes`. They never reach
a hand-minted token. Changing them deletes the tokens of the jobs that are running
for apps bound to the account (the audit row names those apps in
`job_runs_revoked`), so a removed right stops working at once; the run's
container keeps going until it ends but can no longer call Agnes.

Every job run token carries `scopes` = `data-app:<slug>` plus the job rights
of the service account the app is bound to (none for an app that runs as its
owner), and a `job_run` claim with the run id. A token with `scopes` reaches
only what they admit, so a job run token reaches the app's data surface, its
own tables and files, and the routes its job rights name. The resolver
refuses it (`401 pat_scope_forbidden`) as soon as its run is no longer
`running` or belongs to another app, checked against `data_app_job_runs` on
every request, and it stops working when the app's identity changes. The
web container's runtime token carries no `scopes` and is checked as before.
Audit rows of the `/api/own-groups` writes (`user_group.*`) and of `PUT
/api/service-problems` (`service_problem.report`) made with a job run token
carry `data_app_slug` and `job_run_id`.

Job rights belong to the account, not to one app: two apps bound to the same
service account get the same job rights. Keeping them apart, with one account
per app, is the admin's job.

---

### Hosted apps bound to a service account

Behind the rollout switch `data_app_service_identity`, a hosted App's
`data_identity` can be `service_account:<id>` (a Service app). Only an admin
sets it, with `PATCH /api/data-apps/{slug}` `data_identity:
service_account:<id or slug>` (`agnes app set-identity`, MCP
`data_app_set_data_identity`, the app's page), and only an admin moves the
App back to `owner` or `viewer`; anyone else gets `403
data_identity_admin_only`. Binding also passes the protected-account guard,
like minting a token for the account does.

The App's runtime token (`scope: data-app:<slug>`, `surface="stack"`) and
its container's git credential are then minted for the account, not the
owner, so the App reads with the account's grants. The resolver accepts a
`data-app:<slug>` token only when its holder is the App's current runtime
principal (the bound account, otherwise the owner), so the owner's previous
token stops at once. The tables and files routes accept the bound App's own
token as the App; every other route judges it as the account. The account
may clone the App's repository.

Binding, unbinding and deleting the App revoke the App's runtime and git
tokens; deactivating the account (on its service account page or as a user)
revokes the tokens of every App bound to it, and a redeploy then answers
`409 service_account_unavailable`. Reactivating does not re-mint: a redeploy
or the daily credential renewal does. Transferring a bound App to another owner keeps
it running with its tokens (its runtime identity does not change); its
drafts, which read as the owner, are stopped as before. A draft of a bound App reads as its
owner. Adding a Collaborator to a bound App needs
`confirm_owner_data_access`; the broad-share confirmation stays for
owner-mode Apps only, because the admin's bind is that consent. The App does
not count as owned by the account, so the account reads the App's own tables
only through a data package that holds them. Audited as
`data_app.identity_bound` and `data_app.identity_unbound`.

## Bootstrapping the first admin

`SEED_ADMIN_EMAIL` (env var, set by the infra Terraform module) points at the operator's email. The app startup hook in `app/main.py`:

1. Creates a `users` row for that email if missing (with `password_hash` from `SEED_ADMIN_PASSWORD` if provided).
2. Adds an Admin-group membership with `source='system_seed'`.

The hook is idempotent — re-running deploy does not duplicate or revoke. To add additional initial admins post-deploy, log in as the seed admin and use `/admin/access` or `agnes admin group add-member Admin <email>`. With [super admin mode](#super-admin-mode) on, the seed admin is the operator's choice: list the email in `access.super_admins`, and only a super admin adds further admins or super admins. `POST /auth/bootstrap` on a fresh instance with no human admin yet makes the first user an admin and a super admin (`source='system_seed'`), so an instance with the mode on is never left without one.

---

## Migration from v9–v12 (schema v13 cutover)

The v12→v13 migration is a single-step hard cutover. The Python helper `_v12_to_v13_finalize` runs after the new tables are created and:

1. Seeds Admin/Everyone in `user_groups` (idempotent).
2. Backfills `user_group_members` from `users.groups` JSON with `source='google_sync'`.
3. Promotes every `core.admin` user-role grant to Admin-group membership with `source='system_seed'`.
4. Adds Everyone-group membership for every existing user.
5. Translates `plugin_access` rows to `resource_grants` of type `marketplace_plugin`, resource_id `<marketplace>/<plugin>`.
6. Drops `plugin_access`, `user_role_grants`, `group_mappings`, `internal_roles` (FK-correct order).
7. Drops the `users.groups` JSON column. The legacy `users.role` column is kept NULL'd as an artifact (DuckDB historical FK constraints sometimes block DROP COLUMN; the field carries no semantic meaning post-v13).

No dual-write window. Either the schema is on v12 (old code) or v13 (new code).

---

## Schema v49 — `requirement` enum + new resource types

Schema v49 (unified Browse + My Stack for Data Packages and Memory):

- `resource_grants` gains a `requirement VARCHAR DEFAULT 'available'` column. Enum: `'available'` | `'required'`. Applies to `data_package`, `memory_domain`, and `memory_item` grants. Per-group decision: same resource can be Required for Sales but Available for Engineering without duplicating the resource itself.
- New resource types in `app.resource_types.ResourceType`:
  - `DATA_PACKAGE` — admin-curated bundle of tables (`data_packages` table; M:N to `table_registry` via `data_package_tables`). At v49 the effective `TABLE` set for a user was `(direct TABLE grants) ∪ (tables in DATA_PACKAGE grants the user has)`. This was later hardened: analyst table visibility now flows through Data Packages **only** (`src/rbac.py::can_access_table` / `get_accessible_tables`) — a direct `TABLE` grant no longer contributes to it at all. See [Table grants: the agent-scope ceiling](#table-grants-the-agent-scope-ceiling) for what a direct `TABLE` grant is still for.
  - `MEMORY_ITEM` — a per-group grant on a single memory item (since M7 part B, #3838, it references `memory_items`; its picker lists the active items). It was introduced as the per-group override of the legacy `knowledge_items.is_required` flag; that flag and the store are gone, and corporate memory delivery (`src/corporate_memory/delivery.py`) does not read `MEMORY_ITEM` grants — an item reaches a person through its audience and its memory domains only.
- `MEMORY_DOMAIN` grants migrated from slug strings to `memory_domains.id` references. Orphan grants (pointing at non-existent domains) preserved for admin cleanup.
- Marketplace plugins: v49 originally left them out (`marketplace_plugins.is_system` was the only mandatory path), but the tier now applies to `marketplace_plugin` grants too — `resolve_user_marketplace` serves `granted ∩ (subscribed ∪ required)`, so a required grant puts the plugin in every group member's served set without a subscription row (unsubscribe/uninstall return 409). There is no longer a second mandatory path: `marketplace_plugins.is_system` was the *global* (all-users) flag beside this *group-scoped* tier, and since `0098` "all users" is the same tier at `scope='everyone'`. The column survives, dead and unread, until the contract half of the expand/contract pair drops it in a later release.

**Memory domain curation** (`memory_domain_curation`, one grant per domain id): lets a group decide corporate-memory proposals and retire items in that domain without being an admin (rebuild spec §5.5, decision 3). It also exposes content: the holder reads every proposal and item that touches the domain, including other users' verbatim conversation quotes and their user and thread ids in proposal evidence, and items whose audience is a group the holder is not in — grant it only to people trusted with that. A curator rejects a proposal only when every domain on it is one they curate, and approves it only when they also curate every domain an edit sets and every current domain of each item the approval changes or retires; a proposal or item with no domain is admins-only. It is one of the withheld types (`SCOPE_WITHHELD_TYPES`) — it cannot be granted to everyone, only to a group.

**Decision rights** (`decision_domain`, one grant per memory domain id): lets a group record, confirm, supersede and retire company decisions in that domain without being an admin. Curating a domain does not grant it, and with no grant only admins decide. It is one of the withheld types (`SCOPE_WITHHELD_TYPES`) — it cannot be granted to everyone, only to a group.

Effective Required = OR across grants. Any grant with `requirement='required'` wins for the user.

**Stack membership modes** (`features.stack_auto_membership`, spec `docs/superpowers/specs/2026-08-07-default-chrome-ux-parity.md`): for `data_package`/`memory_domain` grants, `StackResolver` resolves in one of two modes. Auto-membership has been the **default since Wave 0 (2026-08)** — the `redesign` experience preset, now the only one, implies `stack_auto_membership: true`; classic remains a fully-supported explicit opt-out (`features.stack_auto_membership: false` or `AGNES_STACK_AUTO_MEMBERSHIP=0`), and an explicit `false` always wins over the default.

- **Auto-membership — the default** (since Wave 0): BOTH `required` and `available` grants are automatically in the user's stack — no subscription needed for visibility or server-side query authorization. `user_stack_subscriptions` keeps its schema but is reinterpreted: a row means "keep a local copy" (`agnes pull` downloads it), not "is in the stack". The `required → available` downgrade needs no fan-out — the resource stays in every granted user's stack, only the "always downloaded" guarantee relaxes to "downloaded once subscribed".
- **Classic — explicit opt-out** (the original v49 "subscribe to add" model): effective stack = `required ∪ (subscribed ∩ available)`. A `user_stack_subscriptions` row means "is in the stack", and every member is downloaded by `agnes pull`. A `required → available` downgrade on `PUT /api/admin/grants/{id}` eagerly fans out subscription rows to the group's members (idempotent `subscribe_group_members`) so nobody silently loses the resource. **Symptom of running classic without realizing it:** a group member holding an `available` data-package grant gets 403 `table_not_in_stack` on the package's tables until they subscribe — check the flag (env, `instance.yaml`, or the `/admin/server-config` overlay) before suspecting a grant bug.

**What reaches an analyst's `agnes pull`.** Auto-sync flows through data packages only; a per-table `resource_grants` row never puts a table in an analyst's manifest. To distribute a table, an admin adds it (`query_mode` `local` or `materialized`) to a data package and grants the package to one of the analyst's groups; the mode above then decides whether it is downloaded immediately or once subscribed. There is no per-user sync configuration.

The flag flips behavior instantly; rows are interpreted, never rewritten. `marketplace_plugin` grants are mode-independent: they resolve via `resolve_user_marketplace` (`granted ∩ (subscribed ∪ required)`) off the separate opt-out `user_plugin_optouts` table, so a `required → available` downgrade there always eagerly fans out to keep every group member's served set from silently shrinking.

## Schema v14 — FK constraints

The v13→v14 migration adds DuckDB foreign-key constraints to `user_group_members` and `resource_grants`:

- `user_group_members.group_id` → `user_groups.id` (ON DELETE CASCADE)
- `resource_grants.group_id` → `user_groups.id` (ON DELETE CASCADE)

This prevents orphaned member/grant rows pointing at a deleted group. The migration uses RENAME → CREATE-with-FK → INSERT → DROP, wrapped in `BEGIN TRANSACTION` so a partial failure rolls back without leaving the DB at a half-applied schema.

No semantic changes — v14 is backward compatible with v13 application code.


### Access-policy writer allowances

A service account's **Access policy tables** are a separate, Postgres-only
administrative authority, not data-package or group grants. Each table has one
allowed writer account; its jobs additionally need `write:access-policies`.
The allowance must exist when the run is created. Revocation and policy writing
share a per-table lock; removing and re-adding authority cannot revive an older
run. Admins assign one writing job per table. The same job right admits only the
narrow `/api/access-policies/context` metadata read in addition to policy writes;
it adds no table data, schema or group-membership read authority.
