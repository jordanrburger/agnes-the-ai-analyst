# Marketplace internals

How Agnes ingests admin-registered Claude Code marketplaces and re-serves a
single aggregated, RBAC-filtered marketplace back to user instances. CLAUDE.md
carries a one-paragraph summary; this doc is the reference.

For the *content-authoring* side (cover photos, demo videos, doc links via
`marketplace-metadata.json`), see [`curated-marketplace-format.md`](curated-marketplace-format.md).

## Marketplace repositories (ingestion)

Admin-managed git repos cloned nightly to `${DATA_DIR}/marketplaces/<slug>/` so
FastAPI can read their contents from disk.

- Register via `/admin/marketplaces` (admin UI) or `POST /api/marketplaces`.
- Scheduler enqueues a `marketplaces-sync` job (`POST /api/jobs`, authed via
  `SCHEDULER_API_TOKEN`) at `daily 03:00` UTC; a worker process runs it
  (`app/worker/kinds.py` → `src.marketplace.sync_marketplaces`, the same body
  behind the admin-only `POST /api/marketplaces/sync-all`). Routing through
  HTTP keeps the app the sole writer to `system.duckdb` — the previous
  in-process call from the scheduler container raced the app's long-lived DB
  handle and 500-ed on `Could not set lock on file`.
- Manual re-sync from the UI ("Sync now") hits `POST /api/marketplaces/{id}/sync`.
- PATs for private repos persist through the shared `persist_overlay_token`
  helper (`app/secrets.py`), whose backend depends on `$AGNES_VAULT_KEY` —
  the registry stores only the env-var name (`token_env`), never the secret,
  in every case:
  - **key present and a valid Fernet key** (production): Fernet-encrypted into
    the `system_secrets` table, namespaced `env_overlay/<name>`, and an
    `env-overlay-changed` event tells the other processes to re-read it.
  - **key absent** (deliberately keyless / single-process): the legacy path —
    `${DATA_DIR}/state/.env_overlay` (chmod 600) as
    `AGNES_MARKETPLACE_<SLUG>_TOKEN`.
  - **key set but malformed**: the write is refused with
    `VaultKeyInvalidError` rather than silently falling back to that plaintext
    file.
- **Any git host, not just GitHub.** The token is handed to git through a
  per-invocation credential helper reading `$AGNES_TOKEN` / `$AGNES_USERNAME`
  from the subprocess environment — never argv, never `.git/config`. The Basic
  auth *username* defaults to GitHub's `x-access-token`; a host that requires
  its own takes it from the registered URL's userinfo, which Agnes strips
  before git sees the URL:

  | Host / credential | Register as |
  |---|---|
  | GitHub PAT or App installation token | `https://github.com/org/repo.git` |
  | Bitbucket Cloud repository/project/workspace access token | `https://x-token-auth@bitbucket.org/ws/repo.git` |
  | Bitbucket Cloud app password | `https://<account>@bitbucket.org/ws/repo.git` |
  | Bitbucket Cloud API token | `https://<account-email>@bitbucket.org/ws/repo.git` |
  | GitLab project/group access token | `https://oauth2@gitlab.com/group/repo.git` |

  A *password* in the URL is refused with a 400 (`POST`/`PATCH` alike) — the URL
  is persisted verbatim into `marketplace_registry.url`, the audit log and the
  admin table, so the token belongs in the access-token field. Putting the
  username in the URL is not merely a convenience: git lets a credential helper
  override a URL-supplied username, so the URL alone would not reach git.
