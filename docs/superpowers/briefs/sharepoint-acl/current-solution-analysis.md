# SharePoint permissions → knowledge graph: verified analysis of the current solution

Worktree `knowledge-graph-ACL` (HEAD `cdfaa02ab`, based on `main` @ `d0d34d418`), 2026-09-30. Read-only: no code
changed, no Graph calls, no live instance touched.

**Labels.** ✅ = read in the code (or run). ✅✓ = additionally re-read by hand during consolidation, because a finding
depends on it. ~ = inferred: Microsoft Graph behaviour, a runtime consequence not executed, or reasoning across code
paths. Paths are repo-relative. `acl_sync` = `connectors/sharepoint/acl_sync.py`, `graph_client` =
`connectors/sharepoint/graph_client.py`, `facts_pg` = `src/repositories/facts_pg.py`.

Tests run (green): `tests/test_sharepoint_acl_sync.py` (18), `tests/test_sharepoint_subtree_sweep.py` (21),
`tests/db_pg/test_facts_audience.py` (7). `scripts/leak_matrix.py --help` runs. The worktree has no `.venv`; the main
checkout's venv was used.

---

## 1. Summary

- **How it works.** The collection is the only permission unit for chunks, claims and facts. SharePoint ACLs are
  consulted only for scopes switched to `access_mode: mirrored` (default `manual`). For those scopes:
  - Every 4 h the ACL sync reads the scope root's `/permissions` with the app-only credential.
  - It expands each honored Entra group through `transitiveMembers` and matches members to Agnes accounts **by email
    only**.
  - It rewrites sentinel-owned groups, memberships and collection grants.
  - A daily subtree sweep turns broken-inheritance folders into zone collections and **excludes and purges**
    uniquely-permissioned files.
- **Read-time enforcement holds inside the facts repository.**
  - A `facts` row carries no document text: only a random id, a type and `created_at`.
  - Attributes, claims and edges are projected from readable claims only.
  - Aliases are gated by `fact_alias_sources`.
  - Nothing on the authorization path is cached.
  - The leaks sit in the layers built *around* the facts repository.
- **Gap 1 (R1): content lands in or stays in the wrong collection.**
  - A file moved into a restricted zone keeps its old copy, readable by the parent audience. The crawl never
    re-homes content.
  - Zone paths are never refreshed after a rename.
  - Nested zones and unique files inside zones are never purged from the outer collection.
  - A newly mirrored scope is crawled before its first sweep.
  - A truncated sweep counts as a full success.
  - Unique-permission files are dropped for everyone rather than restricted to the right people.
