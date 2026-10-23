# Data apps: open questions — implementation plan

Source: "Appky: otevřené otázky a návrhy" (19 Oct 2026). Each workstream below is an independent PR, ordered by readiness. Code facts were verified in the worktree on 2026-10-20.

Rules that apply to every workstream: no comments in code, no new env var or Terraform variable (settings are `instance.yaml` keys declared in `app/api/admin.py` `_KNOWN_FIELDS`), a `changelog.d/` fragment, the user-docs page updated in the same PR, tests only for the named exceptions (the PR names which).

## Status of the items

| # | Topic | Decision | State |
|---|---|---|---|
| 1 | App tables into the data model | B (already works) | W4: remaining label gap in admin Tables UI + docs. Open question for Pavel stays open |
| 2 | Deploy stays "starting" | A + D, B later | W1: ready to build |
| 3 | Collaborator and data packages | C, decided | W2: ready to build |
| 4 | Linked apps bypass authoring | C, decided: collaborator needs authoring | W3: deferred, not in this PR |
| 5 | Library facet for App tables | A now | no work |
| 6 | Query cache | D + C, then B | W6: phased, app queries only |
| 7 | Before/after | — | #4706 and #4941 are merged. Nothing to build |

## W1. Deploy finalization (topic 2)

Findings (`app/api/data_apps.py`):
- `_deploy_locked` waits `data_apps.deploy_wait_seconds` (default 30, max 120) and returns 202 with state `deploying`; the deployment record stays `deploying` (wrapper around :3022).
- A deployment record becomes `succeeded` only through `_finish_pending_deployment` (:648), called only from the readiness endpoint (:3857). The reaper recovery branch (:4096-4113) and the running-reconcile paths (:4192, :4249, :4256) call `set_state` and never touch the record. So an app nobody opens keeps a `deploying` record forever, which blocks approve/rollback of the latest version. This is the separate bug named in the doc.
- The reaper only looks at `deploying` rows older than the hardcoded `_DEPLOY_STALE_TIMEOUT_S` = 600. Cadence is the existing `SCHEDULER_DATA_APP_REAP_INTERVAL` (default 5 min).
- The React detail page shows "Deploying now." (`sections.tsx:1090`) and has `readiness` in `api.ts:158`; whether it polls on load is not yet checked. The Jinja page has a manual refresh only.

Steps:
1. Reaper recover branch and reconcile paths call `_finish_pending_deployment` when they set `running` (and mark the record `failed` when they set `error` from a deploying row).
2. Built as a constant, not a setting: after 60 s the reaper only recovers a ready `deploying` row (never errors it, skips rows whose op lease is held); the 600 s error path is unchanged. Cadence stays the existing scheduler interval.
3. React detail page (`web/src/routes/apps/detail.$slug.tsx`): while state is `deploying`, poll readiness every 4 s and refresh the app and deployments queries once it changes. The Jinja twin is left as is.
4. Not in this PR: option B (post-deploy watcher). Revisit if 5-minute granularity is still felt by CLI/MCP users.

Verification: run the app, deploy a scaffold, confirm the record reaches `succeeded` without opening the app. Test (bug replay): reaper recover also finishes the deployment record.

## W2. Collaborator and data packages (topic 3, option C) — decided

Decisions (2026-10-20):
- Linked apps: no change. A linked app runs entirely elsewhere and has no data identity, so there is no data of the owner to leak; editors keep editing its package ids as today.
- Hosted apps: same rule on both write paths, as for artifacts (data settings are changed by the owner, never smuggled in by a contributor): in owner mode a collaborator cannot change the declared package ids; in viewer mode they can.

Findings:
- `data_package_ids` are written by `PATCH /api/data-apps/{slug}` only for `linked`/`external` apps; hosted apps declare them through deploy (`hosted_app_data_package_ids_via_deploy`). The PATCH gate is `_require_app_editor`; no authoring check on the ids.
- The identity rule from #4706 is inline at `app/api/data_apps.py:2564-2572` using `_my_role`.

Steps:
1. Trace how a hosted app's declared ids reach the registry at deploy, and refuse a collaborator-initiated change in owner mode there with 403 `collaborator_cannot_change_data_packages` (same code on any surface that writes the ids).
2. Error mapping in CLI (`cli/commands/data_apps.py`), MCP tool text and `web/src/api/errorMessages.ts`; docs in `app/user_docs/data-apps.md` and `docs/RBAC.md`.

