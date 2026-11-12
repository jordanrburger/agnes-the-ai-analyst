# SharePoint document-level access: implementation plan

> **For agentic workers:** this is a programme plan of nine slices. Before a slice is built, turn its section into a
> step-by-step plan with `superpowers:writing-plans` (slices 0 and 1 are already detailed enough), then build it with
> `/agnes-build`. Each slice ships on its own, behind the read model of §2, and ends with the end-to-end check written
> in its section.

**Goal.** Every Agnes user sees, on every surface, only the SharePoint content they can open in SharePoint. Access is
checked per document. Permission changes arrive within minutes. When a permission cannot be verified (the file is not
bound yet, or the data is older than 24 h), the content is hidden, not shown. The exceptions are the ones tables have
today, kept on purpose (design §0.1, N3–N8): an Agnes admin's browser session reads everything, runs that act as the
agent owner (schedules, triggers) read with the owner's access, and a Slack channel answer, built with the access of
the person who mentioned the bot, is posted for the whole channel.

**Design.** `docs/superpowers/specs/2026-09-30-sharepoint-document-level-access-design.md`, v7 (the "design" below;
§ numbers refer to it). Evidence: `docs/superpowers/specs/2026-10-10-sharepoint-document-level-access-validation.md`
(the "validation"). Code map with current line numbers: `2026-10-11-sharepoint-document-level-access-code-map.md`
next to this file (the "code map").

**Tracking.** GitHub #3787 (SharePoint document-level access: update design to v5 and add an e2e test plan), Linear
TEAG-90 (Role-based access to documents and data). End-to-end test plan: published artifact
https://artifacts.agnes.keboola.systems/p/BbJeUL9mokxhg-kUO3Adld17, source
`docs/superpowers/specs/2026-10-08-sharepoint-document-level-access-e2e-test-plan.md` (scenario ids S01–S29,
F01–F11 below come from it).

**Tech.** Python, FastAPI, Postgres-only app state (A3 ratchet: new tables are Alembic revisions only; each slice takes the
next free revision at build time; `main` is at `0272` on 2026-10-12), Microsoft Graph and SharePoint REST app-only with a certificate, the job queue in
`app/worker/kinds.py`.

## 1. What is verified and what is not

Verified on 2026-10-10 on the production-shaped test tenant and a local instance (validation §2):

- Finding ACL roots with `hierarchicalsharing` is exact on 1.16 M items; one full walk takes 42 min.
- A site-group membership change ends every delta cursor that carries the sharing `Prefer` values; a plain cursor is
  not affected. Hence two cursors per drive (slice 5).
- `$select` drops `sharedChanged`; the design does not use it.
- `/permissions` throttles at about 1,100 resource units per minute on a small tenant; `$batch` sub-requests need
  their own retry.
- Every `/permissions` shape on the 467 roots is mapped (design §3.2); site groups need SharePoint REST consent.
- The read predicate is fast enough when expressed as readable ACL sets joined through bindings: at production
  scale (12.7 M chunks) 2.33 s for a broad and 1.95 s for a narrow reader, against 1.39 s today.
- Today's code: an Agnes admin reads everything (kept on purpose, N5); a unique-permission file is readable by its
  folder's collection; mirrored mode deletes content and cannot be undone by switching back.
- SharePoint search does not return a file to a person who only redeemed an organization link (rechecked 9.5 h after
  redemption), while a direct reader finds it; N1 follows it.

Not verified, and where the plan checks it:

- The production tenant's rate limit and real number of roots: slice 2 measures it on the customer instance
  read-only, before the switch.
- Webhook latency at this scale is verified (32–34 s for edits, file, folder and site-group changes, both consents),
  but not how often Microsoft drops one: PR #3319 saw one missed revoke, so slice 5 keeps a 5-minute backstop.
- Custom permission levels: a level without "Open Items" built from View Items, Open, View Pages and Browse User
  Information appears as `restrictedView` and grants no download (validation E11), so the mapper's "only `read`,
  `write`, `owner` grant" rule handles it. PR #3319 saw another custom level reported as `read`, and read-only
  consent cannot read which level an entry uses. Slice 2 reads each
  site's role definitions (`_api/web/roledefinitions`); a site that defines a level without "Open Items" is flagged
  on the connection page. Decided 2026-10-13 (product owner), the same lightweight treatment as restricted site
  access: the site's content is not hidden. Agnes warns on the connection panel, in the wizard scope step and in
  the `read_model` help text that such a level may be reported by Graph as `read` and Agnes may then let its holders
  read the content. No storage, audit, migration or CLI. Hidden-membership site groups are measured (validation
  E10).

## 2. How the switch-over works (refines design §7)

Design v5 §7 hid all SharePoint content from the day its Release A deployed (superseded in v7). On an instance that uses SharePoint every day,
that would hide it for the months the later slices take. This plan keeps today's behaviour until the document model
is ready, without adding a wider path:

- **`sharepoint.read_model`**, a plain `Switch` (`app/switches.py`, no environment variable, editable in
  `/admin/server-config`, audited through the normal save) with two options: `collection` (today's rule, the default)
  and `document`. It is a migration switch with an end date: slice 8 removes it and `document` becomes the only
  behaviour. It is read in exactly one function, `src/sharepoint_access/read_model.py::current()`; a check in
  `scripts/verify_syncmap.py` refuses any other reader of `sharepoint.read_model`.
- **Two entry points decide every SharePoint read** (`src/sharepoint_access/`, slice 1):
  - `ReadScope`, a value object built once per request from the human reader. Every repository method that reads
    corpus files, chunks, claims or aliases takes it as a **required** parameter, replacing today's
    `readable: list | None` and `is_admin` pair. The scope emits **relations, not fragments**:
    `scope.readable_files(alias)` and `scope.readable_claims(alias)` return a relation per alias, a derived table
    `(SELECT … FROM claims WHERE <rule>) AS c` with its own bound parameters, so methods read
    `FROM {scope.readable_claims("c")}` instead of `FROM claims c … WHERE <predicate>`, and the filter runs before
    every cap, count and rank by construction. Where a query applies the rule to rows it already has (a derived CTE
    row, or the negated `all_evidence` check), it uses the fragment `scope.claim_visible(alias)` from the same
    scope. A `WITH … AS` CTE is not required: graph queries apply the rule to seven aliases and many already have
    a `WITH`. No caller binds `:readable`, `:tiered_hidden` or `:audience_pairs` itself any
    more. An admin with a `surface=all` credential bypasses both checks, through the same function the table
    policies use (`access_policy._is_admin_bypass`, made public in slice 1, N5). In `document` mode a non-SharePoint
    file needs today's collection grant; a SharePoint-origin file needs the predicate of design §3.6 (until slice 3:
    `FALSE`, the only stub), its audience class, and a collection grant **only** when an admin has restricted that
    collection (design §3.6 `can_read_file`). In `collection` mode the SharePoint check is the constant `TRUE` and
    every file needs today's collection grant and nothing else: the mode is exactly today's behaviour, before the
    switch and after a rollback. Today's S21 case (a file with its own permissions readable through its folder's
    collection, validation §2.6) is not a leak on the customer instance, where every user may read every ingested
    document; it is closed by `document` mode. Forgetting the scope is a type error.
  - `manifest_readable(scope, subjects)`, for content stored as a derived copy (digests, corporate memory, agent
    memory). It takes the scope, not a bare reader. A subject has one of three states: a `legacy` record (written by
    the migration that creates the store for every existing subject, N8: today's rule), dependency records (readable
    when every file is readable), or no record (not readable in `document` mode).
