# Google Workspace Group Sync

This page covers how Google Workspace groups are stored and refreshed, and
the environment-variable setup. An admin can instead manage the Google source
live, with a service-account key held in the vault so the instance need not
run on Google Cloud: see [Google Workspace](auth-group-sources.md#google-workspace)
in [`auth-group-sources.md`](auth-group-sources.md), which also covers Okta and
Entra. That path is behind the `google_group_source` rollout switch, off by
default; with it off, everything on this page applies as written. With the
managed source turned on, the environment variables named below are ignored.

How Agnes pulls a user's Workspace group memberships at Google sign-in and
where they end up in the database.

## Flow at a glance

The OAuth callback in `app/auth/providers/google.py` calls
`app.auth.group_sync.fetch_user_groups(email)` and feeds the result into
`UserGroupMembersRepository.replace_google_sync_groups`, which DELETE+INSERTs
the user's `source='google_sync'` rows in `user_group_members`. Admin-added
rows (`source='admin'`) and seeded system rows (`source='system_seed'`) are
untouched.

```
Browser → /auth/google/callback
  → exchange code for ID token (email)
  → fetch_user_groups(email)        ← keyless DWD + Admin SDK groups.list
  → optional prefix filter + system-group mapping
  → ensure each group in user_groups
  → replace_google_sync_groups(...)  ← per-user DELETE+INSERT, source-scoped
  → set session cookie, redirect to /dashboard
```

A failed fetch (missing config, API 4xx/5xx, network outage) is told apart
from an empty answer and never changes the stored membership snapshot, so a
transient outage does not empty a user's groups. Whether the user is then
signed in is the [login gate](#filtering-and-storage)'s call: without
`AGNES_GOOGLE_GROUP_PREFIX` they are; with it, only an existing account whose
snapshot still holds a group under the prefix is.

## How `fetch_user_groups` authenticates to Google

The function in `app/auth/group_sync.py` uses **keyless Domain-Wide
Delegation**: the VM service account signs the impersonation JWT through
the IAM `signJwt` API (no private key on disk anywhere), then exchanges
that JWT for a short-lived OAuth token scoped to
`admin.directory.group.readonly`. The Admin SDK
`groups.list?userKey=<email>` endpoint returns both static and dynamic
group memberships in one paginated call.

Two identities are involved:

- **The VM service account** (auto-detected from the GCE metadata server)
  is the issuer of the JWT. Its IAM unique ID must be allowlisted via DWD.
- **The impersonated subject** (`GOOGLE_ADMIN_SDK_SUBJECT` env var) is a
  real Workspace user with directory read privileges. The Admin SDK call
  is authorized as if that admin made it.

## Filtering and storage

What the OAuth callback does with the list returned by `fetch_user_groups`:

1. **Prefix filter.** If `AGNES_GOOGLE_GROUP_PREFIX` is set (e.g.
   `grp_acme_`), only emails whose local part starts with the prefix
   survive into Agnes; the rest are discarded. If unset, every fetched
   group is mirrored (legacy behavior).
2. **System-group mapping.** One optional env var routes a specific
   Workspace email into a seeded system row instead of creating a fresh
   `user_groups` entry:
   - `AGNES_GROUP_ADMIN_EMAIL` — when set, membership in the matching
     Workspace group adds the user to the seeded `Admin` row.

   This lets operators have a Workspace group like
   `grp_acme_admin@example.com` show up in Agnes as the canonical
   `Admin` system group (with the same `is_system=TRUE` semantics, the
   same membership-table id) — no parallel "near-Admin" row.

   `AGNES_GROUP_EVERYONE_EMAIL` did the same for `Everyone` and is
   **retired** (migration `0098`) — see [Everyone membership](#everyone-membership-single-mode-since-migration-0098)
   below for why, and for what an upgrade does to an instance that has it
   set. `Admin` keeps its mapping because it is a capability, not an
   audience: narrowing it to a Workspace group takes nothing away from
   anybody.
3. **Login gate.** If `AGNES_GOOGLE_GROUP_PREFIX` is set, signing in needs
   a group under the prefix, and the check runs before an account is
   created — a refused first sign-in leaves no account behind:
   - Google answers with at least one group under the prefix → the user
     signs in.
   - Google answers with groups but none under the prefix, or with no
     groups at all → `/login?error=not_in_allowed_group`.
   - Google cannot be asked (an Admin SDK error, `GOOGLE_ADMIN_SDK_SUBJECT`
     unset, the service account not resolvable, the database clock
     unreadable) → an existing account that holds a `google_sync` membership
     in a group under the current prefix (or the `Admin` row, when
     `AGNES_GROUP_ADMIN_EMAIL` is under the prefix) and whose last applied
     sync is at most **7 days** old signs in on that snapshot, so an outage
     does not lock out confirmed members. A snapshot taken under an earlier
     prefix does not count. Anyone
     else gets `/login?error=group_check_unavailable`. On the DuckDB
     backend, which keeps no sync clock, the membership alone admits.

   While the prefix is set, the email magic link creates no new accounts
   (an existing account still signs in by link): the link cannot check
   group membership, and the prefix makes membership the condition for an
   account.
4. **Storage.** Surviving groups land in `user_group_members` with
   `source='google_sync'`. The underlying `user_groups` row's `name` is
   the **full Workspace email** (no separate `external_id` column — the
   email IS the canonical identifier), `created_by='system:google-sync'`.
   Admin UI strips the prefix and `@domain` for display
   ("grp_acme_finance@example.com" → "Finance" big + email subtitle
   small).
5. **Refresh semantics.** The previous Google-sync set is wholesale
   replaced (DELETE + INSERT for `source='google_sync'` rows) so a removed
   Workspace membership disappears on the next sync. Admin-added
   memberships (`source='admin'`) are preserved — Google sync only touches
   its own rows. A sync runs:

   - on every Google sign-in;
   - **in the background, on any authenticated request** of a human Google
     user — web session, PAT, CLI or MCP — once the user's last sync attempt
     is older than **15 minutes** (Postgres app-state only). The request is
     not slowed: it proceeds on the current snapshot and the *next* request
     sees the refreshed groups. So additions **and removals** made in
     Workspace take effect within 15 minutes of the user's next request,
     without a new sign-in. The clock is the Postgres table
     `google_group_sync_state` (`attempted_at` on every attempt, `synced_at`
     when it applied), shared by all replicas: one conditional upsert claims
     the user, so replicas never call Google twice for the same user in the
     window. Every write — sign-in, refresh, self-heal, background —
     records when its Admin SDK fetch started (database clock; no clock,
     no write) and is refused if a snapshot fetched later is already applied, so a slow,
     older answer can never overwrite a newer one (last *fetch* wins, not
     last write). Nothing is held across the Admin SDK call. Skipped for service/system accounts, agent credentials, and
     accounts whose groups do not come from Google: an account counts as a
     Google account once it signed in with Google, once a Google sync has
     applied to it, or while it holds a `google_sync` membership. Merely
     calling `POST /auth/refresh-groups` does not enrol an account. A sync that changes memberships writes an
     `auth.refresh_groups` audit row with `trigger: freshness` and the
     `added` / `removed` group names; a no-op sync writes none. If Google
     answers with groups but none match `AGNES_GOOGLE_GROUP_PREFIX` — the
     user left every allowed group — this path **drops** the user's
     `google_sync` memberships (sign-in would refuse the same user; a live
     session or PAT must not keep the last removed group's grants). An empty
     or failed fetch never does, so one bad answer from Google cannot strip
     every active session; the snapshot is kept, and a sign-in in the same
     state is decided by the login gate above;
   - on an access **denial** (`require_resource_access` and friends), which
     resyncs synchronously and re-checks — at most once a minute per user,
     and not at all when the background path *successfully* synced the user
     within that minute (same clock; an attempt still in flight or one that
     failed does not count, so a pending grant is not denied). Like the
     background path it only syncs active human accounts whose groups come
     from Google, so a password or other-IdP account never picks up the
     Workspace groups of the same email;
   - on demand via `POST /auth/refresh-groups` (CLI: `agnes auth
     refresh-groups`).

   All of them run through `app.auth.group_sync.apply_user_groups`, so policy
   stays single-sourced, and all fail soft: an Admin SDK error (or an empty
   result) keeps the previous membership snapshot and is never read as "the
   user left every group". A failed attempt still stamps the clock, so a
   persistent Admin SDK problem costs **at most one Directory call per active
   user per 15 minutes** — for 1 000 active users that is ≤ 4 000 calls an
   hour at worst, in practice far fewer since only users making requests are
   synced. On the frozen DuckDB app-state backend there is no clock: the
   background path is a no-op and only sign-in, the denial self-heal and the
   explicit refresh apply.

**Read-only admin UI on Google-managed rows.** The admin UI hides the
Edit / Delete affordances on rows owned by Google sync
(`created_by='system:google-sync'`) and on the seeded `Admin` / `Everyone`
rows when their email-mapping env var is set. The REST API enforces the
same rule: PATCH / DELETE / add-member / remove-member return
`409 google_managed_readonly` for these rows. To add or remove members,
an operator changes Workspace membership at admin.google.com; Agnes picks it
up within 15 minutes of the user's next request (or at their next sign-in on
a DuckDB-backed instance).

**Everyone membership: single-mode since migration `0098`.** Every new user
is auto-granted `Everyone` at creation time (`source='system_seed'`), across
all creation paths (Google OAuth first sign-in, `POST /auth/bootstrap`, admin
`POST /api/users`, marketplace import stubs). The grant happens once, at
creation — it is **not** re-asserted at login or on boot. Schema v86
backfills users created before this behavior existed.

**`AGNES_GROUP_EVERYONE_EMAIL` is retired and inert.** It used to mirror the
seeded `Everyone` row from a Workspace group, which meant "everyone" named a
SUBSET of the accounts on such an instance — while
`marketplace_plugins.is_system` meant all of them, so the two disagreed about
who "everyone" was. That is the ambiguity the `scope` model removes.

Migration `0098` converts it: an instance with the variable set gets an
ordinary group **named after the Workspace email**, holding the same members
with their `source` preserved (so this sync keeps writing them) and holding
the grants that were written against the pseudo-group. Nobody gains or loses
access. Afterwards the address takes the ordinary path above — a group whose
`name` IS the email, `created_by='system:google-sync'` — and the seeded
`Everyone` row goes back to meaning every account, reporting
`origin='system'` with `mapped_email: null` on `GET /api/admin/groups`.

Leaving the variable set does nothing; nothing reads it at runtime. It is
safe to remove from the environment at any point after upgrading.

**MCP sources shared with Everyone (migration `0546`).** MCP Member Access
and the default share of a new MCP source write the source's grant on the
`Everyone` group with `scope='everyone'`, so it reaches every person, not the
group's members. Their tool grants stay rows on the `Everyone` group in
`tool_grants`, which has no scope column; a tool grant on that group reaches
every person too, and every tool read still requires the source itself to be
visible. Migration `0546` converts the MCP source grants written on the group
before this, without the `0098` step 3 guard: every surface that wrote or
shows them called the audience Everyone. Grants of a Purchased Access source
are left alone, and the migration log counts them.

`AGNES_GROUP_ADMIN_EMAIL` is **unaffected** and still maps the seeded `Admin`
row: `Admin` is a capability, not an audience, so mapping it narrows nothing.

One irreversibility to know about: the conversion is one-way. A downgrade
restores the columns `0098` dropped but cannot tell which of the converted
group's members were originally the seeded row's.

The `user_group_members` table is the single source of truth for group
memberships, used by:

- RBAC authorization (`app/auth/access.py`) — `require_resource_access`
  checks group grants
- Admin UI (`/admin/access`) — member lists, grant counts
- CLI (`agnes admin group members`) — group membership queries
- Marketplace filtering (`src/marketplace_filter.py`) — plugin access
  based on group grants

## Managed source and deleted users

With the `google_group_source` switch on and the managed source turned on,
settings come from `group_sources.google` in `instance.yaml` instead of the
variables below, and a person Google reports as deleted (`404` on the group
listing) loses their `google_sync` memberships at the next refresh instead of
keeping them. The login gate above is the same in both modes: it reads
`group_sources.google.group_prefix` and `admin_group` instead of
`AGNES_GOOGLE_GROUP_PREFIX` and `AGNES_GROUP_ADMIN_EMAIL`, refuses an empty
answer and an unreachable Google exactly as described, and a `404` counts as
no groups. Turning the managed source off removes every `google_sync`
membership, and the prefix sign-in gate no longer applies. See
[`auth-group-sources.md`](auth-group-sources.md#google-workspace).

## GCP setup (one-off, per deployment)

1. **Enable Admin SDK API** on the project:
   ```
   APIs & Services → Library → "Admin SDK API" → Enable
   ```
2. **IAM binding on the VM SA** — grant the SA `roles/iam.serviceAccountTokenCreator`
   on itself, so it can call `IAMCredentials.signJwt`:
   ```bash
   gcloud iam service-accounts add-iam-policy-binding <sa-email> \
     --member="serviceAccount:<sa-email>" \
     --role="roles/iam.serviceAccountTokenCreator" \
     --project=<project-id>
   ```
3. **Domain-Wide Delegation** in `admin.google.com`:
   ```
   Security → API controls → Domain-wide Delegation → Add new
   Client ID:   <SA's numeric Unique ID, e.g. 103511645014740068359>
   OAuth scope: https://www.googleapis.com/auth/admin.directory.group.readonly
   ```
   The Unique ID is the field `uniqueId` returned by
   `gcloud iam service-accounts describe <sa-email>`.

This setup is per Workspace tenant. A Workspace super admin must grant
the DWD entry; project-level GCP IAM cannot do it.

## Required env on the VM

```env
GOOGLE_ADMIN_SDK_SUBJECT=admin@your-domain.com
```

The Workspace admin email the SA impersonates. **Without this, the function
fails soft and returns `[]`** — group sync is silently disabled. The admin
must already have directory read privileges in `admin.google.com`; a regular
user with no admin role will produce a `403 Not Authorized` from the Admin
SDK even with DWD in place.

## Optional env

```env
AGNES_GOOGLE_GROUP_PREFIX=grp_acme_
AGNES_GROUP_ADMIN_EMAIL=grp_acme_admin@example.com
GOOGLE_ADMIN_SDK_SA_EMAIL=explicit-sa@project.iam.gserviceaccount.com
```

- `AGNES_GOOGLE_GROUP_PREFIX` / `AGNES_GROUP_ADMIN_EMAIL` — see
  [Filtering and storage](#filtering-and-storage). Empty / unset = legacy
  "mirror all groups, no gate, no system mapping".
- `AGNES_GROUP_EVERYONE_EMAIL` is retired and inert — nothing reads it.
  Safe to delete from the environment once the instance has run `0098`.
- `GOOGLE_ADMIN_SDK_SA_EMAIL` — when unset, the SA email is auto-detected
  from the GCE metadata server. Set this only when running off-VM (CI /
  local dev with explicit ADC) or when impersonating a different SA than
  the one the VM is attached to. The environment path is keyless only; to
  run off Google Cloud with a key, use the managed source.

## Local dev / CI mock

```env
GOOGLE_ADMIN_SDK_MOCK_GROUPS=engineers@example.com,admins@example.com
```

When set, all Google calls in `fetch_user_groups` are bypassed and the
function returns the parsed list verbatim. Empty value (`""`) returns
`[]`. Unset → real keyless-DWD path. The mock is honoured regardless of
`LOCAL_DEV_MODE` so integration tests can exercise the full callback path
with deterministic group lists.

A separate mechanism, `LOCAL_DEV_GROUPS`, is used when `LOCAL_DEV_MODE=1`
bypasses the OAuth flow entirely (so `fetch_user_groups` is never called).
`get_current_user` in `app/auth/dependencies.py` reads that JSON array and
writes it directly into `user_group_members`:

```bash
export LOCAL_DEV_GROUPS='[{"id":"engineers@example.com","name":"Engineering"},{"id":"admins@example.com","name":"Admins"}]'
```

`docker-compose.local-dev.yml` carries a commented example at the right
escape level for Compose YAML. **Never set this in production** — the
variable is only honoured when `LOCAL_DEV_MODE=1`.

## Verifying the setup

After Terraform apply + subject seeded into `.env`, on the VM:

```bash
sudo docker exec agnes-app-1 python -c "
from app.auth.group_sync import fetch_user_groups
print(fetch_user_groups('user@your-domain.com'))
"
```

Expected: a Python list of group emails. `[]` means either the user has no
groups or the function fail-softed — check `docker logs agnes-app-1 | grep
"group sync\|group fetch\|Admin SDK"` for the actual reason.

Common failure modes:

- `... GOOGLE_ADMIN_SDK_SUBJECT not set; skipping group fetch` — env var
  missing.
- `... Admin SDK init failed: ...` — DWD entry missing or wrong client ID,
  Admin SDK API disabled, or `tokenCreator` IAM binding missing.
- `... Group fetch failed for X: HttpError 403 Not Authorized to access
  this resource/api` — the impersonated subject does not have directory
  read privileges in Workspace.

## Custom (admin-managed) groups

Admins can still create / rename / delete groups manually via
`/admin/access`. Two caveats vs. the prefix-mapped flow:

- A renamed group's primary key (`id`) stays put, but DuckDB's UNIQUE
  constraint on `name` combined with the FK from
  `user_group_members.group_id` makes renaming a populated group awkward
  — the operator must clear members + grants first, rename, then re-add.
  Documented limitation; the same constraint blocks the prefix-mapping
  design from using `external_id` so the email is the name.
- System groups (`Admin`, `Everyone`) refuse renames at the repository
  level regardless of `created_by` — those names are referenced from
  code (`app.auth.access`, marketplace filter, the email-mapping check)
  and must not move.

## Why not the simpler approaches

Earlier iterations tried two simpler paths that did not work in every
deployment:

- **User OAuth token + Cloud Identity API + `groups.security` label**.
  Worked at one tenant where every group carried the `security` label, but
  returned `403 Error 4013` at another where group label coverage differs.
  Tenant-dependent, so dropped from the codebase.
- **VM SA + Cloud Identity `searchTransitiveGroups` with admin role**.
  Requires assigning a Workspace admin role to the SA, which several
  Workspace tenants block for cross-tenant service accounts (`prj-*` SAs
  living under a different Cloud Organization than the Workspace customer
  ID). DWD is the documented way around that.

Keyless DWD is the path that works regardless of tenant configuration and
keeps zero key material on the host.