Test: one API test of the 403 and of the viewer-mode allowance.

## W3. Linked apps and sharing (topic 4, option C) — decided, deferred out of this PR

Decision (2026-10-20): seeing and receiving an app never needs authoring. What needs it is being a contributor: a user or group may be added as a collaborator on a linked app only if the principal holds `data_app_authoring` (a group counts when the group holds it). Creating a linked app stays open to everyone, view-sharing stays open.

Findings:
- `POST /api/data-apps` skips `_require_data_app_authoring` for `repo_mode=linked` (~:2770).
- Collaborators are set in `app/api/data_apps_collaborators.py` (`set_data_app_collaborators`, `_resolve_user`/`_resolve_group`); there is no authoring check there today for any app.
- List already has a "linked" badge (`web/src/features/data-apps-index/columns.tsx:24`); CLI list prints KIND; MCP `data_apps_list`.

Steps:
1. In `set_data_app_collaborators`, for a linked app, a principal that does not hold authoring is refused with 422 `collaborator_needs_authoring` (user: `has_resource_access` on the user; group: any member path through the grant). Existing collaborators are not removed retroactively.
2. Label the marker "External link" in the web list, the details panel, CLI KIND column and MCP list output (add the term to `GLOSSARY.md` via the `agnes-domain-language` skill).
3. Docs (`data-apps.md`, `RBAC.md`), CLI/MCP error mapping.

Open point for the build, not a blocker: hosted apps also let a collaborator deploy code without authoring; this PR leaves that untouched unless told otherwise.

Test: one API test of the refusal and of the viewer-share allowance.

## W4. App tables in the data model (topic 1, option B)

Findings:
- #4941 is merged: `app/services/package_overview.py` maps `server_only` to "Server only" in the package overview.
- The admin Tables page still shows "Synced copy" for app tables: `web/src/features/admin-tables/model.ts` `MODE_LABELS` has no `server_only`, and `modeLabel(row)` reads only `query_mode`.
- No docs describe adding an app table to a data package (`app/user_docs/data-apps.md` ~165-183 covers app-owned tables; `admin-guide.md` ~85-100 covers "Server only" and "Group tables into data packages").

Steps:
1. `modeLabel` honors the server-only flag (follow the existing pattern in `web/src/patterns/`; check the catalogue and `.claude/rules/frontend-patterns.md` before editing).
2. Docs: a short "Share an app table through a data package" procedure in `admin-guide.md` plus a pointer from `data-apps.md`, stating that members query it on the server and `agnes pull` does not download it.

Verification: browser-pane check of the Tables page with a registered app table.

## W5. Library facet for App tables (topic 5)

No change now (option A). Revisit option D (group rows under the app name; `app/library_model.py` sweep at ~2575-2625, rows already carry `app_name`) when a real instance has more than about ten app tables. Facets B and C stay out until requested.

## W6. Query cache (topic 6) — phased

Findings:
- Every caller (app `runQuery`, `agnes query`, MCP, artifacts, certified queries) goes through `execute_query` (`app/api/query.py:2995`) → `run_catalog_query` (:2349). There is no result cache and no singleflight. Reusable primitives: `app/coordination/` (kv, lease, pub/sub), `TTLCache` in `app/api/v2_cache.py`.
- Identity enters at `get_accessible_tables`, `rewrite_sql` (row policies and `$user_*` params, `PolicyIdentityUnresolvable`), `shared_identity`, and the viewer principal `DataAppViewerPrincipal`.
- Version signals: materialized/local tables have `sync_state.hash`/`parts`; app tables have parquet parts and `_schema.parquet` (`tables_store.list_parts`); remote tables have none.
- Measured on dev: about 176-215 ms repeated, 396-467 ms for four concurrent identical queries. Part of that latency may not be execution; measure the server-side split before investing.

Phase 1 — singleflight (option D): in `run_catalog_query`, concurrent identical requests share one execution. Key = principal identity (user id, or viewer slug + viewer id), group/policy identity, rewritten SQL with params, dialect. Per-process first; a coordination lease only if multi-replica sharing proves needed. Adds nothing stale.