- **The mode is one typed field.** `ReadScope.sp_enforced: bool` is `False` in `collection` mode. Most new behaviour
  degrades to today's by itself when the SharePoint check is `TRUE`: D13 collection hiding and readable-only counts,
  O1(b) entity existence, alias provenance, Folder Reindex (`scope.can_open_folder(...)`). The few that cannot take
  the `ReadScope` and ask `scope.sp_enforced`, and these are the only mode checks outside `ReadScope`:
  1. `manifest_readable` for a subject with no record;
  2. the `agnes pull` package build and download (packages without SharePoint-origin chunks);
  3. hiding legacy alias rows without a file (slice 4);
  4. the content freshness path (slice 5): `content_managed` (a walked drive **and** `read_model.current() ==
     "document"`) decides whether a drive's content and its security-notification subscription move to
     `sp-content-delta`; it is the one job-side reader of the switch, because a job serves no reader and so has no
     `ReadScope`; slice 8 makes it "walked" alone. After a rollback to `collection` the content stream and the
     subscription return to today's path (#3449 handler, subscription without `includesecuritywebhooks`); a webhook
     secret already moved to the vault stays there and rotates in the vault;
  5. a corporate memory proposal whose dependency manifest is unknown goes to review instead of applying
     automatically (slice 6a, N6). Only in `document` mode, so `collection` mode keeps today's approval rule;
  6. a digest regeneration drops the previous output when a dependency of the previous version is no longer an
     input (slice 6a); in `collection` mode it feeds the previous output forward as today and the new version carries
     the union of both versions' files, so digest prompts on the customer instance do not change. The digest
     fingerprint also includes the mode, so every digest regenerates once at the switch.
  Slice 8 deletes `sp_enforced`, so the type checker finds every remaining use.
- **No switch guard.** `collection` mode is today's behaviour, so no state of the instance makes `document` mode
  wider than `collection`: an unclassified SharePoint file in `collection` mode follows today's rule, an old process
  serves today's rule, and a drive with no completed walk or stale data hides its content in `document` mode (fail
  closed). A guard would protect availability, not security, and would repeat the predicate's freshness logic in a
  second place. So there is no guard function, no process registry and no dedicated switch endpoint. Readiness
  (classification progress, walk status and freshness per drive, consent check) is information on the connection
  page next to the switch, and the one hard stop is a `_validate_sharepoint_section` validator in
  `app/api/admin.py` (the existing pattern) that refuses `document` while the origin classification has not
  finished. Switching back to `collection` is the rollback.
- **Runs keep the identity tables give them** (N3, N4): schedules, "run now" and inbound triggers read as the agent
  owner, a Slack channel mention (bound to an agent or not) as the person who mentioned the bot, artifact-watch runs
  as the watcher, a system job with no user as nobody.
  `resolve_human_caller` (slice 1) returns exactly the identity `src/access_policy.py` binds for tables, so the two
  sources cannot drift apart.
- **When to switch:** once, after all slices 0–7 are deployed and Run B of the whole test plan passes on the test
  tenant. No surface is then left without the document check, so nothing is hidden in the meantime; the only
  announced gap (D18) is the backfill before the first walk completes. Slices 3–5 (search, collections, graph,
  freshness) are the least that makes `document` mode meaningful, but switching earlier is not planned: the slices
  are built quickly, so a gap for slices 6 and 7 would last days and is not worth a split rollout. The switch stays
  because it lets the code reach the customer instance before the consents arrive and the first walk completes, and
  because switching back is the rollback. Corporate memory items made before the release are delivered as today
  (N8).
- **Sensitive documents come after slice 8.** A rollback returns to today's behaviour, where a collection's readers
  read every file in it. So a library whose documents not every user may read is added to Agnes only after slice 8
  has removed the `collection` mode (product owner, 2026-10-11). Until then nothing disappears for users: before the
  switch every file stays readable exactly as today.

The design's §7 text is updated in v6 to point here.

## 2a. Where new code lives

Large files do not grow: `connectors/sharepoint/crawler.py` (9.5k lines), `src/repositories/graph_pg.py`,
`app/api/admin_sharepoint.py` and `connectors/sharepoint/facts_extraction.py` only gain calls into the new modules.
A size check in `scripts/verify_syncmap.py` fails a diff that adds net lines to them; `graph_pg.py` can meet it because
its claim reads take the relation from the scope instead of adding a predicate each. Two more checks in
`verify_syncmap.py` over a diff's added lines: no new `FROM claims`, `FROM corpus_files`, `FROM corpus_chunks` or
`node_alias_sources` outside the scope module and an allow-list of internal writers; and only
`src/sharepoint_access/predicate.py`, `src/sharepoint_access/dependencies.py`, `connectors/sharepoint/access/bindings.py`
and `memberships.py` name `sp_*` tables, so the O3 move onto the source-native store changes four files plus a data
migration.

| Module | Responsibility |
|---|---|
| `app/auth/human_caller.py` | `resolve_human_caller(principal) -> HumanCaller | None`; `src/access_policy.py:578-625` and `src/source_access/principal.py:120-141` call it (the owner fallback stays an explicit parameter of the access-policy caller) |
| `src/sharepoint_access/scope.py` | `ReadScope` (with `sp_enforced`), `SharePointReader` (human caller + Entra binding + agent scope), `readable_files(alias)` and `readable_claims(alias)` relations with their parameters, `claim_visible(alias)`, `can_open_folder()` |
| `src/sharepoint_access/predicate.py` | `readable_sp_sets`, `effective_principals`, the one readability cache (keyed by reader, snapshot generation and binding version, invalidated through coordination pub/sub); the only reader of `sp_*` tables |
| `src/sharepoint_access/dependencies.py` | the dependency store `sp_content_dependencies(subject_kind, subject_id, corpus_file_id, sha256)` with a `legacy` marker, one PG-only repository, `record()`; `subject_kind` is a closed `StrEnum` (digest version, memory revision, agent memory, chat turn). SharePoint-named on purpose: the source-native design (§3.6) plans generic `provenance` on derived artifacts, so this store does not claim a generic name; at the O3 move each row becomes a `provenance` entry (connection = the SharePoint connection, object = the file) |
| `src/sharepoint_access/manifest.py` | `manifest_readable(scope, subjects)`, the SharePoint-aware reader of the dependency store |
| `src/sharepoint_access/settings.py` | one typed reader for the `sharepoint.access` section (staleness limit, refresh and reconcile intervals, rate limit), clamps and the cross-key check |
| `src/sharepoint_access/read_model.py` | `current()`, the one reader of the `read_model` switch |
| `connectors/sharepoint/access/walk.py` | first walk and background re-enumeration |
| `connectors/sharepoint/access/bindings.py` | ACL sets and bindings writes, fenced on the lease; with `memberships.py` the only writer of `sp_*` tables |
| `connectors/sharepoint/access/ancestry.py` | the one ancestry resolver (per-run cache, Graph `parentReference` walk for items the walk has not seen, depth and lookup limits from `change_scope`): `nearest_acl_root(drive_id, item_id)` (stops at the first ancestor that is an ACL root) and `left_the_scope(...)`; replaces `change_scope._AncestryWalker` and `crawler._item_left_the_collection` |
| `connectors/sharepoint/access/drive_sync.py` | `DriveSyncState`, a pure state model with explicit transitions (`on_request`, `on_page`, `on_410(cursor)`, `commit(epoch)`), unit-tested without Graph |
| `connectors/sharepoint/access/delta_job.py` | the `sp-delta` job, a thin driver over `DriveSyncState` |
| `connectors/sharepoint/access/reconcile.py` | the 3 h reconcile and the 5 min recovery dispatcher |
| `connectors/sharepoint/access/rate_limit.py` | per tenant and app, resource units, cross-process |
| `connectors/sharepoint/access/principals.py` | the mapper of design §3.2 |
| `connectors/sharepoint/access/memberships.py` | Entra and site-group snapshots |
| `connectors/sharepoint/graph_batch.py` | `$batch` with per-sub-request retry |
| `connectors/sharepoint/sp_rest.py` | SharePoint REST client |
| `app/api/admin_sharepoint_access.py` | connection access status (readiness next to the switch), webhook secret |
| user admin routes (existing) | relink of an Entra identity binding, next to the other user admin routes and the `agnes admin user` CLI: it affects every Microsoft sign-in, also on instances without SharePoint |