- Registry lives in DuckDB table `marketplace_registry`.
- **Token expiry.** An admin records when the credential expires
  (`token_expires_at`, set with the token on `POST`/`PATCH /api/marketplaces`,
  in the admin page's token form, or `agnes admin marketplace set-token <slug>
  --expires-at YYYY-MM-DD`). The listing returns it beside `token_set_by` /
  `token_set_at` as `token_expires_at`, `token_expires_in_days` and
  `token_expiry_status` (`ok` / `expiring` / `expired`; `expiring` means within
  seven days). A date without a time counts from the start of that day in UTC,
  so the warning errs early rather than late. The admin table and `agnes admin marketplace list` show the
  countdown, every sync logs a warning while the token is expiring or expired
  (`token_warning` on a single sync, `warnings` on a bulk sync), and a sync the
  host rejects for its credential is recorded as `credential rejected: check the
  marketplace token (set by X on Y, expires Z)` instead of the bare git error.
  The expiry is stored on the Postgres app-state backend only; an instance
  still on the frozen DuckDB backend answers a typed `501` to a write that
  carries one and shows no expiry. Never a secret: the token itself stays in
  the vault.
- A marketplace can be pinned to a fixed **tag name or full 40-char commit
  SHA** via `ref` (mutually exclusive with `branch` — 400 if both are set).
  Once set, nightly and manual syncs stay at that exact ref even when
  upstream's default branch moves; bump the pin by editing the field.
  A SHA pin that isn't reachable (mismatch/typo) fails the sync and leaves
  the previous checkout serving, same as any other sync failure.
- After each successful sync, `src/marketplace.py` parses
  `.claude-plugin/marketplace.json` from the cloned repo and caches the plugin
  list in `marketplace_plugins` (keyed by `(marketplace_id, plugin_name)`).
- `src/marketplace.py` handles clone/fetch/reset with token redaction in any
  surfaced error message.

### Reading the manifest from a subfolder

A repository can ship more than one manifest: its own
`.claude-plugin/marketplace.json` at the root for Claude Code, plus a second
one in a folder written for Agnes. Set `manifest_dir` on the marketplace to
that folder (`POST`/`PATCH /api/marketplaces` with `"manifest_dir": "agnes"`,
or `agnes admin marketplace set-manifest-dir <slug> agnes`), and every sync
reads `<manifest_dir>/.claude-plugin/marketplace.json` instead of the root
one. An empty string, or `--clear`, goes back to the root.

- **Sources resolve from that folder, as Claude Code resolves them.** The
  folder that holds `.claude-plugin/` is the marketplace root, so with
  `manifest_dir: agnes` a source of `"./plugin"` is `agnes/plugin` in the
  repository, never `plugin` at its root. To serve a plugin directory that
  doubles as its own marketplace, put the manifest at
  `<plugin>/.claude-plugin/marketplace.json` with `"source": "./"` and set
  `manifest_dir` to `<plugin>`. Agnes stores each source rebased onto the
  repository root, so the plugin's row shows `./agnes/plugin`.
- **Pin it.** Pair `manifest_dir` with a `ref` tag, so the folder Agnes reads
  is the one that tag shipped and a change on the default branch never reaches
  users unreviewed.
- **The folder is checked twice.** The API refuses a value that is absolute,
  holds `..`, or has a part starting with `.` (`400`). The sync refuses a
  folder or a manifest that resolves outside the repository through a symlink,
  and a folder with no manifest at the pinned commit; it records the sync
  error and puts the previous checkout back, so it keeps serving.
- `.claude-plugin/marketplace-metadata.json`, the Agnes-only covers and doc
  links, is still read from the repository root, and so is the vendored
  `plugins/<name>` copy Agnes serves for an entry whose source is external.
- Behind the `marketplace_manifest_dir` rollout switch, off by default
  ([`feature-flags.md`](feature-flags.md)): while it is off the API refuses a
  non-empty value, a marketplace whose plugins were last synced from a folder
  (`synced_manifest_dir`) serves none of them, and every sync reads the root
  manifest, after which its plugins are served again. Stored on the Postgres app-state backend only; the frozen DuckDB
  backend answers a typed `501`.

### Durable credentials

A marketplace sync runs under whatever credential the admin pasted, and a
personal token dies with its owner's leave, their departure or its own expiry
date: the sync then fails nightly until someone notices. Set the credential
up once so that it is not tied to a person:

- **Owned by a shared or bot account**, never a person's account: a machine
  user, a service account or a team-owned bot that the organization controls,
  with read access to the one marketplace repository and nothing else.
- **Scoped to the one repository, read-only.** The sync only clones and
  fetches; a write-capable or organization-wide credential is a liability
  with no benefit.
- **The longest expiry the host's policy allows, and recorded in Agnes.**
  Agnes does not rotate credentials; it warns seven days before the recorded
  expiry and names the rejected credential when a sync fails. Whoever sets
  the token records its expiry in the same form (`token_expires_at`).

Per host:

| Host | Recommended credential |
|---|---|
| GitHub | A **fine-grained personal access token** on the bot account, *Repository access* limited to the marketplace repository, permission *Contents: Read-only* (and *Metadata: Read-only*, which GitHub adds on its own). A fine-grained token may be created with **no expiration**, but an organization's token-lifetime policy caps it (GitHub's default policy for organizations is **366 days**); pick the longest the policy allows and record it. A GitHub App installation token is an alternative only when the operator already runs the rotation it needs — installation tokens live one hour, and Agnes does not refresh them. |
| Bitbucket Cloud | A **repository access token** (read on the one repository) registered with `https://x-token-auth@bitbucket.org/ws/repo.git`; workspace and project access tokens are the wider-scoped siblings. Bitbucket access tokens have a fixed expiry chosen at creation; record it. |
| GitLab | A **project access token** with the `read_repository` scope and the *Reporter* role, registered with `https://oauth2@gitlab.com/group/repo.git`; GitLab requires an expiry on new tokens (at most one year by default), so record it. |

When the token changes hands or hosts, revoke the previous credential after
the first green sync with the new one; `agnes admin marketplace list` shows
the state of the current token for every marketplace.

## Claude Code marketplace endpoint (re-serving)

Agnes serves a single aggregated Claude Code marketplace over two channels, both
gated by PAT auth and filtered per caller:

- `GET /marketplace.zip` — deterministic ZIP download with `ETag` /
  `If-None-Match` (304 when content unchanged). Consumed by a client-side
  SessionStart hook.
- `GET /marketplace.git/*` — git smart-HTTP, served by the real `git
  http-backend` CLI run as a CGI subprocess (dulwich only builds the on-disk
  bare repo; see `app/marketplace_server/git_router.py`). Registered in
  Claude Code once, then Claude Code owns the clone/fetch cycle.

**Auth:** ZIP uses `Authorization: Bearer <PAT>`. Git uses HTTP Basic where the
password field carries the PAT (`https://x:<PAT>@host/marketplace.git/`) — git
CLI does not speak Bearer.

**Content:** filtered via `src.marketplace_filter.resolve_allowed_plugins` which
joins `resource_grants ↔ marketplace_plugins` (matching
`mp.marketplace_id || '/' || mp.name = rg.resource_id`) scoped to the caller's
`user_group_members`. Admin is treated as a regular group here — no god-mode
shortcut for the marketplace feed, so admins curate their own view by granting
plugins to the Admin group (or any group they belong to).

A grant is eligibility, not inclusion: the served set is
`granted ∩ (subscribed ∪ required)`. Users subscribe per-plugin on
`/marketplace`; grants held at `requirement='required'` are always-in-stack
for the granted groups' members (no subscription row needed, unsubscribe
returns 409) — the same tier semantics the StackResolver applies to data
packages. With `features.everyone_plugins_automatic` on (a rollout switch, off by
default), a grant that reaches everyone counts as automatic at any tier, so the
agents of every account get the plugin without *Agents use it* in the Library;
a grant to any narrower group keeps the opt-in. The former global `marketplace_plugins.is_system` flag was retired
in migration `0098_everyone_becomes_a_scope` — an instance-wide mandatory plugin is now a
`requirement='required'` grant at `scope='everyone'`; the column survives only
as a legacy read for the DuckDB-side reconcile.