- **Gap 2 (R1/R2): revocation fails open on common failure paths.**
  - A `transitiveMembers` failure (guaranteed under Cuesta's current consent) keeps old memberships and still counts
    as a *successful* run, so `must_not` suspension can never fire.
  - Network or DB errors crash the job before the staleness check.
  - Memberships written by Microsoft login-time sync into the same `entra:<oid>` group can't be revoked by the ACL sync.
  - Scheduler down or `sharepoint.enabled=false` also means grants are never suspended.
- **Gap 3 (R2): derived content crosses the boundary outside the collection filter.**
  - Shared agents, @delegation and Slack channel answers run on the *owner's* or *mentioner's* authority, never
    intersected with the reader's.
  - Knowledge digests are gated only by a digest grant.
  - Library entity facet labels (`MIN(natural_key)` over *all* aliases) and their `?q=` typeahead bypass alias
    provenance, tiers and corrections.
  - Alias provenance survives file deletes and moves.
  - Corporate memory is mined from chat with no provenance.
- **Audience tiers are inert today.**
  - The built-in extraction never tags claims.
  - Enabling tiers on a built-in collection makes its graph admin-only (`must_not`).
  - `knowledge_search` and the `agnes pull` `knowledge.duckdb` ignore tiers entirely.
- **Biggest surprise vs the docs.** Under Cuesta's current consent (`Sites.Selected` Read), switching a scope to
  `mirrored` is probably destructive, not merely ineffective (~ on Graph behaviour):
  - The unique-permission probe maps every unreadable answer to "unknown", and unknown means excluded.
  - The sweep would therefore exclude every child of the scope root and purge the already-ingested corpus. It reports
    this as success.
  - Meanwhile `/permissions` 403s, so grants freeze and then suspend.
- **Second surprise.** PR #2738 is not an open federation option. It is a docs-only ADR, **Status: Accepted**, that
  *decides against* identity forwarding and keeps mirroring. The brief's §7 item 2 ("both are live") is out of date
  relative to that ADR, and the PR is still unmerged.
- **Verification tooling** covers R1 only. `scripts/leak_matrix.py` never probes facts, aliases, edges, counts,
  facets, previews or `agnes pull`. The graph-deduction requirement (R2) has no automated check.

---

## 2. Findings by section

### A. The mirroring pipeline

#### A1. Triggers

- ✅ The `sharepoint-acl-sync` job kind runs on the LIGHT lane with a 300 s lease and a 300 s retry
  (`app/worker/kinds.py:2472-2480`).
- ✅ The `sharepoint-subtree-sweep` job kind runs on the LIGHT lane with **no retry** (`app/worker/kinds.py:2481-2495`).
- ✅ The scheduler row `sharepoint-acl` fires `every {N}h`, with no `connection_id`, so it covers all connections
  (`services/scheduler/__main__.py:1051-1058`).
  - N = `AGNES_ACL_SYNC_INTERVAL_HOURS` env, else `acl_sync.interval_hours`, default 4, clamped to ≥1 (`:418-435`).
  - N is **read once at scheduler start**: the switch is `effect="restart"` (`app/switches.py:940-953`).
  - `/admin/server-config` files the whole `acl_sync` section as `live` (`app/api/admin.py:1853`), which is wrong for
    this key.
- ✅ The sweep row is hard-coded `daily 07:00` UTC (`services/scheduler/__main__.py:1075-1082`), guarded per
  connection by `_sweep_due` against `acl_sync.sweep_interval_days`.
  - The switch default is **1** (`app/switches.py:974-990`).
  - The code fallback of 7 (`acl_sync:1274`) is effectively unreachable.
- ✅✓ `acl_sweep_last_full` is stamped with a timestamp taken **before** the walk (`acl_sync:1662`, `:1736-1737`).
  - The next day's 07:00 check therefore usually finds just under 24 h elapsed and skips the connection.
  - The effective sweep cadence is 24–48 h plus the walk duration (~ on how often the skip actually happens).
- ✅ Manual triggers exist in REST only, both `require_admin`:
  - `POST /api/admin/sharepoint/connections/{id}/acl-sync` (`app/api/admin_sharepoint.py:4746-4786`);
  - `…/subtree-sweep` (`:4796-4835`), where an explicit id bypasses `_sweep_due`.
  - **There is no CLI command** (`cli/commands/admin_sharepoint.py:109-111`).
- ✅ The sync covers every connection with *any* scope (`acl_sync:783`) so that manual scopes still get snapshots. The
  sweep covers only connections with ≥1 mirrored scope (`acl_sync:2096`).
- ✅✓ With `sharepoint.enabled=false`, both jobs return `{"skipped": "sharepoint disabled"}` (`acl_sync:760-761`,
  `:2077-2078`).
  - Nothing is suspended, so existing grants freeze.
  - ~ Read surfaces keep serving the frozen grants, because `accessible_collection_ids` doesn't consult the flag.

#### A2. Graph endpoints and consent

| Call | Path | Called from | Permission (code docstring / Microsoft ~) |
|---|---|---|---|
| Token | `POST login.microsoftonline.com/{tenant}/oauth2/v2.0/token`, client_credentials, cert or secret | `acl_sync:833-836`, `:1648-1651`; `graph_client:251-296` | — |
| Root/zone ACL | `GET /drives/{d}/items/{i}/permissions` (paged) | `_sync_scope` `acl_sync:1024` ✅✓; snapshot `:620` | `Sites.FullControl.All` or `Sites.Selected` FullControl (`graph_client:990-996`) ✅ docstring / ~ Graph |
| Group expansion | `GET /groups/{oid}/transitiveMembers?$select=id,mail,userPrincipalName&$top=999` | `acl_sync:1056` ✅✓ | application `GroupMember.Read.All`, which no `Sites.*` scope covers (`graph_client:999-1013`) ✅/~ |
| Folder walk | `GET /drives/{d}/items/{i}/children` | sweep `acl_sync:1413` | Read is enough ~ |
| Unique-permission probe | `POST /$batch` of `GET /drives/{d}/items/{i}?$expand=listItem($select=hasUniqueRoleAssignments)` (20 per batch) | sweep `acl_sync:1418`; `graph_client:876-970` | not a documented Graph property, and the code admits it (`graph_client:884-903`) ~ |

How each call fails under `Sites.Selected` **Read** only, without `GroupMember.Read.All`:

- **`/permissions` → 403 ~.** `_graph_get` raises `SharePointGraphError` (`graph_client:306-310` ✅✓).
  - `_sync_scope` returns `error, stale=True` (`acl_sync:1025-1026` ✅✓).
  - The collection is put into `uncertain_collections` and its grants are **left as they were** (`:866-868`, `:914-915`
    ✅✓).
  - The run is `ok=False` and `acl_sync_last_success_at` is not written.
  - Under `must_not`, grants are suspended immediately if the connection never succeeded, else after 72 h.
  - A 200 with a *partial* list would silently under-grant and report `ok` ~.
- **`transitiveMembers` → 403.** Caught at `acl_sync:1057-1063` ✅✓. The run stays **`ok=True`**. Details in A7.
- **Unique-permission probe:** it never raises; any failure maps the item to `None` (`graph_client:936-951`).
  - A `None` file is excluded; a `None` folder is excluded and not descended (`acl_sync:1430-1457`).
  - The retroactive cleanup then purges already-ingested files under those paths (`:1936-1956`).
  - The walk reports no error, so `acl_sweep_last_full` advances.
  - If the property is never returned (~ likely under Read-only consent), **every child of every mirrored scope root
    is excluded and purged, silently**, visible only as the `unknown_probes` count.
- **`/children` failure** is caught at `acl_sync:1531`. The previous exclusions and zones are kept, and sweep errors
  **never feed staleness**, so detection fails open.
- **Transport errors are not wrapped** (✅✓ `graph_client:299-312`).
  - `httpx` timeouts, connection resets and JSON decode errors escape every `except SharePointGraphError`.
  - The job crashes before `_handle_staleness`, and every later connection in the run is skipped (`acl_sync:786-793`).
  - Only `_graph_write` wraps httpx (`graph_client:1065-1069`).
  - There is no 429 / Retry-After handling.

#### A3. Identity resolution

- ✅ `classify_permissions` (`acl_sync:258-379`) decides which grantees are honored.

| Graph grantee | Outcome |
|---|---|
| `grantedToV2.group` | → `entra:<oid>` (`src/entra_identity.py:20-26` ✅✓) |
| `grantedToV2.user` | → `sp-direct:<scope>`, email = `email` → `mail` → `userPrincipalName` (`:224-229`) |
| `siteUser` | email / `mail`, or the `loginName` tail if it contains `@` (`:232-247`) |
| `siteGroup` | only if mapped in `acl_site_group_map`, to admin-picked Agnes groups, with **no membership sync** (`:303-316`) |
| links (all kinds, including specific-people), `application`, `#EXT#` direct guests, no email | counted as unhonored |

- ✅ `roles` is never inspected, so any role counts as read.
- ✅✓ Matching uses `users_repo().get_by_email_ci`:
  - `lower(email)=lower(:email) ORDER BY created_at LIMIT 1` (`src/repositories/users_pg.py:60-75`);
  - no `active` filter.
  - Group members match on `mail` then `userPrincipalName` (`acl_sync:1067` ✅✓).
- ✅ A user with no Agnes account is counted `unmatched` and granted nothing (fail-closed). There is no pre-creation.
  - They are picked up at the first scheduled sync after they sign up, ≤ 4 h.
  - Nothing at sign-up enqueues a sync.
- ~ **UPN ≠ mail.** The Agnes email comes from the token `email` claim, else `preferred_username`
  (`app/auth/providers/microsoft.py:192-204`, reused by `sso`).
  - If the tenant emits no `email` claim, the account is keyed on the UPN while Graph returns `mail`.
  - The user is then never matched: fail-closed, silent apart from a count.
- **Guests.**
  - ~ The `#EXT#` check reads `userPrincipalName` on `grantedToV2.user`, which Graph `identity` objects don't
    normally carry, so the check is probably dead code.
  - ✅ The `transitiveMembers` and `siteUser` paths have **no guest filter at all**. A guest with a matching Agnes
    email is honored.
- ✅ **`sso` vs `microsoft` provider.**
  - `sso` (`app/auth/providers/sso.py`) requests `openid email profile` (`:255`) and stores `(entra_oidc, tid, oid)` in
    `user_external_identities` (`:309-436`).
  - `sso` does **no group sync** and creates no `entra:` memberships; its docstring says this is deliberate (`:36-50`).
  - `microsoft` calls `apply_user_groups` (`microsoft.py:336-339`) but stores no `oid`.
  - **Mirroring depends on neither.** It never reads `oid`, only email.
  - Because any provider producing the same email (magic link, Google, Keboola) receives mirrored access, the identity
    is the email, not the Entra account.
- ~ With `sso` subject binding, an Entra `mail` change leaves the Agnes email stale (the binding wins), and the user
  silently loses mirrored access.

#### A4. What the sync writes

- ✅✓ **Groups.** `user_groups.ensure(name='entra:<oid>' | 'sp-direct:<scope_or_zone_id>')` (`acl_sync:1047-1051`,
  `:1078-1082`).
  - `ensure` is get-by-name-or-create (`src/repositories/user_groups_pg.py:101-114`).
  - It **adopts** an existing same-name group whoever created it: login sync, or an admin.
- ✅✓ **Memberships.** `source='sharepoint_sync'`, full replace **within that source**:
  - `DELETE … WHERE group_id AND source`, then `INSERT … ON CONFLICT (user_id, group_id) DO NOTHING`
    (`src/repositories/user_group_members_pg.py:218-236`).
  - The PK is `(user_id, group_id)`, so a user whose row came first from `microsoft_sync` or an admin never gets a
    `sharepoint_sync` row, and **the ACL sync can never revoke them**.
  - Revocation then waits for that user's next Microsoft sign-in with a non-empty Graph result
    (`app/auth/microsoft_group_sync.py:309-315`). The JWT lives 30 days (`app/auth/jwt.py:75-76`).
- ✅✓ **Grants.** `resource_grants(group, collection, id)` with `assigned_by='system:sharepoint-acl-sync'` and
  `source='sharepoint_acl_sync'` (`acl_sync:1165-1173`).
  - Full reconcile per collection, once per run, against the union of all scopes and zones routed to it (`:908-918`).
  - Adds run before removes. Idempotent.
  - Grants made by anyone else are never read or deleted, so **admin grants on a mirrored collection survive a
    SharePoint revocation**.
  - If an admin grant already exists for the same group, `ensure_grant` no-ops and the sync re-logs `grant_added` on
    every run. That is audit noise only (`resource_grants_pg.py:343-370`).
- ✅ **Zones.** `file_corpora` rows with `created_by=ACL_SYNC_SENTINEL` (`acl_sync:1322-1345`). They have no grants
  until the next sync (admin-only: fail-closed).
- ✅ **Snapshots.** `acl_snapshot:<scope>` rows in `sharepoint_connection_state` (PG only); write errors are swallowed
  (`acl_sync:558-598`). Informational, and read by nothing on the enforcement path.
- ✅ **Bookkeeping in the connection's `config`:** `acl_sync_last_run`, `acl_sync_last_success_at`,
  `acl_sweep_last_run`, `acl_sweep_last_full`, `acl_zones`, and `scopes[].excluded_subtrees`, all via `config_patch`.
- ✅✓ The scope collection's `created_by` is the confirming admin (`app/api/admin_sharepoint.py:1957`). Through the
  ownership union (`app/auth/access.py:913-922`) that admin keeps access regardless of SharePoint.
- ✅ **State transitions.**
  - `mirrored → manual` deletes the sentinel grants (`admin_sharepoint.py:2027-2033`).
  - `remove_scope` deletes them unless the collection is shared (`:2124-2128`), but **leaves `acl_zones`**, which
    keep being synced if other scopes exist, or are never synced nor suspended if none do (`acl_sync:783`).
- ✅ **Footgun.** `ConfirmScopeBody` defaults `access_mode="manual"` and `anonymize=False` (`admin_sharepoint.py:282,
  289` ✅✓), and re-confirm persists them unconditionally (`:1938-1945` ✅✓).
  - A REST re-confirm that omits these fields flips a mirrored scope to manual (deleting its grants) **and turns
    anonymization off**.
  - The wizard round-trips both fields; API and CLI callers don't.

#### A5. Zones and routing

- ✅ A folder whose probe returns `True` becomes a zone candidate and is descended (`acl_sync:1458`).
  `_reconcile_zones` → `_create_zone_collection` names it `"<scope display_path>/<folder>"` (`:1593`).
- ✅ Zone grants mirror the **zone folder's own `/permissions`**: the zone is synced as a pseudo-scope
  (`acl_sync:880-898` ✅✓).
- ✅ **Nesting.** Inner zones are recorded with `parent_scope_id` = the scope, not the outer zone (`:1597`).
- ✅ **Routing.** `_route_collection` (`crawler.py:3339`) picks the deepest active zone by **path prefix**, falling
  back to the scope collection. Matching is not by item id.
- ✅ **Stale zone paths.** `_reconcile_zones` refreshes only `detected_at` / `status` (`acl_sync:1622-1623`). After a
  zone folder is renamed or moved in SharePoint, new files under it route to the **parent** collection. Routing,
  cleanup and the gate all use the same stale prefix, so none of them notices.
- ✅✓ **File moved into a zone.** The crawl routes it to the new collection (`crawler.py:5307`).
  - On unchanged content (same cTag), `_Ingestor.rename` resolves the item *in the new collection*, finds nothing,
    and counts it "unchanged" (`crawler.py:3461-3481`).
  - The old copy stays in the parent with its **old** path.
  - Cleanup matches parent rows by stored path against the zone prefix (`acl_sync:1958-1959`), so it never purges
    that copy.
  - **Leak to the parent audience.**
  - On changed content, `_upsert_corpus_file` inserts a second row, giving two copies.
  - `reassign_file_corpus` is called only by the manual `move_file` (`app/api/collections.py:2120-2237` ✅✓).
- ✅ **Folder newly breaks inheritance.** Parent copies under the zone prefix are purged (`acl_sync:1926-1975`), but
  the sweep never resets crawl state. The zone stays **empty** for pre-existing files until each one changes or is
  force-reprocessed: content is lost, not leaked.
- ✅ **Nested zone or unique file inside a zone.** Cleanup loops over scope collections only (`acl_sync:1917`,
  `:1953`), so the outer zone's copies are never purged. **Leak to the outer zone's audience.**
- ✅ **Inheritance restored.** The zone is dissolved and its collection purged, all its grants removed (including
  manual ones), and the collection soft-deleted (`acl_sync:1987-2025`).
  - Files are **not re-homed** into the parent, because of the same cTag issue. The `_zone_routes_for_scope`
    docstring (`crawler.py:3273-3279`) claims they are.
  - If the folder breaks inheritance again, the soft-deleted collection is reused without being restored, and a
    second dissolve skips the teardown (`:1991`) ~.
- ✅ **Zone folder deleted.**
  - The zone stays `active` forever, and its `/permissions` read fails on every run.
  - The connection is then `ok=False` permanently, and under `must_not` **all** of the connection's mirrored grants
    are suspended after 72 h. One vanished folder takes the whole connection offline.
  - ~ The files themselves are removed through delta deletes.

#### A6. Unique-permission files: excluded, and how

- ✅ **Crawl-time skip.** `_excluded_file` (stable id `graph:<item>` or path) returns before any download
  (`crawler.py:5286-5291`).
  - The index comes from the last sweep's `excluded_subtrees`, read **once at crawl start** (`crawler.py:3005`,
    `:7158-7174`).