## 3. Decisions this plan builds

N1–N9 were decided by the product owner on 2026-10-11 (design §0.1). Their common rule: SharePoint behaves as tables
do today; where that is wider than the data's own rules, the risk is tracked for both sources in #4063 (Security: data
access wider than the data's own rules (owner-run triggers and bound Slack channels, admin bypass)), and no slice
builds a SharePoint-only restriction for it. O2, O3 and O4 were decided on 2026-10-12.

| Decision | Built | Slice |
|---|---|---|
| O1 existence | (b), decided 2026-10-10 | 4 |
| O2 consent | (b), decided 2026-10-13 after the parity test (REPORT §12.6): read-only `Sites.Selected` (site role `read`) on Graph and SharePoint plus the SharePoint change log after a `410`, with (c) as the fallback (known-set refresh, walk); was (c) on 2026-10-12 because the customer will not grant full control; two cursors keep content fresh | 5 |
| O3 store owner | decided 2026-10-12: this plan ships its own SharePoint tables (slice 2); once the source-native implementation is finished, they move onto it in a later change, not part of this plan | 2 |
| O4 Folder Reindex | (b), decided 2026-10-12: only a caller who can open the folder in SharePoint (the folder's nearest ACL root readable); counts and names per caller | 7 |
| N1 redeemed organization links | grant nothing; the connection page counts files with redeemed links and their redeemers; one log line per such entry (site id, drive id, item id, permission id, link scope, redeemers' ids) | 2 |
| N2 site collection admins | readers (the `owner` entry counts as any user grant) | 2 |
| N3 unattended agent runs | as for tables: schedules, "run now" and inbound triggers act as the owner; artifact watch as the watcher | 1 |
| N4 Slack channel answers (re-decided 2026-10-12) | as for tables: every channel runs as the person who mentioned the bot and posts publicly; no H2 hold; the bound-channel thread notice names SharePoint collections | 1, 6b |
| N5 admin access (D2 dropped) | as for tables: a `surface=all` admin bypasses the predicate; a `surface=stack` credential is filtered; admin pages unchanged | 1 |
| N6 memory auto-apply | same rule as any source; the manifest is written before the item is applied | 6a |
| N7 old chat after losing access | not filtered, as for tables (D19 dropped) | — |
| N8 corporate memory items created before slice 6a | delivered as today (audience and domain); no review flow | 1, 6a |
| N9 an entry that cannot be expanded (hidden-membership group, unknown role or shape) | grants nobody, the rest of the ACL set still counts; counted on the connection page; one log line per entry (site id, drive id, item id, permission id, entry kind, principal, reason) | 2 |

## 4. Slices

| # | Slice | Ships | Depends on | End-to-end check | Size |
|---|---|---|---|---|---|
| 0 | Stop mirrored mode from deleting content | refusal of `access_mode: mirrored` | — | switch refused on the local instance | S |
| 1 | Read foundation | human caller (same identity as tables), `sp_origin`, `ReadScope` with `sp_enforced` on every read method (admin bypass as for tables), the dependency store with `legacy` records, `manifest_readable`, `read_model` switch (stays `collection`) | — | in `document` mode nobody sees SharePoint content except a `surface=all` admin; `collection` mode unchanged | L |
| 2 | Permission store and discovery | tables, rate limiter, SharePoint REST client, mapper, first walk, membership snapshots | 1 | 472 ACL sets `ok` on mirror-a (467 roots, 3 fixture roots, `C/c-notes.docx` (unique since 2026-10-12 for S28), the drive root); persona snapshots equal SharePoint and Entra; the N1 and N9 counts and log lines (S27, S28 data part) | L |
| 3 | Predicate on search and collections | `readable_sp_sets`, converted text surfaces, readiness on the connection page | 2 | S03, S06, S07, S08 (text), S21, F01; latency within budget | L |
| 4 | Fact graph and aliases | per-file graph visibility, alias provenance by file, readable facets | 3 | S01, S04, S08 step 3, S23 | L |
| 4b | Library facets by ACL set | `node_collection_acl_membership` (fact counts per collection and ACL set), kept by Postgres triggers on `claims`, `sp_file_bindings` and `corpus_files`; exact per-reader facets, typeahead and fact count | 4 | S04; leak matrix equal to main in both modes; responses equal to the exact claims scan on the 1M bench | M |
| 5 | Freshness | `sp-delta` with two cursors, webhook generation, recovery, reconcile, `410` path, staleness | 2 | S10–S15, S19, S22, F02, F03, F07–F09 with timings | L |
| 6a | Derived content | digest, memory and agent-memory manifests, manifest before auto-apply, pull | 3 | S05, S29 | M |
| 6b | Chat runtime | per-turn marks, delegation, builder warning and channel notice | 3 | S02, S09, S20, S24, F04, F11 | M |
| 7 | Folder Reindex | O4(b) | 3, 5 | S16, S17, F05, F10, F12 | M |
| 8 | Retirement | zones, mirrored mode, sweep, old keys, `read_model` | all, plus the customer on `document` for 2 weeks | upgrade test on a clone | M |

Slices 0 and 1 can be built in parallel; 2 follows 1 (it reads `sp_origin`). 4, 6a and 6b follow 3; 4b follows 4; 5 follows 2 and can run in parallel with 3; 7 follows 3 and 5.

## 5. Shared end-to-end environment

Every slice's check runs on the same environment, built during the validation and described in validation §1:

- **Tenant fixture** on mirror-a: `Documents/zz-acl-analysis-2026-10-10/` (A, B, C, 8 files), group `e2e-G-proj`,
  eight licensed personas. Recorded in the tenant record (`.scratch/sharepoint-tenant/tenant.md` in the main
  checkout). The trial ends 2026-10-29; slice 1 moves the fixture builder into the repo (below) so it can be rebuilt
  on the next tenant with the `sharepoint-test-tenant` skill.
- **Instance**: a local instance from the slice's branch, with its own database and data directory (the validation's
  `start-agnes.sh` pattern), connection with the `sp-crawler` certificate, the fixture ontology (it must define a
  `client` type so the Library facets can be checked, S04).
- **Oracle**: the inventory table of the test plan's appendix, cross-checked by a delegated content download per
  persona and file (validation §2.7).
- **Probe**: `scripts/leak_matrix.py`, extended in slice 1 with the graph probes of PR #2702 ("Probe the knowledge
  graph in the leak-matrix sweep") and a SharePoint persona profile. It must return the inventory's expected set for
  every persona on every converted surface.

Cross-cutting rules for every slice: no comments in code; new settings are `instance.yaml` keys declared in
`_KNOWN_FIELDS` and read on every call; secrets in the vault; new repositories Postgres-only through the `*_repo()`
factory; a `changelog.d/` fragment per user-visible change; user docs under `app/user_docs/` in the same PR; audit
posture and catalog entries for new routes; GLOSSARY.md for new user-visible terms (ACL set, binding, read model).

---

## Slice 0: stop mirrored mode from deleting content

**Why.** On today's code, switching a scope to `mirrored` deletes every file of the scope and switching back does not
restore them (validation §2.6, #3633 "SharePoint unique-permission probe always answers unknown"). The fix PR #3822
was closed unmerged. The document model replaces mirroring, so the safe fix is to stop new switches now.

**Tasks.**

1. **Refuse `mirrored` on every write path** (`app/api/admin_sharepoint.py`): `ConfirmScopeBody.access_mode` (:289),
   `BulkScopeBody.access_mode` (:413), the bulk set-mode body (:434) and its handler (:2455). A request asking for
   `mirrored` on a scope that is not already mirrored answers `409 mirrored_mode_retired` with a message that names
   the document model. A scope already mirrored keeps working; switching it to `manual` is still allowed.
   - Test (extend `tests/test_admin_sharepoint_scopes.py` or the owning test): confirm, bulk-add and set-mode with
     `mirrored` → 409; an existing mirrored scope can be set to `manual`; `manual` confirms unchanged.
2. **CLI and wizard text**: `cli/commands/admin_sharepoint.py` `scope set-mode` help (:91) and the wizard's mode
   control say mirrored mode is not available and why. User docs page for SharePoint scopes updated.
3. **Stop the sweep on scopes that are already mirrored.** The subtree sweep is what excludes and purges files, and
   with the dead probe it can only do harm. It runs only as the `sharepoint-subtree-sweep` job (`run_subtree_sweep`,
   `acl_sync.py:2036`): remove its `daily 07:00` schedule row and refuse its manual trigger (`POST …/subtree-sweep`
   → `409 subtree_sweep_retired`), and make the job kind a no-op for jobs already queued. Existing exclusions stay as they are (nothing is
   re-ingested or deleted); the group-grant part of the ACL sync keeps running until slice 8.
   - Test (bug replay of the validation's purge): the trigger answers 409, and a mirrored scope's files are not
     touched by an ACL sync run.
4. **`inheritedFrom` by key** (`connectors/sharepoint/acl_sync.py:450`): `"inherited" if "inheritedFrom" in perm
   else "direct"`. Test: an entry with `inheritedFrom: {}` is inherited.
5. Changelog fragment (`### Fixed`): switching a scope to mirrored mode is refused, and the subtree sweep no longer
   runs, because both removed the scope's documents.

**Check.** On a local instance with one manual scope: `POST …/scopes` with `access_mode: mirrored` → 409 and the
scope's files are untouched; `scope set-mode … manual` on a seeded mirrored scope works; `POST …/subtree-sweep` →
409, and a scope seeded as mirrored keeps all its files through an ACL sync run (the validation's purge does not
repeat).

---

## Slice 1: read foundation

**Goal.** Every read of corpus files, chunks, claims, aliases or derived copies goes through `ReadScope` or
`manifest_readable`, and in `document` mode the answer for SharePoint-origin content is "no" until slice 3 adds the
predicate. Nothing changes in `collection` mode.

**Tasks.**

1. **Human caller** (`app/auth/human_caller.py`): `resolve_human_caller(principal)`:
   - interactive user or user PAT → that user;
   - `AgentPrincipal` → `caller_user_id`, never the owner; `None` caller → no caller;
   - agent PAT → the issuing user, with the agent's scope as an extra restriction;
   - schedules, "run now" and inbound triggers → the agent owner, and artifact-watch runs → the watcher, exactly as
     `src/access_policy.py::_resolve_identity` binds them for tables today (N3; `app/api/agent_schedules.py:461-470,
     628-640`, `app/api/agent_triggers.py:781-850`, `app/artifacts/watch_delivery.py`);
   - a Slack channel mention, bound to an agent or not → the person who mentioned the bot, as an `AgentPrincipal`
     caller when the channel is bound (N4; `services/slack_bot/events.py` `_handle_mention`);
   - a system job with no user behind it → no caller.
   `src/access_policy.py:578-625` and `src/source_access/principal.py:120-141` are rewritten to call it in the same
   PR. Test: one table-driven test over every principal kind, including an `AgentPrincipal` whose caller is `None`
   (security property).
2. **Origin column and backfill.** Migration (next free Alembic revision): `corpus_files.sp_origin` (`non_sharepoint`, `sharepoint`),
   default `non_sharepoint`. It holds only the origin, never the binding state; whether a file is bound is
   derived from its `sp_file_bindings` row (a `LEFT JOIN` for the connection page counts), so no bind, unbind or
   rebind ever updates two tables. A resumable backfill job classifies: a file whose
   `corpus_file_sources.source_stable_id` starts with `graph:` → `sharepoint` (also when its collection is not a
   SharePoint scope: ambiguous, fail closed); the rest stay. Its completion is the one hard stop for switching to
   `document` (§2). The value only ever moves from `non_sharepoint` to `sharepoint`, never back: the crawler
   (`_Ingestor.ingest`, `crawler.py:3486`) and Folder Reindex set `sharepoint` on every write, also when they update
   a row an upload created (a path match); an upload never sets a SharePoint value, even with caller-supplied
   `source_stable_ids` (`app/api/collections.py:1714-1733`), and never clears it, so an upload that replaces a
   SharePoint file keeps the SharePoint gate (fail closed). The frozen DuckDB twin gets a
   stub for method parity only. Test (data transform, security property): scope collection, moved out, an upload with a fake `graph:` id, a crawl
   that updates an uploaded row, an upload that replaces a SharePoint file.
3. **`ReadScope`** (`src/sharepoint_access/scope.py`): built once per request (a FastAPI dependency and an MCP helper)
   from the human caller, the collection grants (today's `accessible_collection_ids`) and `read_model.current()`. It
   replaces `readable` and `is_admin` on every read method listed in the code map (§1, §2.1–§2.4, §2.11, §2.12):
   `corpus_chunks_pg` (all candidate legs, filename, counts, embeddings), `corpus_files_pg._filter_clause` and
   `count_by_corpus`, `match_filenames`, every `graph_pg` read method, Library facets, `count_under_folder`. Methods
   read from `scope.readable_files(alias)` / `scope.readable_claims(alias)` (§2), which replace `_visibility_predicate` and
   `_alias_readable_sql` and their hand-bound parameters; the filter is therefore before any `LIMIT`, count or rank.
   An admin with a `surface=all` credential gets "all" for both parts through `access_policy._is_admin_bypass`, made
   public in this PR so the scope calls the table check and does not copy it; a `surface=stack` credential is
   filtered (N5). `sp_enforced` and the residual mode checks listed in §2 are listed in the PR description.
   Also under the scope (found while planning the slice, 2026-10-12): `revealed` corrections pass only the
   collection part, never the SharePoint part; the admin fast paths that read membership and stats tables run only
   when `scope.unrestricted`; and admin routes that return SharePoint content or names (access picker search,
   access overview, ontology chunk text, graph corrections, ingest runs and natural keys, memory domains) filter a
   `surface=stack` admin in `document` mode, as N5 says. Pure status counts on admin pages stay unfiltered and are
   listed in #4063. The bypass comes only from the authenticated request; an internal caller that loads a user row
   itself never bypasses.
4. **`manifest_readable` and the dependency store** (`src/sharepoint_access/dependencies.py`, PG-only table
   `sp_content_dependencies`, temporary until the O3 move onto the source-native `provenance`; reader in
   `src/sharepoint_access/manifest.py`): the readers of digests, corporate memory
   (delivery funnel and its bypassing readers) and agent memory call `manifest_readable(scope, subjects)`. The
   migration that creates the store writes a `legacy` record for every existing digest version, memory revision and
   agent memory note, so the reader has one rule: `legacy` → today's rule (N8), dependency records → every file
   readable, no record → not readable when `scope.sp_enforced`. "Recorded, no dependencies" is written only for the
   gated kinds; chat turns store positive marks only, because a chat turn is never gated on read (N7). Packages are
   built in their final form in slice 6a; nothing interim is built here, because the switch flips only after
   slice 7.
5. **Guards that keep it so.**
   - Three checks in `scripts/verify_syncmap.py` over a diff's added lines (§2a): no `FROM claims`, `FROM
     corpus_files`, `FROM corpus_chunks` or `node_alias_sources` outside the scope module and an allow-list of
     internal writers (`claims_count_by_file` and the like); no reader of `sharepoint.read_model` outside
     `read_model.current()`; no `sp_*` table outside the three named modules.
   - Leak tests per surface family against a seeded database (security property): in `document` mode a reader and a
     `surface=stack` admin get no SharePoint-origin row, a `surface=all` admin gets all. `collection` mode is today's
     code; the leak matrix run of the check below verifies it, with no second set of tests.
   - `scripts/leak_matrix.py` gets a SharePoint persona profile (the eight personas and the fixture inventory) and the
     graph probes of PR #2702. The fixture builder of the validation moves to `scripts/sharepoint_fixture/`,
     tenant-guarded, so the fixture can be rebuilt on a new tenant.
6. **`read_model` switch** (`app/switches.py`, options `collection`, `document`, no environment variable), read only
   by `src/sharepoint_access/read_model.py::current()`; the `_validate_sharepoint_section` validator refuses
   `document` while the origin classification has not finished (§2). Changelog fragment; GLOSSARY entries for "read
   model", "SharePoint origin", "ACL set", "binding".

**Check.** Local instance on mirror-a with the fixture, Run A grants. `collection` mode: the leak matrix equals the
validation's Run A (validation §2.6). Switch to `document` in `/admin/server-config` after the classification has
finished: every persona gets zero SharePoint rows on every surface, `p-admin` too with a `surface=stack` PAT, while
`p-admin`'s browser session reads all; a non-SharePoint upload stays visible to its readers. `verify_syncmap.py`
fails on a diff that adds a `FROM claims` outside the scope module.

---

## Slice 2: permission store and discovery

**Goal.** Agnes knows, for every ingested SharePoint file, which ACL set it is bound to, what that ACL set says, and
which principals each signed-in user holds. Reads do not use it yet.

**Tasks.**

1. **Schema** (Alembic revisions after slice 1's, PG-only): `sp_drives` (two cursors, `delta_synced_at`, `delta_status`,
   `content_synced_at`, `requested_gen`, `completed_gen`, `lease_epoch`, `binding_version`), `sp_acl_sets`,
   `sp_acl_set_principals`, `sp_file_bindings`, `sp_site_policies` and principals, `sp_membership_snapshots`
   (subject, generation, status, completed_at) and members, `sp_site_group_snapshots` and members. Shapes as design
   §3.3 and §3.5. Repositories through the factory; DuckDB answers `RequiresPostgresBackend`.
2. **Graph client**: a header parameter for `Prefer` in `connectors/sharepoint/graph_client.py`; `$batch` with
   per-sub-request status and `Retry-After` retry in `graph_batch.py` (validation §2.3); transport errors normalised
   like `_graph_write` (:1194-1199); token refresh for long jobs (reuse `crawler.GraphAuth`).
3. **Rate limiter**: per tenant and app, across processes (`app/coordination/`), counted in resource units
   (`/permissions` 5, delta and list pages 2), with reserved capacity for ACL and membership work. The rate is a
   setting (`sharepoint.access.rate_limit_ru_per_minute`, default 1,000, below the measured 1,100) and adapts down on
   `429`.
4. **SharePoint REST client** (new, `connectors/sharepoint/sp_rest.py`): certificate token for the
   `https://<tenant>.sharepoint.com` audience, site groups and members (`AadObjectId.NameId` as the oid, validation
   §2.3), restricted-site-access policy read. A `403` on a group with hidden membership makes that group grant nobody
   (N9); the ACL sets naming it stay usable.
5. **Principal mapper** (`connectors/sharepoint/access/principals.py`): exactly the table of design §3.2 (v6). Any
   other shape, an unknown role, or a site group whose members answer `403` grants nobody (N9); the ACL set stays
   usable, the entry is counted for the connection page and logged once with site id, drive id, item id, permission
   id, entry kind, principal (group id or login claim) and reason. Test (data transform): one table-driven test over
   the rows of design §3.2, built from the shapes the validation saved (`e3_perms.json`, scrubbed of names).
6. **First walk** (`sp-acl-walk` job, per drive): token for the `content_cursor` and the `acl_cursor` taken with
   `token=latest` **before** the walk; full `acl_cursor` enumeration with the four `Prefer` values, rows deduplicated
   by id; the root row must carry `shared` (positive control, else the walk fails); every `shared` row's
   `/permissions` read through the limiter; ACL sets written, each with `parent_acl_set_id` (the nearest ancestor
   root's set), so "a root lost its own permissions" later rebinds its subtree with one `UPDATE … WHERE acl_set_id =
   :old`; bindings for every ingested file by `(drive_id, item_id)` to `ancestry.nearest_acl_root()`. Site scopes get
   their drive from the walk (design §1 v6).
7. **Membership snapshots** (`sp-membership-refresh`): for every user with an `sso` binding (bound at their first
   Entra sign-in; afterwards refreshed every 3 h whether they use the web, a PAT or MCP), `transitiveMemberOf`,
   `ownedObjects` and `accountEnabled` (Graph `User.Read.All`; ids only, group names are not needed, design §6); per site, the group snapshot.
   Atomic replacement, generation and status; a failed page keeps the last complete snapshot in use and records the
   attempt as `failed` (shown on the connection page; the snapshot stays valid until the staleness limit).
8. **Identity hardening** (`app/auth/providers/sso.py:391-418`): a sign-in from another tenant or provider no longer
   replaces the binding silently; it is refused and an admin relinks (audited, drops snapshots). Relink is a user
   admin route next to the existing ones, with an `agnes admin user` CLI command, not a SharePoint route: it affects
   every Microsoft sign-in.
9. **Connection page**: per drive the walk status, counts of ACL sets by status, the count of ignored permission
   entries (N9), the number of files with redeemed organization links and of their redeemers (N1, each logged with
   site id, drive id, item id, permission id, link scope and the redeemers' ids), the consent check (which of the
   needed permissions answer), and readiness for the switch: classification progress, walk status and freshness per
   drive.
10. **Consent check before the switch on the customer instance** (read-only): run the walk against one library on
    the customer's tenant from a staging instance, to measure its real rate limit and root count.

**Check.** On mirror-a: the walk finishes in about 45 min; 472 ACL sets (467 + 3 fixture + `C/c-notes.docx`, unique since 2026-10-12 for S28, + library root), 0
`partial`; every fixture file is bound to the ACL set the inventory names; the eight personas' snapshots equal Entra
(`transitiveMemberOf`) and SharePoint REST (Members group). The limiter keeps sub-request `429`s below 5 % and the
job never fails on them. Remove `e2e-p-direct` from `A/unique.xlsx` with the job paused: the next walk changes that
ACL set's version.

---

## Slice 3: predicate on search and collections

**Tasks.**

1. **`readable_sp_sets(reader)`** as design §3.6 (v6): readable ACL set ids from fresh drives and sets, the reader's
   `effective_principals` (empty for no binding, a disabled account, no complete snapshot, or a complete snapshot
   older than the staleness limit), the site policy conditions. The
   surface predicate joins `sp_file_bindings` on the file and `binding_state = 'verified'` and `acl_set_id` in the
   readable sets. This replaces slice 1's `FALSE` inside `ReadScope`, in one place. One cache in
   `src/sharepoint_access/predicate.py`: invalidated through coordination pub/sub, and in any case at most 60 s old
   and never older than the earliest input expiry, so a lost invalidation costs at most a minute; the Library's `collection_graph_summary` cache (`app/web/router.py` ~:3991) keys on its generation or
   goes.
2. **Register it** for: knowledge search (all legs), collections list (D13: a collection appears only when the reader
   reads ≥1 document in it, and counts count readable documents), collection detail, file list and count, preview,
   raw, publish, collections search, chat document links. The audience-tier check moves into SQL for knowledge search
   (H7).
3. **Index.** The covering partial index `sp_file_bindings (acl_set_id, corpus_file_id) WHERE binding_state =
   'verified'` (validation §2.5: narrow reader 2.71 s → 1.95 s at production scale). No plan-shape test: the planner
   picks other plans on small data, so such a test checks the planner, not the code. The latency check below at
   production scale is the verification, and the relation-emitting scope makes "filter before the cap" structural.

**Check.** On the test instance only (the customer instance switches after slice 7, §2). Fixture on mirror-a after
slice 2's walk, `document` mode:

- S03, S06, S07, S21 pass for the text surfaces; S08's text part: `p-admin` reads everything in a browser session
  and nothing with a `surface=stack` PAT; F01: `p-nosso` (no `sso` binding) sees nothing.
- Latency: knowledge search for a common term stays within 2× today's for a broad and a narrow reader (measured at
  production scale: 1.7× and 1.4×, validation §2.5); re-measured on the customer's data before the switch.
- The connection page shows a drive with no completed walk as not ready; in `document` mode its files are hidden
  (fail closed).

---

## Slice 4: fact graph and aliases

**Tasks.**

1. Every claims read in `graph_pg.py` (code map §2.4 lists all 30 methods) reads the relation
   `scope.readable_claims(alias)` (or `scope.claim_visible(alias)` on rows it already has) instead of `FROM claims` plus `_visibility_predicate` (`graph_pg.py:1900`), which is
   deleted with its hand-bound parameters (20 call sites). The relation carries the per-file predicate for
   SharePoint-origin files and the admin bypass of `ReadScope` (N5), so each method is filtered before its cap by
   construction and `graph_pg.py` shrinks.
2. O1(b): an entity with no readable claim stays `404` like an unknown id; `revealed` never makes a SharePoint-only
   entity exist and never projects SharePoint-bound claims (`_reattach_correction` :5587 included).
3. `node_alias_sources.corpus_file_id` (migration, PK change, consolidation upsert, the DuckDB migration script):
   alias writes record the file; deletes and replaces remove the file's alias rows in the same transaction as its
   claims and delete aliases left without a source (code map §2.4 lists the five delete paths). Legacy rows without
   a file are hidden for SharePoint collections when `scope.sp_enforced` (a residual mode check listed in
   §2) until re-extraction (a backfill job re-runs fact extraction per collection, budgeted).
4. Superseded by slice 4b: do not build `node_file_membership`. Original text: Library facets and typeahead: labels from aliases with a readable file source; counts from readable claims with
   tiers and `wrong`/`restricted` corrections. The per-collection membership tables cannot express per-file access:
   add per-file membership (`node_file_membership`), and make one writer at ingest maintain it and
   `node_collection_membership` together (or turn the collection table into a view over it).

**Check.** S01 (O1(b): `p-none` gets no hit and `404`), S04 (with the fixture ontology's `client` type), S08 step 3
(a `revealed` correction does not show Orvantis to `p-none`), S23 (single-source alias gone) and a new case: an
alias that only one deleted file carried disappears while its entity stays through other files.

---

## Slice 4b: Library facets by ACL set

Delivered by #4362 (PR #4537). It replaces the per-file membership that slice 4 task 4 proposed
(`node_file_membership`): counting per file did not scale, so facts are counted per collection and ACL set instead.

**Tasks.**

1. Table `node_collection_acl_membership (corpus_id, acl_set_id, fact_id, documents_count)`. Key `0` stands for
   files that are not SharePoint-origin; a SharePoint file counts under its verified ACL set and not at all
   while it is not verified. Only claims without an audience count; a collection where the reader has audience
   classes falls back to the exact claims scan for that collection.
2. Postgres statement triggers keep the table in the same transaction as every write to `claims`,
   `sp_file_bindings` and `corpus_files` (a row trigger before a file delete, and on truncate), so the table
   cannot drift from the claims, also through cascades, consolidation and ad hoc SQL. Python write paths are
   unchanged.
3. Locks: a shared advisory lock per collection for claim writes, an exclusive one for binding and file
   changes, and an exclusive lock per file bucket (64 buckets per collection) for claim writes, all taken in one
   sorted order. The multi-file ingest path takes its locks up front. Writes to the three tables are refused
   outside READ COMMITTED.
4. The migration fills the table in one transaction. `POST /api/admin/graph/stats/rebuild` rebuilds it.
5. Readers in `document` mode count from the table; `collection` mode emits the same SQL as before.

**Check.** S04; the leak matrix equal to main in both modes; responses equal to the exact claims scan on the 1M
bench; an equivalence test against a full recompute and concurrency tests in both orders.

**Measured cost** (1M bench, also in `collection` mode): about +0.8 ms per single-row claim insert (0.78 ms of
it fixed per statement, 56 µs per row), 1.9× for a 100k bulk insert, 2–3× for an ACL set change, about +27 µs
per `corpus_files` update, about 15 s backfill per 2.4M claims while writes wait.

**Follow-up.** Batch claim inserts per file, so the fixed per-statement cost is paid once per file.

---

## Slice 5: freshness

**Tasks.**

1. **`sp-delta` job per drive** (`delta_job.py` driving `DriveSyncState` from `drive_sync.py`). It never runs a full
   re-enumeration itself: that is the separate `sp-acl-walk` job of slice 2, so a 42-minute walk never holds up
   content. The lease is exclusive: a second `sp-delta` for the same drive (webhook, dispatcher, reconcile) exits at
   once while the lease is live, and the generation counter carries its request. The epoch only fences a worker
   whose lease expired: each page's effects and the cursor move are one transaction conditioned on the epoch, so a
   fenced-out worker's page rolls back whole. It takes the lease (`lease_epoch += 1`), loops on `requested_gen` (design §5.3), reads
   the `content_cursor` (downloads, moves, deletes; honours `extraction.webhook_min_interval_s`) and the
   `acl_cursor` (roots and bindings, processed at once), then **verifies the drive's `unverified` bindings**: each
   is bound to `ancestry.nearest_acl_root()` and set `verified` under the lease, fenced on the epoch like a page.
   This is how files written without the lease (Folder Reindex, slice 7) become visible: they already exist in
   SharePoint, so they do not appear in a delta page. It then commits both cursors and `completed_gen`. The in-scope
   filter moves to `connectors/sharepoint/access/ancestry.py` (`left_the_scope`), which replaces the
   `change_scope._AncestryWalker`.
2. **Rows of the `acl_cursor`**: a re-sent row with `shared` → read its `/permissions` (new ACL set version); without
   `shared` and previously a root → its subtree re-binds to the nearest ancestor root with one `UPDATE … WHERE
   acl_set_id = :old` through `parent_acl_set_id`; a moved item or folder → re-bind it and its subtree (enumerated
   by folder delta, roots found by `ancestry.nearest_acl_root()`). Never depends on `sharedChanged` (validation §2.2).
3. **`410` on the `acl_cursor`** (rewritten in slice 5 for the change log, design §3.3 v7): re-seed with
   `token=latest` and refresh site groups; read the SharePoint change log from the last good cursor and re-read only
   the changed items; on a library- or web-level row refresh the known sets (path phase first) without a walk; on any
   other fallback refresh the known sets and queue a walk. A walk runs only for the first baseline, after such a
   fallback, and daily as a safety net (`walk_trigger` records why). `410` on the `content_cursor`: full listing with
   removal by absence.
4. **A 5-minute `acl_cursor` read per drive, as a backstop.** Security webhooks arrived in about 30 s for every
   change measured, site-group membership included (validation §2.2), but PR #3319 saw one revoke without a
   notification. The recovery dispatcher row also bumps `requested_gen` of every drive whose `acl_cursor` has not
   been read for 5 minutes. A read with no change costs one request (0.5 s measured), so
   288 requests per drive per day.
5. **Removal by absence** keyed on the binding's `(drive_id, item_id)`, through `ancestry.left_the_scope()`, which
   replaces `crawler._item_left_the_collection` (`crawler.py:6630`); `access/` never imports the crawler.
6. **Webhook** (`app/api/sharepoint_webhooks.py`): verifies, does `requested_gen += 1`, enqueues `sp-delta`; the
   secret moves to the vault (`sharepoint/<connection_id>/webhook_secret`, write-only admin endpoint, CLI, no MCP);
   subscriptions created with `includesecuritywebhooks`; a drive with no cursor yet gets both cursors seeded with
   `token=latest` (no history, no re-enumeration). Existing subscriptions lack `includesecuritywebhooks`, so the
   release recreates every one of them once through the existing ensure path (`connectors/sharepoint/subscriptions.py`:
   delete, then create), else permission changes would wait for the 5-minute backstop. Recreating a subscription
   touches only the notification channel: it never resets or re-seeds an existing cursor and enqueues no crawl, so
   nothing is downloaded, converted or sent to fact extraction again. The #3449 handler cursor
   (`webhook_delta_cursors`) and the held-cursor logic go.
7. **Recovery dispatcher** (scheduler row every 5 min) and **reconcile** (every 3 h: content catch-up, failed-item
   replay, orphan probes). The dispatcher also queues the ACL set refresh of a drive when one indexed query finds a
   set past `fetched_at + refresh_interval_hours` (the refresh then reads every set due with jitter); a set whose last
   attempt failed is retried after a 10-min backoff, and so is a membership user (both retry on the next run after
   the failure: ACL ≤ 15 min, membership ≤ 15 min). Changed in slice 5's e2e
   (2026-10-13, F02): with the refresh only on the reconcile, sets went stale when refresh × 1.2 + reconcile ≥ max
   age, and content stayed hidden for up to a reconcile interval after a Graph outage ended.
8. **Staleness**: the `sharepoint.access` section read by `settings.py`: `max_age_hours` (24, clamped 1–72),
   `refresh_interval_hours` (2), `reconcile_interval_hours` (3), with the cross-key check (refresh + jitter + the
   5-min dispatch < max age) in one place.
   **Bounds** (agreed in slice 5's e2e, 2026-10-13). Detection is the webhook (measured 29–33 s) or the 5-min
   backstop. A permission change the ACL delta reports, and a file moved under other permissions (including into a
   new root during a `410` gap), is applied right after detection (measured about 35 s end to end). A change that
   costs a `410` (read-only consent, O2: a folder, library or web permission change) is applied by the full refresh,
   whose first phase reads only the sets on the path of served files (ancestor folders, roots above bound files, the
   drive root) and commits them before the rest: detection + `path_sets` × 5 RU / `rate_limit_ru_per_minute` + about
   10 s (mirror-a: 475 reads in 2 min 12 s for the whole refresh). **O2 limit for a newly broken folder**: such a
   folder is found by whichever of the two `410` paths finishes first, so the bound is detection + min(phase-1 reads
   × 5 / rate + ~10 s, the walk's listing (~45 min per million items) + its permission reads). The crossover is about
   9,000 path folders at the default 1,000 RU/min. Worked example, a production library measured read-only on
   2026-10-08: one drive, ~970k items, 329k served files in 66k path folders (median depth 8-9, max 16), 388 roots.
   Reading the ancestor folders would take ~66k × 5 / 1,000 ≈ 5.5 h, longer than the walk's listing, so the refresh
   leaves them to the walk (`ancestors_left_to_walk`) and a newly broken folder is applied by the walk (~45 min); a
   change on one of the 388 known roots is applied within detection + ~2 min.
   **Change-log fast path** (approved 2026-10-13 after the parity test with Graph + SharePoint `Sites.Selected` read):
   on a `410`, `sp-delta` reads `POST _api/site/getchanges` from the last good cursor's ticks (permission flags only),
   maps the changed list items to drive items and re-reads `/permissions` only for them, inline on LIGHT (≤ 120
   items, ≤ 50 s per run, continuation with the token). Measured on mirror-a: a folder grant applied 34 s after the
   change with 5 log rows and 1 permission read. It falls back to the path phase, and queues the walk, on a
   library- or web-level row, more than 120 items, an HTTP error, an unmappable item, an unrecognised row or a
   failed read (`walk_trigger = changelog_<reason>`). SP group membership is not in the app-only log and stays on
   the membership chain. When the log succeeds no walk is queued; instead the dispatcher queues a walk for any
   drive with no completed walk in 24 h (`walk_trigger = daily`), which catches what the log does not show. Daily
   walk cost: listing pages (1,000 items each) + one `/permissions` read per root; mirror-a 1.16M items: 1,189
   requests, 4,704 RU, 47 min (mirror-a walk stats, 2026-10-13); the production library above (production aggregates
   2026-10-08: ~973k crawled items in its one drive, 388 + 79 = 467 roots across its two connections on that drive):
   ~4,100 RU and ~40 min a day. Every refresh and continuation runs at
   most ~1 min and continues in a new run of the same priority (path phase priority 10). The status shows `path_sets`
   of the last full refresh, so an admin sees which side of the crossover a drive is on. The content stream keeps
   today's `extraction.webhook_min_interval_s` guard, so a content-only change (an edit, a new file, a move out of
   every scope) is applied within `webhook_min_interval_s` + about 15 s of the previous content read.
9. **The crawler's fast path** stops using the shard planner and folder-delta targets; full crawls and shards stay
   for the reconcile and first load. Failed-item replay moves to the reconcile.

**Check** (mirror-a, webhook through a tunnel to the local instance, timings recorded):

- S10 file permission removed: hidden for `p-direct` within 5 min.
- Subscriptions that existed before the release are recreated with `includesecuritywebhooks` (listed on the
  connection page), and a permission change on an old connection arrives by webhook.
- S12 folder permission changed on an existing root (`B/`): within 5 min with the full-control app (the folder row
  is re-sent). With the read-only app, the customer's consent (O2), the `acl_cursor` `410`s; `B/` is a known root, so the immediate refresh applies
  the change within 5 min; the background walk finishes in about 45 min, and a file edited elsewhere during it is
  searchable within 5 min. A **new** root created during a `410` gap is applied when the walk reaches it (≤ 45 min
  on this library).
- S25 site-group change: add `p-none` to the Members group → the webhook (about 30 s) or at the latest the
  5-minute read finds the `410`, the refresh runs, `p-none` reads `A/` within 5 min (10 min with the webhook
  subscription deleted); remove → hidden within the same bounds.
- S11 (Entra group) within 3 h; S13, S14, S15, S19, S22 within 5 min.
- F02/F03 with `sharepoint.access.refresh_interval_hours: 1` and `max_age_hours: 3`; F07 lost webhook (applied by the reconcile); F08 worker killed mid-`sp-delta`
  (recovered within 5 min, no verified binding with an old version); F09 library-level change (`410`, S06 holds
  afterwards).

---

## Slice 6a: derived content

**Tasks.**

1. **Dependency records** in the one store of slice 1 (`record()` at write time, `manifest_readable()` at read time):
   - digests: per version, written next to `set_generated` (`src/knowledge_digests.py:322`); no feed-forward across a
     removed dependency; served only when the reader reads every dependency (`knowledge_search.py:519-637`), with
     the admin bypass of `ReadScope` (N5);
   - corporate memory: collected from signals and proposal evidence onto `memory_item_revisions`; checked in
     `src/corporate_memory/delivery.py` and the readers that bypass it (`domain_items.py`, pull bundle); approval
     keeps today's rule for every source, automatic included, but `policy_decision` returns `review` while the
     proposal's manifest is not written (N6); items created before the release have a `legacy` record (slice 1)
     and are delivered as today (N8);
   - agent memory notebooks: from the turn's marks (slice 6b); notes from before the release have a `legacy` record
     and load as today, as N8 does for corporate memory. Built in this final form only: the switch flips after
     slice 7, so no interim rule is needed.
2. **`agnes pull`**: when `scope.sp_enforced` (a residual mode check listed in §2), packages exclude
   SharePoint-origin chunks and earlier package URLs answer 403. The design's
   `sharepoint.laptop_distribution` setting is not added: only its `false` behaviour is built, and the key comes with
   the `true` path of D7, which this plan does not build.
3. **Collection-derived SQL tables**: SharePoint spreadsheets already never become `table_registry` rows (design H6:
   the crawl stores every file as Markdown). Add one test that keeps it so (security property).
   Verified 2026-10-13 (#4182): true for crawled files. User uploads in a collection that also receives SharePoint
   scopes keep their tables on today's rule (decided by sp-acl-impl-lead, option (a)); §6 counts them before the
   switch.

**Check.** S05 (digest 404 for `p-none`, no memory item cites a `B/` file, pull manifest has no SharePoint package);
S29 (a proposal supported by two personas applies automatically only after its manifest is written, and then reaches
only readers of every source).

## Slice 6b: chat runtime

**Tasks.**

1. **Per-turn SharePoint marks**: dependency records of kind "chat turn" (slice 1's store), written where the
   predicate admits a SharePoint file into a tool result; they feed agent memory, corporate memory signals and
   delegation. Continuing an old chat is not filtered (N7).
2. **Delegation**: the delegate's marks propagate to the delegating turn (`manager.py:7983`).
3. **Slack and Telegram (N4)**: no change to the runtime. Every channel mention already runs as the person who
   mentioned the bot and streams its answer into the thread, as for tables; H2's hold, the buffering and the
   private choice are not built (re-decided 2026-10-12). The thread notice a bound channel posts when the agent's
   scope has policied tables (`_notify_policied_scope`) also names the SharePoint collections in scope.
4. **Builder warning** (N3): the `/agents` Boundaries panel and `GET /api/v1/agents[/{id}]` that list policied tables
   in the agent's scope (`policied_tables`) also list the SharePoint collections in scope, so the owner knows a
   schedule or trigger answers with the owner's SharePoint access.
5. **Agent output file links** (#3582): a link carries no more than the run's reader could read.

**Check.** S02, S09, S20, S24, F04, F11 on the fixture.

---

## Slice 7: Folder Reindex

**Tasks.** O4(b) in `app/api/collection_folder_reindex.py` and `connectors/sharepoint/folder_reindex.py`: start
allowed only when `scope.can_open_folder(drive_id, folder_item_id)` holds: the ACL set of
`ancestry.nearest_acl_root()` for the folder is in `readable_sp_sets(caller)`. Folders have no binding, so the
resolver walks the folder's ancestors; for a pasted link to a folder the walk has not seen yet, it follows Graph
`parentReference` until it reaches a known ACL root. In `collection` mode `can_open_folder` is `TRUE` (today's rule).
The collection gate stays as an outer check; the worker re-checks at run time; every count, page and notification
counts readable documents only, per caller (from `scope.readable_files(alias)` over the job's file list, not a
reindex-specific count), also when two callers share a job, and no status, progress or error answer carries a file
path or name; reindexed files are
written `unverified` with `requested_gen += 1` (slice 5's `sp-delta` verifies them) and reported as "waiting for a
permission check"; a pasted link to a
folder the caller cannot read answers like a missing folder; Graph calls through the limiter. User docs and the MCP
docstring updated.

The delay until reindexed files become visible (they wait for the next `sp-delta` run) is accepted here; making it
shorter or telling the user when they appear is the follow-up #4160 (Folder Reindex: reindexed SharePoint files stay
hidden until the permission check runs), after slices 5 and 7.

**Check.** S16, S17, F05, F10, F12.

## Slice 8: retirement

**Tasks.** Each removal names the guard that proves it is gone:

- zones become plain containers, then are removed;
- `connectors/sharepoint/acl_sync.py` (mirroring, sweep, zones) and the `sharepoint-acl-sync` and
  `sharepoint-subtree-sweep` job kinds and schedule rows; `access_mode` on scopes;
- superseded keys (`acl_sync.*`) go to `_RETIRED_CONFIG_KEYS`; the environment variables `AGNES_ACL_SYNC_INTERVAL_HOURS`,
  `AGNES_ACL_GUARANTEE_MODE`, `AGNES_SP_SUBSCRIPTION_DAYS` and `AGNES_SP_SUBSCRIPTION_RENEW_WITHIN_HOURS` are removed
  (their replacements are `sharepoint.access` keys);
- the `read_model` switch, `read_model.current()`, the classification validator, `ReadScope.sp_enforced` (the type
  checker then finds the residual mode checks listed in §2) and the `collection` branch of `ReadScope`;
- on an instance that upgrades while still on `collection` (on-prem, fleet), the release runs the classification and
  the first walk before it drops the mode, or the operator announces D18 for that instance;
- legacy alias rows without `corpus_file_id`;
- the shard planner and folder-delta targets on the fast path;
- only `source`-tagged grants and memberships the sync wrote are deleted, never `entra:<oid>` groups.

**Check.** Upgrade a clone of a database that has mirrored scopes and zones: no non-SharePoint grant or membership
lost; every SharePoint file still bound; the leak matrix unchanged before and after.

---

## 6. Rollout on the customer instance

1. Slice 0 as soon as it is merged (no setting).
2. What deploying slices 1 and 2 means on the customer instance (it happens in step 5, together with the rest): `read_model` stays `collection`. The first walk runs; the connection page shows ACL set
   status, ignored entries (N9), redeemed organization links (N1) and the measured rate. Users see no change. Consent (design §6), added to the customer's
   existing app, which already has Graph `Sites.Selected` with `read` site grants and a certificate:
   SharePoint-API `Sites.Selected` (the existing site grants cover it) and Graph `User.Read.All`.
3. Slices 3–7 and 4b are merged. Run B of the whole test plan passes on the test tenant.
4. Validation on the dev instance at scale, before the customer deploy:
   - move fact extraction on dev to the RTX machine (the dev instance has no facts yet);
   - connect dev to the production mirror (1:8 replica) and extract it;
   - measure the performance cost against the numbers in slice 4b: ingest and extraction time, the first walk,
     an ACL set change, the migration backfill, and read latency in `collection` and `document` mode;
   - switch dev to `document` and check that it behaves as expected (the leak matrix personas, Library, search,
     chat).
   The numbers go into the go/no-go for the customer deploy. A cost that is too high is fixed before the deploy
   (first candidate: the batching follow-up of slice 4b).
5. Deploy to the customer instance. This is the first deploy of the slices there, so step 2 happens now:
   `read_model` stays `collection`, consent, then the first walk with numbers approved before it starts.
6. Before the switch, confirm with the customer's IT that they use neither restricted site access nor restricted
   content discovery on the connected sites (Agnes cannot read either with read-only consent and treats an unread
   policy as not restricted, design §3.4). Announce (D18), then switch the customer instance to `document`. TEAG-314's reworded negative test (O1(b)) runs
   there with `p-none`-like users, read-only.
   Before the switch, count read-only on the customer instance the collections that hold both SharePoint-crawled
   files and user uploads (a SharePoint scope was routed into an existing collection; files with no `graph:` anchor in
   a scope collection, or in a collection that has `graph:` anchors), and how many upload files `document` mode would
   hide, since the origin classification marks them SharePoint (fail closed). If there are any, decide with Tomáš
   before the switch (slice 6a, H6).
   After the first walk on the customer instance, and before the switch, check on the connection panel whether a
   connected site defines a custom permission level without "Open Items". If one does, discuss how the level is used
   with the customer's IT before the switch (§1, decided 2026-10-13).
7. Slice 8 after two weeks on `document` without a rollback.
8. Libraries with sensitive documents are added after slice 8 (§2).