Installing a curated plugin checks the same set the served feed delivers
(`served_plugin_keys`, the grant plus the instance switch and local-directory
checks `resolve_allowed_plugins` applies), so an admin's god-mode no longer lets
them subscribe to a plugin the feed would never serve:
`POST /api/marketplace/curated/{id}/{name}/install` and `agnes library add`
answer 409, "grant it to one of your groups first" when no grant reaches the
plugin, or a "not available on this server" message when it is granted but not
servable. The detail's `installed` / `installable` follow the same set. A subscription left
without a grant (made before the check, or whose grant was revoked) is listed in
`GET /api/my-stack` as `undelivered` with a reason (`no_grant`, or `unavailable`
when the plugin is disabled, removed or not synced), which `agnes my-stack
show` and `agnes refresh-marketplace` print. The `marketplace.git_fetch` audit
row records the `included` plugins and the `dropped` subscriptions.

**Two filtering layers — `admin_disabled` gates above RBAC.** Before the
grant/group join runs, a plugin an admin disables via the `/admin/marketplaces`
Details modal (`marketplace_plugins.admin_disabled = TRUE`) is removed
instance-wide for everyone, regardless of grants: it disappears from the served
feed, the browse page, every user's my-stack, the synthetic served marketplace,
the group Access tab's grant UI, the v2 `/skills` endpoint, and the Library
page. The per-plugin curated endpoints treat it as nonexistent — the detail
page, its inner skill/agent pages, served docs, and the install action all
answer 404, for admins too.