Phase 2 — version-keyed cache (option C): only for statements whose every table has a known version (app tables from parts listing, materialized/local from `sync_state`). Remote tables are excluded. Key as in phase 1 plus the table versions; invalidated by version change, bounded by max entries and bytes. A cache hit never bypasses the remote scan-cost cap because remote tables are not cached. Settings as an `instance.yaml` section `query_cache` (enabled, max entries, max bytes) declared in `_KNOWN_FIELDS`, `_STATIC_EDITABLE_SECTIONS` and `_SECTION_BASELINE_EFFECT`.

Phase 3 (later) — optional per-app TTL (option B) for expensive and remote queries, modelled on the Files cache setting.

Decision (2026-10-20): the cache applies only to queries made by apps (app token, viewer or owner mode). CLI, MCP, artifacts and certified queries keep going uncached. The cache entry point therefore sits where an app-token principal is recognised (`DataAppViewerPrincipal` and the owner-scoped app service token), not unconditionally in `run_catalog_query`.

Tests: cross-identity isolation (security property) and key construction (non-obvious logic); one singleflight test.

## Suggested order

1. W1 (self-contained, fixes a real bug), W4 (small).
2. W2 and W3.
3. W6 phase 1, then phase 2 after measuring.
4. W5 only on demand.

## W7. Admin setup visibility and apps versus artifacts parity (new topic)

Request (21 Oct): make the admin setup capabilities for data apps more visible; make the difference between artifact live data and the data app capability clear; admins should see and manage all apps; apps cannot be shared publicly while artifacts can.

Findings (verified in code):
- Admins already see and manage every app, as a side effect of the view and edit checks (`can_view_data_app`, `can_edit_data_app`, `_require_owner_or_admin`). Nothing says so: there is no instance-wide list with owner and state, no `?view=instance` for apps, no MCP `admin_data_app*` tools, and no ownership transfer, usage or garbage-collection admin commands. Artifacts have all of those (`view=instance` "All on instance", `/api/admin/artifacts/*`, `agnes admin artifacts …`).
- Apps have no public link: the proxy requires a signed-in user (`app/api/data_apps_proxy.py`), and visibility is derived from grants (`private | shared | workspace`). Artifacts store `instance | public`, gated by `artifacts.external_access`, with optional passwords.
- The two capabilities are unrelated mechanisms: artifact live data is a per-artifact `data_mode` (`none|shared|viewer`), where `viewer` needs the publisher in the system group "Artifact live-data authors" plus a passed security check; data app authoring is the grantable resource `data_app_authoring` (create, push, deploy), with read access a separate `data_app` grant. They are only side by side in `/admin/access`; settings live in `/admin/server-config`, and `data_apps.enabled` is read-only there.

Options and recommendation:
1. Clarity (recommended first): one user-doc page "Apps and artifacts" with a parity table (who may author, how sharing works, public links, live data, admin controls) plus a short admin-guide section naming where each switch and grant lives. No code risk.
2. Admin visibility: an admin-only "All on instance" view for apps (owner, state, sharing) in the web list, CLI and MCP, and ownership transfer. Moderate work, follows the artifacts pattern.
3. Admin capabilities overview: a read-only card on the admin Access or Instance settings page showing `data_apps.enabled`, who holds `data_app_authoring`, and who is in "Artifact live-data authors", each linking to where it is changed. Needs a pattern from the catalogue.
4. Public sharing for apps: not a small change (stored visibility and password, an instance gate like `external_access`, an anonymous branch in the proxy and viewer-token resolver, isolated origin, forced owner identity). Write a design first; do not build here.

W7 update (21 Oct, from the Groupon walkthrough): the Access grant dialog showed the capability row "Author data apps" with its kind tag overflowing over the name (no short word registered for `data_app_authoring`, so the full type name was drawn in a 5.5rem column) and admins could not find where to grant app authoring. Done in this PR: the kind word "authoring" plus ellipsis for any long kind word, and an admin-guide section "Let people build apps". Chat: the agent can already open an app in the docked preview (`agnes_data_app_preview`); what apps lack is the artifact-style user entry point (Ask Agnes on the app page with a "Discussing" line and selection).