- ✅ **Retroactive purge.** `_cleanup_connection_content` matches by stable id in the **scope collection only** (PG
  only; on DuckDB the file-kind purge is disabled, `acl_sync:1878-1888`).
  - `_purge_file_row` removes chunks and their embeddings, the file row and blobs.
  - An FK cascade removes claims and `corpus_file_sources`.
  - `sweep_orphans` removes facts, edges and aliases, **only if fully orphaned**.
- ✅✓ **Left behind.**
  - `fact_alias_sources` rows: the table is keyed `(type, natural_key, corpus_id)` with no file column
    (`src/models/facts.py:83-95`), and neither `delete_claims_for_file` nor `reassign_file_corpus` touches it
    (`facts_pg:1699-1791`). A name minted from the purged file stays visible to readers of the old collection as long
    as any other file keeps the fact alive.
  - `corpus_file_events` keeps the purged file's name and path.
  - ~ Collection stats aren't decremented, because the FK cascade bypasses the stats code.
  - `knowledge.duckdb` is rebuilt within about 15 min, but laptop copies persist until the next `agnes pull`.
- ✅ **Before the first sweep nothing is excluded.** The crawl has no sweep precondition, and confirming a scope
  doesn't enqueue a sweep.
- ✅✓ **Truncation.** At `_MAX_SWEEP_FOLDERS_VISITED` = 200 000 (`acl_sync:1282`), `error` stays None. The partial
  list is persisted as complete and `acl_sweep_last_full` is stamped (`:1736-1737`). **Fail-open.**
- ✅ **Re-inclusion** after the file loses unique permissions happens only on a content change or `force_reprocess`,
  because its cTag is still recorded.
- ✅ **`include_excluded_subtrees`** is refused at *write* time under `must_not` (`admin_sharepoint.py:1884-1897`).
  - The crawler honors it unconditionally (`crawler.py:3025`).
  - The cleanup and the ingest gate ignore it: overridden content still gets purged, and facts ingest refuses the
    whole batch (`app/api/facts.py:553-596`).
- ✅ **Manual scopes are never swept**, so their unique-permission files are ingested normally.
- ✅ The built-in crawl **never passes through `ingest_gate`**: it calls `_upsert_corpus_file` directly
  (`crawler.py:3423`).
  - The gate protects only HTTP uploads and facts ingest.
  - ~ For anonymized scopes the gate's path checks can't match, so only stable-id checks work there.

#### A7. `guarantee_mode` / `max_stale_hours`

- ✅✓ `_handle_staleness` (`acl_sync:1199-1236`) acts only when the run is not `ok` and the mode is `must_not`.
  - `max_stale_hours = switch or 72`, so 0 silently means 72.
  - A missing or unparseable last success means ∞, which suspends immediately.
  - `_suspend_connection_grants` **deletes** every sentinel grant on the connection's mirrored-scope and active-zone
    collections (`:1239-1255`). Memberships and groups stay.
  - The next successful run re-adds the grants.
- ✅✓ **Staleness is evaluated only inside a sync run that reaches line 962.** There is no read-time check and no
  watchdog.

| Failure | Result | Class |
|---|---|---|
| Token or settings error (typed) | `ok=False`, suspended after 72 h | fail-closed, delayed ✅ |
| `/permissions` non-200 | old grants kept, `ok=False`, suspended after 72 h | fail-closed, delayed ✅✓ |
| `missing_drive_id` on any mirrored scope | error, so **all** of the connection's grants are suspended after 72 h | fail-closed ✅ |
| `transitiveMembers` non-200 | `stale=True`, **no error**, `ok=True`, success timestamp advances, membership frozen | **fail-open** ✅✓ (the test `TestFailSoftGroupExpansion` asserts exactly this) |
| httpx transport or JSON error anywhere | uncaught, crashes before staleness, later connections skipped | **fail-open** ✅✓ |
| DB error during the run | crash, no staleness check | **fail-open** ✅ |
| `sharepoint.enabled=false`, `should_not`, scheduler or worker down | never suspends | **fail-open** ✅ |
| zones-only connection (all scopes removed) | never synced, never suspended | **fail-open** ✅ |
| `acl_site_group_map` groups | never re-synced from SharePoint | fail-open by design ✅ |
| any sweep failure | old exclusions kept, never suspends | fail-open for detection ✅ |