**One deliberate exception: the two cover-art paths** (`…/asset/{path}` and
`…/mirrored/{key}`) keep serving a disabled plugin's images. Both are
login-only with *no* per-plugin RBAC, because the content is curator-designed
marketing visuals carrying no PII, source or secrets — so any authenticated
caller could already fetch them without a grant, and a disable check would
hide nothing from anyone who could not already read it. It would, however, put
one serialized DuckDB round-trip per image back on a render-blocking path
those endpoints were explicitly stripped of DB work for (12-20 covers per
`/marketplace` grid render). A disabled plugin appears on no listing, so the
URL is reachable only by a caller who already knows it. Pinned by
`tests/test_admin_disabled_curated_surfaces.py`.

The only surface that still shows a disabled plugin in the UI is the Details
modal, where it can be re-enabled. The disabled state survives nightly sync and the built-in re-seed on
boot (the `replace_for_marketplace` upsert never resets `admin_disabled`), so a
disabled plugin stays disabled across restarts.

Because a disabled plugin is also hidden from the group Access tab's grant UI, its
existing `resource_grants` rows are preserved but not editable there while it is
disabled — they are inert (the plugin is filtered out of every served surface
regardless of grants) and are restored intact on re-enable. This is deliberate:
"disabled" means invisible everywhere except the re-enable control, not "grants
deleted". To retire a plugin permanently, tick **"Also revoke all group
grants"** in the disable dialog (or POST the disable endpoint with
`{"revoke_grants": true}`) — the grants are deleted in the same action and the
response reports the count as `revoked_grants`.

**A built-in plugin whose feature is off is hidden the same way, but not
from admins' controls.** `agent-wallet`, `artifact-publisher` and
`data-app-builder` belong to the `wallet`, `artifacts` and `data_apps` switches
(`_FEATURE_GATED_PLUGINS` in `src/marketplace_filter.py`). While its switch is
off, the plugin is neither served nor listed: the browse page and its category
counts, `agnes marketplace search` and MCP `marketplace_search`, the Library
and the admin person page's "What their Library shows", the v2 `/skills`
endpoint and knowledge search leave it out, and the per-plugin curated
endpoints (detail, inner skill/agent pages, `/doc/`, `POST …/install`) answer
404, and `agnes library show|add|remove` answer `not_found`; the two cover-art
paths (including mirrored docs under `…/mirrored/`) keep serving, and
`DELETE …/install` still drops a user's own subscription (or answers 409 for a
required plugin), as for a disabled plugin. The switch is read on every call, so the plugin is listed again as soon
as its feature is switched on, with its grants untouched. Unlike an admin
disable, the group Access tab's grant UI still lists it, so an admin can grant
it before switching the feature on.

The disable/enable pair is also scriptable: `agnes admin marketplace
disable-plugin <marketplace>/<plugin> [--revoke-grants]` and
`enable-plugin <marketplace>/<plugin>`, alongside `list` and `sync <slug>`
(admin PAT required; marketplace registration/deletion stay web-UI-only
because they carry a git token).