- ✅ Every `except` in `acl_sync` is classified in the scratch audit.
  - Fail-open: `:1057` (group expansion), `:1531` / `:1653` (sweep errors), `:1786` / `:1905` (anonymized-prefix
    purge can miss), `:1884` (DuckDB, no file purge).
  - Fail-closed: `:838`, `:1025`, `:1218`, `:1307`.

#### A8. Worst-case revocation latency (from the code)

- ✅✓ The read side is cache-less:
  - `accessible_collection_ids` → `get_accessible_ids` → live `user_group_members` / `resource_grants` reads;
  - the JWT carries no groups (`app/auth/jwt.py:184`);
  - `AgentPrincipal.intersection` is rebuilt per request (`app/auth/pat_resolver.py:497-532`).
- The only cache on this path is the 30 s per-user web facts-summary cache (`app/web/router.py:4986-5057`).

| Case | Worst case |
|---|---|
| (a) removed from an Entra group on the scope root | ≈ 4 h + queue + run time. **Unbounded** if the membership row came from `microsoft_sync` or an admin, or if `transitiveMembers` fails. Plus Entra replication lag ~ |
| (b) direct permission removed | ≈ 4 h + queue + run time. Unbounded while `/permissions` fails and before 72 h |
| (c) folder newly breaks inheritance | ≈ 48 h + sweep duration (daily row plus the `_sweep_due` near-24 h skip). Unbounded if the sweep keeps failing or truncates |
| (d) file newly gets unique permissions | same as (c); **never** purged on DuckDB; never purged from a zone collection |
| (e) persistent typed failure, `must_not` | last success + 72 h + up to 4 h |
| (e) transport, DB or group-only failure; scheduler down; flag off; `should_not` | **never** |
| any case, laptops | a `knowledge.duckdb` already pulled is never recalled |

### B. Enforcement at read time

#### B1. Surfaces

- ✅✓ `accessible_collection_ids(user)` (`app/auth/access.py:891-922`) resolves as follows:
  - admin → `None` (all);
  - `AgentPrincipal` / `SessionPrincipal` → `intersection['collection']` only;
  - anyone else → group grants ∪ everyone-scope grants ∪ `file_corpora.created_by = user`.
- ✅ It is not cached.
- ✅ The admin short-circuit ignores `credential_surface` (`src/rbac.py:282` vs `:353`), so admin stack PATs, chat
  sandboxes and MCP-OAuth tokens see every collection and every tier.