**Curator-side deprecation.** A plugin whose `marketplace-metadata.json`
section carries the literal boolean `"deprecated": true` (optionally with
single-line `deprecation_note` and `replacement` strings) is admin-disabled
automatically on every sync — one upstream commit retires the plugin on every
Agnes instance consuming the repo. The flag is one-way: removing it later never
auto-re-enables, and re-enabling a still-flagged plugin only lasts until the
next sync re-disables it. The admin Details modal shows a DEPRECATED pill with
the curator's note; grants are untouched (pair the flag with the retirement
checkbox above when they should go too). Plain Claude Code consumers of the
same repo ignore the metadata file entirely, so the field degrades gracefully
outside Agnes. See
[`docs/curated-marketplace-format.md`](curated-marketplace-format.md) for the
field reference.

On-disk layout in the served ZIP / git tree uses a slug-prefixed directory
(`plugins/<slug>-<plugin>/`) so two marketplaces shipping a same-named plugin
don't overwrite each other's files. The synth marketplace.json's `name` field,
however, is the plugin's authoritative name from its own
`.claude-plugin/plugin.json` (with a fallback to the upstream marketplace.json
`name`) — Claude Code's `/plugin` UI resolves a loaded plugin back to its
catalog entry by `plugin.json` name, so the catalog entry's `name` must match.
Same-named plugins from two upstream marketplaces therefore collide in the
catalog by design; admin RBAC (which grants survive the filter) decides which
one wins, identical to how Claude Code behaves when a user adds two upstream
marketplaces with overlapping plugin names directly. `/marketplace/info` exposes
both `name` and `prefixed_name` so operators can disambiguate.

**The served `plugin.json`.** Every channel (ZIP, git, Cowork) serves a
plugin's own `plugin.json` through `packager._sanitize_served_plugin_json` (the
Cowork packager through `reconcile_component_paths`), which forces `name` to
the catalog name and rewrites component keys into shapes `claude plugin
install` accepts: a `skills` or `commands` folder with no real file is dropped,
an `agents` folder becomes the list of `.md` files under it, a `hooks` folder
becomes its `hooks.json` (dropped when that is the standard `hooks/hooks.json`,
which Claude Code loads on its own), and any other entry that is not such a
file inside the plugin is dropped (`src/plugin_component_paths.py`). The Store
refuses a new bundle (upload or new version) whose `agents` or `hooks` would
need that rewrite (`plugin_manifest_agents_not_installable`,
`plugin_manifest_hooks_not_installable`); an access change or version restore
on an existing bundle is not refused for it, since serving repairs it.
A change to these rules bumps `SERVED_FORMAT_VERSION` so cached clients refetch.

**Where a plugin's files come from (`source`).** Each entry in the upstream
`.claude-plugin/marketplace.json` declares a `source`. Agnes serves files it has
on disk inside the clone, so it resolves the entry like this
(`src.marketplace_filter._contained_plugin_dir`):

| `source` | Files served from |
|---|---|
| absent / empty | `plugins/<name>/` (the conventional layout) |
| `"./"` | the clone root — the single-plugin-repo shape, where the plugin IS the repo |
| `"./any/sub/dir"` | that subdirectory of the clone |
| object, e.g. `{"source": "github", "repo": "owner/repo"}`, or a remote string (`https://…`, `git@host:owner/repo`) | nothing — unless the curator ALSO vendored the plugin at `plugins/<name>/`, in which case that directory is served |
| a path escaping the clone (absolute, or containing `..`) | the row is dropped at ingest with a warning; it never reaches the catalog |

A plugin with an external `source` and no vendored directory stays a
**catalog-only entry**: it shows on Browse and keeps its grants, but the served ZIP / git tree
carries no files for it (Claude Code fetches those from the external source
itself). The server logs one line per such plugin naming it and the reason.
`.git/**`, `.agnes/**` and `marketplace-metadata.json` are never served, which
matters most for `source: "./"` where the plugin directory is the git clone;
the plugin detail page's file list and bundle size apply the same exclusion.

**Cache:** content-addressed bare repos at `${DATA_DIR}/marketplaces/git-cache/`
keyed by sha256(filtered content). Two users with the same RBAC view share one
repo; content change → new repo next to the old one. Every request refreshes
its repo's modification time, which is the cache's last-access clock. A cache
miss starts a background sweep once its build finishes or fails (at most one
per 10 minutes, one process at a time via `.evict.lock`) that removes
abandoned `.tmp-*` builds older than 6 hours, removes repos not served for 7
days, and then evicts the least
recently served repos until the cache fits `marketplace.git_cache_max_mb`
(default 5120, editable in `/admin/server-config`). A repo served or built in
the last 30 minutes is never evicted, and an evicted repo is rebuilt on its
next request.