- The full per-surface verdict is in the **surface matrix** (§3). Only these paths *don't* reduce to
  `accessible_collection_ids` on the reader's own identity:
  - `knowledge_search` and the knowledge artifacts, which lose tiers;
  - knowledge digests (digest grant only);
  - the Library facet menu and typeahead (caller-less repo methods);
  - `/library` for an agent session (the human caller's grants, not the agent's scope);
  - shared agents and delegation (owner's authority);
  - Slack channel answers (mentioner's or owner's authority, broadcast to the channel).
- ✅✓ **Delegation nuance.** `handle_delegation` binds the *caller* only for row-level table policies. B's collection
  authority is still `resolve_agent_authority(B)`, i.e. B's owner (`app/chat/manager.py:5989-5999`).
  - CLAUDE.md's "the delegate's row-level access policies bind to the caller" is true, but it doesn't apply to
    SharePoint collections.
- ✅ Agent PATs resolve to the owner's plain user, and only on `/api/v1/agents|sessions|jobs`. They can't reach facts,
  collections or MCP (`pat_resolver.py:62-77`, `:420-429`).
- ✅ Telegram has no content path.
- ✅ Slack linking uses a 6-digit code with no email trust. Its weaknesses:
  - the confirm page doesn't name the Slack account being linked;
  - relinking silently replaces the existing link;
  - `slack_user_id` is not unique;
  - there is no unlink;
  - `users.active` isn't checked.
- ✅ **Web chat.** The sandbox broker mints a fresh JWT per request (`broker.py:496-564`).
  - A passthrough admin-owned agent run by its owner gets full god mode.
  - Narrowing it on any axis drops it to explicit grants only.

#### B2. Bypass hunt: derived content outside the collection-filtered tables

| Item | Carries doc text? | Can leak across collections? | Evidence |
|---|---|---|---|
| `facts` row | no (random id, type, `created_at`; no name, description, summary or confidence columns) | no | ✅ `migrations/versions/0076_facts_tables.py:43-49`, `facts_pg:892` |
| attributes, claim/quote counts | yes (attrs) | no: readable claims only (except `revealed`) | ✅ `facts_pg:2519-2524`, `:2582-2587`, `:4693-4700` |
| aliases in the facts API and search `q` | yes (names) | no, except stale provenance (below) and tier-agnosticism (minor) | ✅ `facts_pg:1920-1948`, `:2446-2502` |
| **Library facet labels + `/library/facets/{facet}?q=`** | yes (names, doc counts) | **yes**: `MIN(natural_key)` over all aliases, no provenance, tier or correction filter, and `ILIKE` on that label | ✅✓ `facts_pg:3908-3920`, `:3955-4112`; `app/web/router.py:3356-3405`; `app/library_model.py:1545-1564` |
| alias provenance after a file delete, move or purge | yes | **yes**, to readers of the old collection | ✅✓ `facts_pg:1699-1791` (no `fact_alias_sources` write) |
| `move_file` failing to repoint claims | yes (claims) | **yes**: a warning only, and claims stay in the old collection | ✅✓ `app/api/collections.py:2245-2249` |
| edges | attrs | no: an edge needs its own readable claim and both endpoints visible. Weak fan-out and edge-count oracles under `all_evidence` ~ | ✅ `facts_pg:2729-2804`, `:3395-3433`, `:3652-3709` |
| counts, type maps, facets API, collection summary | counts | no (caller-scoped CTEs) | ✅ |
| `approximate_counts_for_collections` | counts | unfiltered, but admin-only callers | ✅ `app/library_model.py:1497-1508` |
| duplicate proposals | names | admin-only (claimless edges) | ✅ `facts_pg:5199-5268`, `:4822-4833` |
| embeddings | chunk text | no fact embeddings exist; chunk search filters by collection before LIMIT | ✅ `corpus_chunks_pg.py:528,679,737` |
| `knowledge_search` REST/MCP/chat | chunk text | collection holds, **tier bypassed** | ✅✓ `app/api/knowledge_search.py` has zero `_document_text_visible` calls |
| `knowledge.duckdb` (`agnes pull`) | full text + embeddings | collection holds, **tier bypassed**; laptop copies never recalled | ✅ `app/api/knowledge_search.py:456-505`, `src/knowledge_packaging.py` |
| **knowledge digests** | LLM summary of source collections | **yes**: digest grant only, never checked against the sources | ✅✓ `app/api/knowledge_search.py:510-529`; `app/api/sync.py:2701-2740` |
| corporate memory | chat paraphrase, possibly quoting documents | **yes**, no collection provenance; ~ `GET /api/memory` without a status filter may list pending items | ✅ `services/session_processors/verification.py:333-347`; ~ `app/api/memory.py:371` |
| agent memory notebook (`auto`, shared agent) | yes | **yes**, to every runner of that agent | ✅ `app/api/agent_memory.py:176-260`, `app/chat/agent_profile.py:1002-1013` |
| session facets and topics | paraphrase | admin-only today, no provenance | ✅ `app/api/admin_session_analysis.py` |
| Slack threads | answers | **yes**, to every channel member (including Slack Connect ~) | ✅ `services/slack_bot/events.py:505-566`, `:633-641` |
| shared agent / agent API | everything the agent reads | **yes**, owner's scope, not the caller's | ✅✓ `app/auth/pat_resolver.py:497-532`; `app/auth/access.py:908-909` |
| artifacts | catalog SQL only | ~ only via an admin-backed shared account (e.g. `agnes_facts_ingest_runs`) | ✅ `src/artifacts/live_data.py:655`; ~ `connectors/internal/access.py:302-339` |
| `llm_calls` ledger | no | no | ✅ |
| content export / spans (off by default) | tool results, chunks | yes when enabled, to the collector | ✅ `src/observability/content_policy.py:34`, `src/conversation_export.py:217-227` |
| `revealed` corrections | attrs of unreadable claims | by design (admin-only, audited) | ✅ `app/api/facts.py:849-891`, `facts_pg:3068-3105` |
| extraction prompt | only doc D + ontology | no; ~ the LLM response cache is keyed on content only, so a byte-identical copy in another collection reuses a reply built from A's path and name | ✅ `facts_extraction.py:2072-2097`; ~ `:1536-1551` |
| entity resolution at ingest | none copied | no | ✅ `facts_pg:5270-5322`, `:5980-5991` |
| caches | — | the only one is the 30 s per-user facts summary; `_corpus_facts_version` is per process | ✅ `app/web/router.py:4986-5057` |

#### B3. `visibility_mode = any_evidence`

- ✅ `_visibility_mode()` reads the switch on every call (`facts_pg:469-473`). Anything other than `all_evidence`
  means `any_evidence`.
- ✅ A fact is visible when ≥1 own claim, or ≥1 claim on a non-withheld incident edge, passes `vis`
  (`_subject_status` `facts_pg:1950-2025`).
- ✅ What the viewer sees:

| Field | Source |
|---|---|
| id | opaque |
| type | a global column fixed when the fact is minted (not derived from claims) |
| aliases | readable `fact_alias_sources` rows (audience-agnostic) |
| attrs, counts, claims, edges, edge attrs, neighbours | readable claims only |
| description | no such field exists |

- ✅ Zero readable claims always gives `FactNotFound` → 404. MCP returns the same hint for "wrong id" and "no access".
  - ~ `claims()` returns faster for a nonexistent id than for a hidden one (a timing difference).
- ✅ **Fields computed across *all* claims or aliases:** the Library facet methods (above). Weak oracles:
  - `truncated.fanout` / `depth` in neighbours can hint at a hidden neighbour (withheld endpoints only under
    `any_evidence`);
  - summary review candidates are capped at 50 before re-gating, so the list can come up short (no content leak).
- ✅ **`all_evidence`** hides a fact unless *every* own claim and incident-edge claim passes `vis`, audience
  included.
  - Edge *listings* stay `any_evidence`, while `claims(edge_id)` is strict, so an edge can be listed and still 404 on
    its claims.
  - The switch description "facts and edges use the same rule" (`app/switches.py:859-860`) is wrong.

#### B4. Audience classes

- ✅ The built-in extraction never emits `evidence[].audience` (`facts_extraction.py:3375-3380`). Only an external
  `POST /api/facts/ingest` can tag a claim (`app/api/facts.py:625-648`, `facts_pg:5979`).
- ✅ Classes are configured per SharePoint scope in `config.scopes[].audience_classes` via `confirm_scope`
  (`admin_sharepoint.py:1814`, `:1981-1984`).
  - This is API-only in practice: the wizard never sends the field, and no CLI command exists.
  - Nothing forces a re-index when tiers are turned on.
- ✅ `_audience_context` (`facts_pg:514-548`) sets `tiered_hidden` = all tiered collections under `must_not`.
- ✅ Turning tiers on for a built-in collection:
  - **`must_not`:** every untagged claim is hidden from all non-admins, so the collection's graph becomes admin-only.
    Under `all_evidence`, every fact with a claim there vanishes graph-wide. The Library facets still list them.
  - **`should_not`:** the graph is unchanged.
  - **Both modes:** document text (preview, raw, `collections_search`, MCP `collection_file_read`) is limited to the
    top class (`app/api/collections.py:2518-2540`).
- ✅ Tier-aware: fact reads (except aliases), `collections_search`, preview and raw.
- ✅ **Not tier-aware:** `knowledge_search`, `knowledge.duckdb` / `agnes pull`, and the Library facets.

### C. Configuration and preconditions

All `switch_value` / `feature_enabled` keys resolve env > (`instance.yaml` ⊕ overlay) > default on every call. The
overlay cache is invalidated by file fingerprint (`app/instance_config.py:115`, `:251`). ✅ Env always wins over the
admin panel.

| Key | Default | Defined | Read | When |
|---|---|---|---|---|
| `sharepoint.enabled` | false | `app/switches.py:863` | `acl_sync:760`, `:2077`; `admin_sharepoint.py:245`; `ingest_gate.py:98`; `app/worker/kinds.py:1829/1855/1943` | per call (scheduler webhook row: at build) |
| `extraction.facts.enabled` | false | `switches.py:880` | `facts_extraction.py:723` | per call |
| `facts.enabled` | false | `switches.py:826` | `app/auth/access.py:714` (404 for all `/api/facts*`); `facts_extraction.py:740`; library, CLAUDE.md, chat | per call |
| `facts.visibility_mode` | `any_evidence` | `switches.py:845` | `facts_pg:472` | per call |
| `acl_sync.guarantee_mode` | `must_not` | `switches.py:906` | `acl_sync:1209`; `facts_pg:545`; `admin_sharepoint.py:1887` (write-time only) | per call |
| `acl_sync.max_stale_hours` | 72 (0 → 72) | `switches.py:925` | `acl_sync:1212` | per failed run |
| `acl_sync.interval_hours` | 4 | `switches.py:940` (restart) | `services/scheduler/__main__.py:431` (own resolver) | **once at scheduler start** |
| `acl_sync.sweep_interval_days` | 1 (code fallback 7) | `switches.py:975` | `acl_sync:1288` | per sweep; the row itself is fixed at daily 07:00 |
| `auth.microsoft.group_sync_enabled` | false | `switches.py:674` | gate `microsoft_group_sync.py:114` (per sign-in); OAuth scope `providers/microsoft.py:205-236` (**at import**) | mixed |
| `access_policies.*` | false | `switches.py:784` | tables only; no role in collections, facts or SharePoint | — |
| `extraction.crawler.shard_target_docs` | 5000 | `crawler.py:170-175` | per crawl | instance config |
| per scope: `access_mode` | `manual` | `admin_sharepoint.py:289`, `:413` | `acl_sync:660-673` | per call (DB) |
| per scope: `drive_id` | none (required for mirrored, 400 otherwise, `admin_sharepoint.py:1872`) | | `acl_sync:998-1026` | per call |
| per scope: `anonymize` | false | `:282` | crawler `:7021/7171/8523`; `facts.py:462`; `acl_sync:1932` | per call |
| per scope: `audience_classes` | absent | `:1982` | `src/audience_classes.py:36` | per call |
| per scope: `excluded_subtrees` | absent (sweep-written) | `acl_sync:1682-1701` | `crawler.py:3005`; `ingest_gate.py:66`; cleanup | at crawl start |
| per scope: `include_excluded_subtrees` | false | `admin_sharepoint.py:1944` | `crawler.py:3025` | at crawl start |
| per connection: `acl_site_group_map` | `{}` | `admin_sharepoint.py:~440` | `acl_sync:828` | per run |
| per connection: `acl_zones` | absent (sweep-written) | `acl_sync:1545` | `crawler.py:3288`, `ingest_gate.py:104`, `acl_sync:675-694` | per run / at crawl start |

**The minimum for `mirrored` to produce correct grants** (derived from the calls in code):

1. Postgres app-state; `sharepoint.enabled`; scheduler plus a LIGHT-lane worker, or an admin "sync now".
2. Scope row `access_mode=mirrored` with `drive_id`, and `source_scope_id` = the root drive item id.
3. App-only token able to read `/drives/{d}/items/{root}/permissions`: FullControl-level `Sites.Selected` or
   `Sites.FullControl.All` per the code (~ Graph).
4. Application `GroupMember.Read.All`, whenever Entra groups sit on the root. Without it the run *reports success*
   while groups stay empty or frozen.
5. For zones and exclusions: a unique-permission probe that actually returns `hasUniqueRoleAssignments`. Otherwise
   every child is excluded and purged (~ Graph).
6. Agnes accounts whose email equals the Graph `email` / `mail` / UPN.
7. `acl_site_group_map` for inherited libraries, which typically expose only Owners/Members/Visitors site groups (~).
   Otherwise nobody is granted.
8. Removal of admin grants and ownership on mirrored collections, and ideally login-time `microsoft_sync` disabled,
   since those memberships block revocation.
9. Not needed for grants: `facts.*`, Microsoft sign-in, group sync.

### D. Tests and verification tooling

- ✅ **Covered.**
  - Sync (`tests/test_sharepoint_acl_sync.py`): mirrored vs manual, admin-grant segregation, idempotent re-run,
    fail-soft group expansion (it *asserts* no error), case-insensitive match, suspension via **token** failure only,
    flag off, zones, shared-collection union, site-group mapping, siteUser.
  - Classifier table: `tests/test_sharepoint_acl_classify.py`.
  - Phase and PG tests: `tests/test_sharepoint_acl_phase.py`, `tests/db_pg/test_sharepoint_acl_phase_pg.py`.
  - Sweep (`tests/test_sharepoint_subtree_sweep.py`): zones, descend, `None` → excluded, dissolve, error keeps the
    previous state, retroactive purge incl. anonymized twins.
  - Crawler routing and exclusions: `tests/test_sharepoint_crawler.py:4075-4854`.
  - Ingest gate: `tests/test_sharepoint_ingest_gate.py`.
  - Facts read visibility: `tests/db_pg/test_facts_read_pg.py` (ungranted collection, unreadable edges, traversal
    stop, 404 parity, `revealed`/`restricted`, alias oracle, `all_evidence`, caller-scoped counts).
  - MCP agent scope: `tests/db_pg/test_facts_mcp_pg.py`.
  - Audience tiers: `tests/db_pg/test_facts_audience.py`, `tests/test_audience_classes.py`,
    `tests/test_api_collections.py:2564-2621`.
- ✅ **Not covered** (confirmed absent by grep):
  - sweep truncation;
  - staleness caused by a permissions-read failure, the grace-window boundary, `max_stale_hours=0`;
  - transport errors (`ConnectError`, `Timeout`);
  - alias leftovers after delete, move or purge;
  - a file moved into a zone;
  - nested-zone purge;
  - tier-awareness of `knowledge_search`, the pull manifest and the artifact download;
  - the Library facet labels;
  - guests arriving through `transitiveMembers`;
  - `microsoft_sync` memberships outliving a revocation;
  - zones after the parent scope goes manual;
  - re-confirm resetting `access_mode` / `anonymize`;
  - Slack, agent-API and delegation paths into facts or collections;
  - the window between the first crawl and the first sweep;
  - **any recorded, real Graph response** (every fixture is hand-built, e.g. `test_sharepoint_acl_sync.py:202-217`).
- ✅ **`scripts/leak_matrix.py`** (+ `docs/leak-matrix.md`, `tests/test_leak_matrix.py`) needs a live instance, a
  persona YAML/JSON and one token per persona (no admin). It is read-only.
  - Probes: catalog, `/api/query`, collection listing, `/api/collections/search` and `/api/knowledge/search` with
    literal canary strings, `/api/v1/agents`, and `/api/me/effective-access` (tables only).
  - Agent-token personas skip every collection probe.
  - **It covers R1 only.** No facts, MCP `fact_*`, aliases, edges, counts or facets, preview/raw, pull manifest or
    `knowledge.duckdb`.
  - Canary matching is literal, so an anonymized or paraphrased fact never matches.

### E. Doc vs code

Section 6 of `docs/sharepoint-acl-current-implementation.md`, row by row:

| Row | Verdict |
|---|---|
| login sync and mirroring share `entra:<oid>` | ✅ confirmed (`src/entra_identity.py:21-26`, `microsoft_group_sync.py:232`). **Add:** they share the *row* per user, and the first writer owns revocation |
| site groups mirrored when mapped | ✅ confirmed. **Nuance:** mapped to admin-chosen Agnes groups; site-group membership is never read |
| built-in pipeline never tags | ✅ confirmed (`facts_extraction.py:3375`) |
| "weekly" sweep, fallback 7 | ✅ confirmed (`acl_sync:61`, `:1274`; switch default 1). **Add:** the effective cadence is 24–48 h because of the timestamp quirk |
| `acl_sync.py:1041` "no drive_id" | ✅ confirmed stale; **line drifted to `:1013`** |
| `ingest_gate.py:4-9` external handoff | ✅ confirmed. **Also stale:** "no-op unless mirrored-scope collection" (`ingest_gate.py:33-36`, `:90-96`), while the code matches any scope (`:107-122`) |
| `extraction.enabled` docstrings | ✅ still present (`services/scheduler/__main__.py:393`, `:1235`; `app/worker/runtime.py:37`, `:224`, `:274`) |

Brief §8:

- ✅ "Turning on `sharepoint.enabled` enables it": refuted by code. It does start manual-scope `/permissions`
  snapshots, which is a Graph call that will 403 under Read consent ~.
- ✅ "The Graph delta carries ACL changes": refuted.
  - There is no `deltashowsharingchanges`, `includesecuritywebhooks` or sharing-related `Prefer` header anywhere.
  - The subscription is `changeType: updated` on `/drives/{id}/root` (`connectors/sharepoint/subscriptions.py:663-665`).
- ✅ "Audience classes give two detail levels": effectively refuted. The graph goes admin-only, and only document text
  is actually tiered.
- ✅ "Mirroring is on": code default `manual`. Instance state isn't verifiable from code.
- "Customer ratified MUST NOT": not code-verifiable, but code comments state it as fact
  (`services/scheduler/__main__.py:1044`, `ingest_gate.py:14`).
- The rest are transcript claims, not code-checkable.

New discrepancies, beyond those two lists:

- `docs/unstructured-data-permissions.md` §2 "404, never 403": the artifact download returns 403
  (`app/auth/access.py:850-854` via `app/api/knowledge_search.py:462`). That route is also grant-only, without the
  ownership rule.
- §5 "a file whose ACL differs is never ingested": it is, before the first sweep and past truncation.
- §5 "the server-side ingest gate is independent of any crawler": the built-in crawler bypasses it.
- §7 "broken-inheritance subtrees always excluded": folders become zones, and only files and unknown probes are
  excluded.
- §7 never says that a group-expansion-only failure counts as a success and therefore never suspends.
- `_zone_routes_for_scope` docstring (`crawler.py:3273-3279`): it claims files are re-homed on dissolve, but they
  aren't.
- `app/switches.py:859-860` "facts and edges use the same rule": wrong under `all_evidence`.
- `app/api/admin.py:1853` marks the `acl_sync` section as `live`, while `interval_hours` is restart-bound.
- CLAUDE.md "Agent profiles & agent-as-API": delegation binds the caller only for table row policies, not for
  collections.

### F. Where a change to file-level permissions would land (facts only)

- ✅ **Tables.**
  - Already file-keyed: `claims.corpus_file_id` (indexed), `corpus_chunks.file_id` (indexed), `corpus_file_sources`,
    `corpus_file_events`.
  - **No file key:** `fact_alias_sources` (PK `type, natural_key, corpus_id`), `fact_collection_membership`,
    `edge_collection_membership`, `fact_collection_stats`, `fact_collection_type_counts`,
    `facts_ingest_runs.corpus_ids`, `knowledge_digests.source_corpus_ids`, and the per-collection
    `DATA_DIR/knowledge/<corpus_id>.duckdb`.
  - `CorpusFile` also has no Graph origin `(drive_id, item_id)` column: the stable id is in `corpus_file_sources`, and
    paths are masked on anonymized scopes.
- ✅ **Grant model.** A `CORPUS_FILE` ResourceType with grants already exists (`app/resource_types.py:55`, `:60`,
  `:1301-1344`).
  - It is honored by preview/raw (`app/api/collections.py:2579`), the web file page (`app/web/router.py:4913`), chat
    doc-links (`app/chat/document_links.py:129`) and the Library (`app/library_model.py:1419`).
  - It is **not** honored by facts, search or pull.
- ✅ **Call sites** (grep counts, spot-checked):
  - `accessible_collection_ids` / `_accessible_corpus_ids` / `_readable_ids` / `can_access_collection`: ≈ 39 total.
    That includes facts_pg 14, router 6, collections 6, access 4, and one each in rbac, claude_md, agent_ingredients,
    library_model, document_links, sync, stack, ontology, knowledge_search.
  - Inside facts_pg: `_visibility_predicate` 18 uses, but it is **one SQL fragment**, so switching the claim check to
    `corpus_file_id = ANY(:readable_files)` is one edit. Also `_alias_readable_sql` 7, `_readable_ids` 13,
    `_audience_context` 12, `_subject_status` 9, `_visible_facts_for_corpus_cte` 6, `_visible_edges_for_corpus_cte`
    4, `params["readable"]` 15.
  - The collection-shaped pieces are `_alias_readable_sql` (needs a file column plus a backfill), the membership/stats
    candidacy in both CTE builders, `_shape_claim`'s `corpus_id in readable` (`:3084`), and the four facet /
    approximate methods.
  - SQL `corpus_id = ANY/IN`: facts_pg 24, `sharepoint_collection_consolidation_pg` 10, `corpus_chunks_pg` 8
    (`search_candidates :359`, `_any_term_candidates :601`, `list_for_corpora :277`, `count_for_corpora :325`,
    `search_by_filename :722`), `corpus_files_pg` 6, `corpus_file_sources_pg` 3, `corpus_file_events_pg` 1, plus
    the frozen DuckDB pair (5 + 3).
  - About 25 REST route templates take `{collection_id}` / `{corpus_id}`.
  - Four MCP tools take `collection_id` (`collection_get :1302`, `collections_search :1404`,
    `collection_file_read :2043`, `collections_reingest :2091`). The fact tools take none and filter in the repo.
  - `src/agent_scope_intersection.py` (collection ids + per-collection `audience_class_pins`) is collection-grained.
  - `knowledge.duckdb` packaging is one artifact per collection. Per-file ACLs would need per-ACL-set packaging or
    client-side filtering.
  - Vector and FTS ranking run in Python over the `corpus_id`-filtered candidates (`src/ingest/retrieval.py`), so a
    `file_id` filter slots in at the same place.
- ✅ **The mirroring side** is collection-grained by construction: unique files are excluded (`acl_sync:69-71`) and
  folders become zone collections (`:72-80`).
- ✅ **Delegated Graph (PR #2738)** is OPEN, not draft, not merged (updated 2026-09-25). It is **docs only**:
  - an ADR `docs/ADR-identity-forwarding-for-document-access.md` with **Status: Accepted**, meaning: enforce on
    mirrored permissions and don't forward identity;
  - a 1557-line spec marked "EVALUATED, NOT ADOPTED".
  - It was rejected over Graph reliability and unstable top-N counts under post-filtering.
  - The preferred variant had been sign-in with `offline_access` + delegated `Sites.Selected`; true OBO was ruled out.
  - It suggests shortening the mirror lag with change notifications instead.
- ✅ **What exists in code for delegated access:**
  - no OBO / `on_behalf_of` / `acquire_token_on_behalf`;
  - `jwt-bearer` only in the app-only cert assertion (`graph_client:271`) and Anthropic WIF (`app/auth/wif.py:38`);
  - the only delegated Graph use is the one-shot sign-in group read (`app/auth/providers/microsoft.py:208-225`,
    `:338-339`), and its token isn't stored;
  - per-user OAuth exists only for MCP sources (`src/repositories/mcp_sources.py:13-22`).

---

## 3. Surface matrix

| Surface | Filter used | Per-collection / per-file | Derived content that can leak | Verified? |
|---|---|---|---|---|
| REST `/api/facts/search`, `/neighbors`, `/edges`, `/{id}/claims`, `/facets`, `/type-map` | `_readable_ids` → `accessible_collection_ids` + `_audience_context` in `facts_pg` | per collection + tier (aliases untiered) | alias names from files deleted or moved out (stale `fact_alias_sources`); weak fan-out oracle | ✅ (`app/api/facts.py:137-370`; `facts_pg:499`, `:1877`) |
| MCP `fact_*` (HTTP/SSE, Streamable) | same repo, via `_facts_caller` (dict or Principal) | per collection + tier | same as REST | ✅ (`app/api/mcp/foundation_tools.py:987`, `:2157-2498`) |
| MCP/REST `collections_list`, `collection_get` | `accessible_collection_ids` / `require_collection_access` | per collection | — | ✅ |
| MCP/REST `collections_search` | `_accessible_corpus_ids` + `_document_text_visible` | per collection + tier | short page reveals that hidden tiered matches exist (weak) | ✅ (`app/api/collections.py:454-594`) |
| MCP/REST/chat `knowledge_search` (chunk leg) | `_accessible_corpus_ids` only | per collection | **tier-restricted chunk text** | ✅✓ |
| Knowledge digests (`/api/knowledge/digests*`, pull `ka_<slug>.md`) | `KNOWLEDGE_DIGEST` grant | per digest | **LLM summary of collections the reader may not read** | ✅✓ |
| File preview / raw / publish, MCP `collection_file_read` | `_readable_file_or_404`: Principal intersection, or collection access OR a `CORPUS_FILE` grant; then tier | per collection **or per file** | — | ✅ (`app/api/collections.py:2543-2767`) |
| Collections REST list/detail/files/move/reingest | `accessible_collection_ids` / `require_collection_access` | per collection | `move_file` leaves claims behind if the repoint fails (warning only) | ✅✓ |
| Web `/library/{slug}`, `/peek`, `/facts`, `/f/{id}` | admin or `can_access_collection` (+ per-file grant on `/f`) | per collection (+ file) | ≤30 s stale facts summary | ✅ (`app/web/router.py:4877-5541`) |
| `/library`, `GET /api/library`, `agnes library list`: facet menu | caller's collection set → **caller-less** `facet_top_values_for_collections` | per collection | **alias names minted in unreadable collections; ignores tiers and `restricted`** | ✅✓ |
| `GET /library/facets/{facet}?q=` | same | per collection | **same, plus an `ILIKE` oracle on hidden names** | ✅✓ |
| `/library` for an agent session | the human caller's grants, not the agent intersection | per collection | collection cards and facet labels beyond the agent's `'selected'` scope | ✅ code / ~ reachability |
| `agnes pull` manifest | `_accessible_corpus_ids` (owner ∪ grants) | per collection | — (owner-only collections are listed but their download returns 403) | ✅ (`app/api/sync.py:2659-2698`) |
| `agnes pull` `knowledge.duckdb` download | `require_resource_access(COLLECTION)` (grant only) | per collection | **full tiered text + embeddings; never recalled from laptops** | ✅ |
| Web chat | broker-minted JWT per request: user / `SessionPrincipal` / `AgentPrincipal` | per collection | whatever the principal reads; transcripts then feed corporate memory | ✅ (`broker.py:496-663`) |
| Slack DM / `/agnes` / @mention | linked user (6-digit code) or the agent owner's scope | per collection | **answer posted to the channel thread, with no audience check** | ✅ (`services/slack_bot/events.py:505-641`) |
| Telegram | — | — | none (notifications only) | ✅ |
| Agent profiles / `AgentPrincipal` (`'selected'`) | `resolve_agent_authority(agent)`, live; owner's grants ∩ scope | per collection | **shared agent answers with the owner's collections** (the caller is never intersected); scope row granted by a third-party admin survives the owner losing access | ✅✓ (`app/auth/pat_resolver.py:497-532`; `src/agent_scope_intersection.py:469-481`) |
| @delegation | child session under the caller; collections = B's owner's scope | per collection | **not caller ∩ B, not A ∩ B; B's output returns into A's turn** | ✅✓ (`app/chat/manager.py:5968-6150`) |
| Public agent API `POST /api/v1/agents/{slug}/responses` | runnable check for the caller → `AgentPrincipal` (owner authority) | per collection | same as shared agents | ✅ (`app/api/agent_runtime.py:173-316`) |
| Agent PATs | owner's plain user, only on `/api/v1/agents|sessions|jobs` | — | cannot reach facts, collections or MCP | ✅ |
| Admin credentials (stack PAT, chat sandbox, MCP OAuth) | admin short-circuit ignores `credential_surface` | all | every collection and every tier | ✅ (`src/rbac.py:282` vs `:353`) |
| Corporate memory `/api/memory` | audience / domain only | none | **document quotes laundered through chat; ~ pending items may be listed** | ✅ / ~ |
| Agent memory notebook | per agent | none | **quotes shared across the runners of a shared agent (`auto` mode)** | ✅ |
| Session facets / topics | `require_admin` | none | none today | ✅ |
| Artifacts | viewer or service-account catalog SQL | tables | ~ only through an admin-backed account | ~ |
| Content export (off by default) | none | none | tool results and chunks go to the collector | ✅ |

---

## 4. Doc corrections for `docs/sharepoint-acl-current-implementation.md` (not applied)

1. **§1 row 4:** `crawler.py:4955` → `crawler.py:4977-4992` (anonymization fail-closed). `4955` is the memory-kill
   convert branch.
2. **§2 "Subtree sweep":**
   - The cadence is daily *nominally*. Because `acl_sweep_last_full` is stamped before the walk, the effective cadence
     is 24–48 h plus the walk time.
   - Exclusion happens only after the first sweep (a new mirrored scope is crawled unfiltered).
   - A truncated walk (200 000 folders) is recorded as a full success.
   - `crawler.py:3004` → `_excluded_file :2996` / `_excluded_path_prefixes :3005`, with the fail-closed raise at
     `:3043-3047`.
3. **§2 "Subtree sweep": the purge covers the scope collection only.**
   - Zone collections (nested zones, unique files inside a zone) are never purged.
   - A file *moved* into a zone keeps its old copy in the parent. The crawl never calls `reassign_file_corpus`, and
     `rename` misses across collections.
   - Content in a newly created or dissolved zone is **not re-homed**; it goes missing until changed or
     force-reprocessed.
   - Zone `rel_path` is never refreshed after a rename.
4. **§2 "Principals":**
   - Site groups map to admin-chosen Agnes groups, and their membership is never mirrored.
   - Guests are refused only as direct grantees (and ~ probably not even then); a guest inside an Entra group is
     honored.
   - Identity is the email regardless of sign-in provider; `sso` stores the `oid`, but mirroring never uses it.
5. **§2 "Staleness":** list every non-suspending path. `transitiveMembers` failure counts as `ok`; `httpx` transport
   and JSON errors and DB errors crash before the check; scheduler down; zones-only connections.
   - Also: `max_stale_hours: 0` means 72.
   - Also: one deleted zone folder puts the whole connection into permanent failure, so all its grants are suspended
     after 72 h.
6. **§2 / §4:** the ACL sync can't revoke a membership that `microsoft_sync` or an admin wrote first into the same
   `entra:<oid>` / `sp-direct:*` group. `(user_id, group_id)` PK + `ON CONFLICT DO NOTHING`
   (`src/repositories/user_group_members_pg.py:218-236`).
7. **§2 "Audience classes":** configured through `POST …/scopes` only (the wizard never sends it, no CLI). No re-index
   gate. Document text is limited to the top class in both guarantee modes.
8. **§3 item 5:**
   - Under Read-only consent the unique-permission probe returns unknown, which the sweep treats as "exclude
     everything", followed by a retroactive purge of the scope (~ Graph). This is a destructive outcome, not merely
     "not enough".
   - Without `GroupMember.Read.All` the sync *reports success* with empty or frozen groups.
9. **§3:** add "remove admin **ownership** as well as admin grants", and "consider disabling Microsoft login-time
   group sync" (see item 6).
10. **§4 "Revocation lag":** replace "new unique-permission file or folder: until the next daily sweep" with "≈ 24–48
    h + walk time; unbounded while the sweep fails or truncates". Add that pulled `knowledge.duckdb` copies are never
    recalled.
11. **§4 "Failed group expansion is sticky":** line `acl_sync.py:1055` → `:1057`. State the consequence: `ok=True`
    and `acl_sync_last_success_at` advances.
12. **§4 new bullets:**
    - Library facet labels and typeahead bypass alias provenance, tiers and corrections (`facts_pg.py:3908-3920`,
      `:3955-4112`; `app/web/router.py:3356-3405`).
    - Knowledge digests are gated only by their own grant.
    - Shared agents, @delegation and the agent API read with the owner's collections.
    - Slack posts answers to the channel.
    - The admin short-circuit ignores `credential_surface`.
    - `move_file` leaves claims behind on a repoint failure.
13. **§4 "Not tier-aware":** add the Library facets, and state that the knowledge artifact download is grant-only
    (403, no ownership rule).
14. **§4 "Deliberate bypasses":** `include_excluded_subtrees` is honored by the crawler, but the cleanup and the ingest
    gate ignore it, so the override purges content and blocks facts ingest. The `must_not` check exists only at write
    time.
15. **§4 new:** a REST re-confirm of a scope without `access_mode` / `anonymize` resets them to `manual` / `false`
    (`app/api/admin_sharepoint.py:282`, `:289`, `:1938-1945`).
16. **§4 new:** zones survive their parent scope. They are still mirrored after the scope goes manual, and never synced
    nor suspended if every scope is removed.
17. **§5:** add that `leak_matrix.py` covers R1 retrieval only (no facts, aliases, edges, facets, pull artifacts), and
    that there are no manual trigger CLI commands, only the REST endpoints.
18. **§6 table:** `acl_sync.py:1041` → `:1013`. Add rows for:
    - `ingest_gate.py:33-36` / `:90-96` ("mirrored-scope collection only": the code checks any scope);
    - `crawler.py:3273-3279` (re-homing claim);
    - `app/switches.py:859-860` ("facts and edges use the same rule");
    - `app/api/admin.py:1853` (`acl_sync` section marked live);
    - `unstructured-data-permissions.md` §2 "404 never 403", §5 "never ingested" / "gate covers the crawler", §7
      "subtrees always excluded".
19. **Header:** the doc is dated "`main` as of 2026-09-25". PR #2738's ADR (Accepted, unmerged) decides against
    identity forwarding, so link it where federation comes up.

---

## 5. Open questions (the code can't answer these)

| Question | Who or what can answer |
|---|---|
| Every Cuesta scope's `access_mode`, `drive_id`, `audience_classes`, `excluded_subtrees`, `acl_zones`, `acl_sync_last_run` / `last_success_at` | `GET /api/admin/sharepoint/connections` on the Cuesta instance (read-only admin API) |
| Which principal kinds sit on the 00_Customers root (Entra groups, site groups, direct users, links); whether it is a Teams private-channel site | `agnes admin sharepoint acl-snapshot <id>`, **if** the snapshot `/permissions` call currently succeeds; otherwise Dylan (Cuesta IT) |
| What Graph actually returns for `/permissions` and for `$expand=listItem($select=hasUniqueRoleAssignments)` under `Sites.Selected` Read vs FullControl | a test tenant with recorded responses (no fixture in the repo is real); Microsoft docs |
| Whether Cuesta will grant `Sites.Selected` FullControl + application `GroupMember.Read.All` | Dylan |
| Existing `resource_grants` and ownership on the 00_Customers collection (Principals/Everyone); any `microsoft_sync` memberships | `/admin/access` or a read-only DB query on the instance |
| Whether Cuesta Entra tokens carry an `email` claim equal to `mail` (the UPN≠mail matching risk) | tenant configuration (Dylan) or one decoded sign-in token |
| Whether guests or contractors are Entra group members and hold Agnes accounts | Dylan / Leonard |
| How many uniquely-permissioned files and broken-inheritance folders exist under 00_Customers (the size of the "excluded rather than restricted" loss) and whether 200 000 folders per scope is enough | a sweep on a test copy, or the tenant's SharePoint admin reports |
| Whether shared agents, Slack channel answers and knowledge digests are in use at Cuesta, and who is in those channels | instance DB (`agents`, grants, Slack bindings, `knowledge_digests`) |
| Whether "existence visible, content not deducible" (R3) is the rule; the acceptable revocation window | Riley / Zach (customer), never asked |
| Northwind's permission model (site per offering, user-level sharing, sharing links) | Northwind security scoping meeting (Leonard) |
| Whether PR #2738's ADR ("Accepted": no identity forwarding) is the team's decision, given it is still unmerged | Jordan / Zdeněk |