### Chat sessions

A chat session gets the same per-caller content, written into its workspace by
the server rather than fetched (`app/chat/marketplace_payload.py`). What a
session loads from it depends on the engine: on `chat.harness: claude-code` the
sandbox's CLI installs every plugin whole; on `chat.harness: copilot` the
plugins' skills and MCP servers load, their slash commands run (the server
expands them), and Agnes runs their `PreToolUse`, `PostToolUse`,
`PostToolUseFailure`, `UserPromptSubmit` and `SessionStart` hooks itself, ahead
of its approval gate, while their agents and hooks for other events do not load.
`app.chat.skills_catalog.marketplace_delivery` is the one resolver both the
workspace and the composer menu follow. Details and the reasons per component:
[`cloud-chat.md`](cloud-chat.md#marketplace-plugins-in-a-chat-session).

## Updating an uploaded plugin

"Can I change a plugin I already published, or do I have to publish it as a
new one?" depends on which of the two distinct publishing paths the plugin
came in through — Agnes has no single "upload a package" action.

**Curated marketplace plugin (this doc's subject — a git repo an admin
registered under `/admin/marketplaces`).** There is no upload step to redo:
the plugin's files are whatever is on disk in the curator's own git repo at
the ref Agnes has checked out. To change it, the curator pushes new commits
to that repo (same file paths, same plugin `name` in
`.claude-plugin/marketplace.json` and `.claude-plugin/plugin.json`) and lets
Agnes re-read them — there is no versioning or review step in between, the
next successful sync simply serves whatever is now in the clone:

- Nightly sync (`daily 03:00 UTC`) picks it up automatically.
- An admin can force it immediately: **"Sync now"** in `/admin/marketplaces`,
  `POST /api/marketplaces/{id}/sync`, or `agnes admin marketplace sync
  <slug>`.
- A marketplace pinned to a `ref` (tag or commit SHA) does **not** pick up
  new commits on its default branch — bump the pinned `ref` first, or the
  update is invisible to every synced instance.
- `marketplace-metadata.json` fields (`display_name`, `tagline`,
  `description`, `use_cases`, `sample_interaction`) are read live from the
  working tree on each page request, so those specifically update on the
  next page load without waiting for a sync; the visual fields
  (`cover_photo`, `video_url`, `category`, `doc_links`) and the plugin list
  itself only refresh at sync time. See
  [`curated-marketplace-format.md`](curated-marketplace-format.md).
- Renaming the plugin (changing `name` in `plugin.json`) is not an update —
  Claude Code's catalog keys a plugin by that name, so a rename is
  indistinguishable from retiring the old plugin and publishing a new one.

**Store-uploaded plugin/skill/agent** (the community "flea market" —
`POST /api/store/entities`, any authenticated user, see
[`STORE_GUARDRAILS.md`](STORE_GUARDRAILS.md)). This one genuinely supports
in-place updates: `PUT /api/store/entities/{entity_id}` re-uploads a new
bundle onto the **same entity** rather than requiring a new one.

- Plugin names, including the `-by-<username>` suffix, must fit within 64
  characters. Upload and rename refuse longer combined names with HTTP 400
  `plugin_name_too_long`, before baking or modifying a bundle. The message
  gives the available original-name length, or explains when the owner's
  username leaves no room for any name. A stored plugin whose baked name
  (`synthetic_name`) is already over the limit gets the same 400 on a bundle
  replacement or a change to `access=everyone`, asking for a rename first.
  On Postgres, archiving changes only `name`, so an archived plugin keeps its
  baked name; the DuckDB backend also rewrites `synthetic_name` with the archive
  marker, which can push it over the limit. Upload and composed-plugin
  previews report the same problem as a `name` field issue, also when the
  name conflicts with one of the owner's existing items.
- The entity's `type` (skill/agent/plugin) is locked — a PUT that tries to
  change it is rejected (400 `type_locked`); that really is "publish a new
  entity instead."
- A bundle change is versioned, not overwritten: it's baked into
  `versions/v<N+1>/plugin/` and re-run through the full guardrails pipeline
  (inline checks + LLM security review) before it goes live. Existing
  installers keep being served the prior approved version through that
  review window; the new version is only promoted to live on an approved
  verdict (or immediately, if `guardrails.enabled: false`).
- A second PUT (or a version restore) is refused with 409
  `prior_version_pending` while an earlier edit is still under review.
- **Approved** prior versions are kept and restorable — `POST
  /api/store/entities/{entity_id}/versions/{version_no}/restore` rolls back
  to one, re-running today's guardrails against it (rules tighten over
  time, so an old, already-approved version isn't grandfathered in).
  Restore is deliberately limited to approved versions: a rejected edit is
  refused with `400 version_not_approved`, so a version that never passed
  review cannot be reinstated by rolling back to it.
- A **rejected** edit's bundle bytes are not kept forever. The daily
  blocked-bundle purge (`store-blocked-purge`, 04:00 UTC) reclaims the
  `versions/v<N>/` bytes of a submission in a terminal-blocked state once it
  is older than `guardrails.blocked_bundle_ttl_days` (default 30; `0` retains
  indefinitely), leaving the item, its live bundle and every install
  untouched. The submission row, its SHA-256 and its size are preserved on
  purpose, so the history of the rejection survives even though the bytes do
  not.
- A metadata-only PUT (no `file` field — just name/description/category/etc.)
  skips the bundle pipeline and version bump entirely.
- Both paths feed the same served `marketplace.zip` / `marketplace.git`; a
  promoted update invalidates the served ETag so `marketplace.zip`
  consumers see it on their next fetch.

### Content systems in the Store

A Store skill whose tree carries a `content-system.json` is a content system
([`artifacts.md` → Content systems](artifacts.md#content-systems)). It is
served through `/marketplace.zip` and `/marketplace.git` like any other
skill, but its tree is fixed — one generated `SKILL.md` (frontmatter
`disable-model-invocation: true`) next to the payload and nothing else — and
it is published from the payload (`agnes content-system publish`), never by
uploading a hand-edited `SKILL.md`. The built-in content systems ship inside
the `artifact-publisher` plugin of the built-in marketplace as the
`artifact-content-systems` skill, and that plugin's Library page lists them.

## User registration inside Claude Code

```
# ZIP channel (typically via a SessionStart hook that unpacks into ./marketplace/)
curl -H "Authorization: Bearer $AGNES_PAT" https://agnes.example.com/marketplace.zip

# Git channel — one-time registration. Two paths; pick the first that works.

# (a) Direct registration — preferred when it works.
/plugin marketplace add https://x:$AGNES_PAT@agnes.example.com/marketplace.git/

# (b) Two-step fallback — required when (a) fails. Bun-compiled `claude` on
#     macOS / Windows ignores the OS trust store and CA env vars on the
#     marketplace HTTPS path, so direct add can fail with TLS errors against
#     a private-CA Agnes instance even when system tools work fine. System
#     `git` honors GIT_SSL_CAINFO + the OS trust store, so cloning manually
#     and pointing Claude Code at the local clone sidesteps the Bun TLS path
#     entirely.
git clone https://x:$AGNES_PAT@agnes.example.com/marketplace.git/ ~/agnes-marketplace
claude plugin marketplace add ~/agnes-marketplace
# Optional hardening: strip the PAT from the cloned repo's origin so it
# doesn't sit in plaintext at ~/agnes-marketplace/.git/config — re-clone via
# the dashboard's setup flow when the PAT rotates.
git -C ~/agnes-marketplace remote set-url origin https://agnes.example.com/marketplace.git/
```

Analysts do not run any of this by hand during setup: `agnes onboard` (the one
command the dashboard's install prompt pastes into Claude Code) calls
`agnes refresh-marketplace --bootstrap`, which clones, strips the PAT from the
clone's origin, and registers the clone with Claude Code — the same reconcile the
`SessionStart` hook runs on every later session. The block above is the manual
equivalent for registering outside that flow (e.g. operators bringing up a new
instance, or a user whose bootstrap failed and wants to retry by hand).
