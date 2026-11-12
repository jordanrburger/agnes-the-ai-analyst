# SharePoint document-level access and index freshness — design

Status: draft v7.1, 2026-10-12 (N4 re-decided, §13). v4 (2026-09-30) was revised after two rounds of adversarial review (OpenAI gpt-6-astra,
§11). v5 (2026-10-08) re-checked the code against `main` at `9bcc331e83` and folded in the decisions of 2026-10-01
(§12). v6 folds in the measurements on the production-shaped test tenant and the code survey of `main` at
`e9492a3dcf` (validation report: `2026-10-10-sharepoint-document-level-access-validation.md`), and records O1 as
decided. v7 records the product owner's decisions N1–N9 (2026-10-11), whose common rule is that SharePoint behaves
like tables today (§0.1). What changed and why: §13. Product decisions are in §0; the decisions still open are in §0.1. The build
plan is `docs/superpowers/plans/2026-10-11-sharepoint-document-level-access.md`.

Tracking: GitHub #3787 (SharePoint document-level access: update design to v5 and add an e2e test plan), Linear TEAG-90
(Role-based access to documents and data). End-to-end test plan: §8.

Supersedes, for SharePoint content, these parts of `2026-08-28-sharepoint-acl-mirroring-design.md`:

- §3, scope grain;
- §5, sync lifecycle;
- the identity join by email (§2.4).

Audience classes, the ingest pipeline and retrieval ranking stay as they are.

## 0. The requirement

Two customer asks, one design, because both mean "Agnes must track SharePoint as it changes":

1. **Access.** Every Agnes user sees, in every surface, only the SharePoint content SharePoint itself would show that
   user, per document. See §3.4 for the exact reference behaviour.
2. **Freshness.** A new or changed document is searchable within minutes, not on the next manual run.

Decisions taken by the product owner (2026-09-30):

| # | Decision |
|---|---|
| D1 | Permission grain is the **document**. |
| D2 | ~~The Agnes `Admin` role grants no read access to SharePoint content.~~ **Superseded by N5 (2026-10-11): an Agnes admin reads SharePoint content as they read tables today.** A member of the `Admin` group with a `surface=all` credential (a browser session, a default `agnes auth token create`) bypasses the predicate; a `surface=stack` credential is filtered like any user (`docs/table-access-policies.md` → *The admin bypass*). The risk is tracked in #4063. |
| D3 | The customer grants the consent needed to read permissions. |
| D4 | Change detection relies on **Graph webhooks**; a **safety reconcile runs every 3 h**. |
| D5 | Content whose permission data is **older than the staleness limit is hidden** (fail closed). **v5: the limit is 24 h by default, configurable by an admin** (H8b, 2026-10-01), not 3 h. Refresh still runs every 3 h; the limit applies only while refresh keeps failing. |
| D6 | Group membership refreshes **every 3 h**. |
| D7 | Distributing SharePoint content to laptops (`agnes pull`) is **configurable** per instance. |
| D8 | The knowledge graph shows only what is derived from documents the caller can read. **v6: O1 decided (b): an entity whose sources the caller cannot read does not exist for them, not even its name. TEAG-314's test becomes "the entity is not found".** |
| D9 | Answers already given in past chats **stay** after a permission change. |
| D10 | A test SharePoint tenant with real, granular permissions exists. |
| D11 | Content reachable only through an organization or anyone link stays hidden in Agnes (as in SharePoint search). |
| D12 | The customer's instance has a public HTTPS URL, so the webhook fast path applies. An instance without one runs on the 3 h reconcile, and that is accepted. |
| D13 | A user who cannot read any document in a collection or folder does not learn it exists: no name, no count. **v5: applies to Folder Reindex responses and notifications too (§4).** |
| D14 | Digests and agent memories are served only to a caller who can read every source document. |
| D15 | Conditional Access is not modelled; that is a documented residual. A site-level access restriction is modelled as an extra condition, not by hiding the site (§3.4). v7 addendum (product owner, 2026-10-12): a policy that cannot be read counts as not restricted; the admin is warned, and the customer's IT confirms before the switch that neither policy is used. |
| D16 | A run with no human identity reads no SharePoint content. A run authenticated with a user's PAT, scheduled or not, acts as that user. An agent PAT acts as the user who issued it, narrowed by the agent's scope. **v7, refined by N3 (2026-10-11), as for tables:** scheduled runs, "run now" and inbound webhook triggers act as the agent owner (only the owner can create or start them, and only the owner sees their output); an artifact-watch run acts as the watching user. A system job with no user behind it reads no SharePoint content. |
| D17 | An author may copy SharePoint content into a published artifact; the author is accountable. |
| D18 | SharePoint content is hidden during the cut-over backfill, announced in advance. |
| D19 | ~~When a user continues an old chat after losing access, the earlier SharePoint-derived turns stay on screen but are not fed to the model again.~~ **Superseded by N7 (2026-10-11): as for tables, a continued chat is not filtered;** earlier turns stay on screen and in the model's context. The risk is tracked in #4063. |
| D20 | Consent is full-control `Sites.Selected` on the connected sites, if the test tenant proves it sufficient (§9); `Sites.FullControl.All` otherwise. **v5: PR #3319's tenant tests support full-control `Sites.Selected`; PR #3420 proposes a read-only alternative, see O2.** |

### 0.1 Open decisions (current as of 2026-10-11)

Each needs a named person. Everything else in this spec is either decided (D1–D20, H1–H8, N1–N9) or a technical
unknown (§9).

| # | Decision | Why it is open | Options | Recommendation | Decided by |
|---|---|---|---|---|---|
| O1 | **Decided 2026-10-10: (b).** What a user without access to any of an entity's documents sees of that entity | The access model agreed with the customer on 2026-09-17 says: *everyone can see that a knowledge-graph entity exists and its metadata; only users with SharePoint access to the underlying document can see its findings and content.* TEAG-314 (Test what users without SharePoint access see), the done-when of TEAG-90, tests exactly that. D8, D13 and the §4 fact-graph row say the opposite: no readable claim means the entity does not exist for the caller, and today's code does the same (`src/repositories/graph_pg.py:1986 _subject_status`, a 404 identical to a missing id; `tests/db_pg/test_graph_read_pg.py:561`). An entity's name is itself text from a document (an alias), so "existence" is not free of content. | (a) **Existence tier:** a caller who can read no source document of an entity still gets the entity's id, its ontology type and its canonical name. No claims, attributes, quotes, edges, neighbours, document names, counts or aliases beyond the canonical name. (b) **Keep D8:** no readable source means no entity; TEAG-314's test is rewritten to "the entity is not found". (c) (a), but the name is shown only if it also appears in a document the caller can read; otherwise only the id and type. | v5 recommended (a). **The product owner chose (b) on 2026-10-10**: no readable source means no entity. Today's code already behaves so (validation §2.6). TEAG-314's negative test is reworded to "the entity is not found". | product owner (decided 2026-10-10; v7: no customer sign-off needed, product owner 2026-10-12) |
| O2 | **Decided 2026-10-13: (b), read-only plus `site/getchanges`, with (c) as the fallback** (after the parity test, sharepoint-delta-perms REPORT §12.6; was (c), 2026-10-12). Consent: full control or read-only plus the change log | D20 asks for full-control `Sites.Selected`. PR #3319's tenant tests: with `Sites.Read.All` only, file-level permission changes arrive in delta (`sharedChanged`) and `/permissions` is fully readable, but folder, library and web permission changes end the delta cursor with `410 Gone`. With full control they don't. PR #3420 (Document pipeline redesign, draft) instead reads permission changes from the app-only `site/getchanges` feed, which needs no full control and never answers 410, but names no principal and misses SharePoint group membership. | (a) Full control (D20 as written). (b) Read-only plus `site/getchanges` as the permission feed, re-reading `/permissions` for every changed item. (c) Read-only, and accept a full re-enumeration on every folder-level permission change. | (a) for the first customer, since the customer's IT agreed to grant consent (D3), and (b) as the documented fallback for a tenant that refuses full control. v6: measured on the 1.16 M-item library, read-only consent turns each folder-level change into a 42-minute re-enumeration of the drive's `acl_cursor` (validation §2.2); with two cursors (§5.3) content freshness is not affected, so (c) is a workable fallback too. Either way the customer must also consent to SharePoint REST (§6), which (b) and (c) do not avoid. **v7: the product owner decided (c) on 2026-10-12: the customer will not grant full control. Consent is `Sites.Selected` with site role `read` on Graph and on SharePoint (one grant serves both, experiments E-H to E-K).** | spec owners (Tomáš Fejfar, Zdeněk Šrotýř), the customer's IT (Dylan) for what they will grant |
| O3 | **Decided 2026-10-12: we ship first, then move.** Which document owns the SharePoint permission store | H8 decided to build SharePoint inside the source-native permissions model of PR #3150. That PR was closed on 2026-10-05 without merging; its BigQuery parts were split into #3427–#3430 (merged), and its design is `docs/superpowers/specs/2026-09-30-source-native-permissions-design.md` (merged through #3392). `principal_identities` and `mirrored_acl` exist only in that spec. PR #3420 says it uses "the same storage model" as this spec. Three documents now describe the same store. | (a) This spec owns the SharePoint store and the source-native spec references it. (b) The source-native spec owns the generic store and this spec only adds the SharePoint parts (H8a as decided). (c) #3420 absorbs this spec. | (b), as H8 decided, with #3420 limited to the crawl and change-queue layer. **v7: decided 2026-10-12 (Tomáš Fejfar with Zdeněk Šrotýř): this plan ships its own SharePoint tables now; when the source-native implementation is finished, the SharePoint store moves onto it.** | Petr, Zdeněk Šrotýř, Tomáš Fejfar |
| O4 | **Decided 2026-10-12: (b).** Who may start a Folder Reindex once the document is the permission unit | Folder Reindex (#3622, PRs #3643, #3651, #3653) lets a reader of the **collection** reindex a folder, and its answer reveals `files_in_folder`, a size level, and per-run counts in the notification. Under D1 the collection no longer decides access, and D13 forbids counts of unreadable files. A pasted organization link resolves app-only, so a user who can't open the folder in SharePoint can still reindex it. | (a) Anyone who can read at least one document in the folder; every count and name in the answer, the page and the notification covers readable documents only. (b) Only callers whose principals are granted on the folder itself in SharePoint. (c) Admins only. | (a). It keeps the feature useful, reveals nothing beyond D13, and the reindexed files stay hidden until `sp-delta` verifies their bindings (§5.3). v6: the feature is merged, and (a) leaves three gaps the build must close. (1) A brand-new folder has no readable document yet, so nobody qualifies: accept a caller who reads at least one document under the folder's nearest indexed ancestor. (2) Reindexed files stay `unverified` until `sp-delta` checks them, so "new" counts would count files nobody can read yet: report them only as "waiting for a permission check", with no names. (3) A second caller can join the first caller's job through the idempotency key: every status answer and notification counts only what that caller can read. **v7: the product owner chose (b) on 2026-10-12, read through the ACL data: a caller may start a reindex only when they can open the folder in SharePoint, that is, when the ACL set of the folder's nearest ACL root is readable for them (§3.6). The same rule as reading a document, applied to the folder. A new folder that inherits is judged by its parent's root and is correct at once; a new folder with its own permissions is judged by its parent's root until `sp-delta` sees it (minutes). Gaps (2) and (3) above still apply; gap (1) is replaced by this rule. The folder name appears only to callers who can open the folder.** | product owner (decided) |

**Decisions from the v6 validation, decided by the product owner on 2026-10-11** (each names the plan slice it
affects).

**The rule behind N3–N8: SharePoint behaves the same as tables do today.** Where tables give wider access than the
data's own rules (owner-run triggers and bound Slack channels, the admin bypass, memory without provenance, chats
continued after access is lost), SharePoint does the same, and the risk is tracked for both sources at once in #4063
(Security: data access wider than the data's own rules (owner-run triggers and bound Slack channels, admin bypass)).
A change there changes both sources together, never one. The manifests of D14 and H3 stay SharePoint-only: tables
have no per-row provenance to compare with, and without the manifests SharePoint content would reach every member
of a memory item's audience.

| # | Decision | Evidence | Decided (2026-10-11) | Affects |
|---|---|---|---|---|
| N1 | A person who **redeemed an organization link** is a lasting grantee in SharePoint (listed under the link's `grantedToIdentitiesV2`, opens the file by id). Do they read the file in Agnes? | validation §2.4; 32 of 301 organization links on the mirror list people; v7: 9.5 h after redemption SharePoint search still does not return the file to the redeemer (validation G2) | **No, with a count (option A).** D11 holds: a redeemed organization link grants nothing in Agnes, as SharePoint search does not surface it either. The connection page shows how many files have redeemed organization links and how many people redeemed them, like the N9 count; each such entry is logged with site id, drive id, item id, permission id, link scope and the redeemers' ids, so the count can be debugged and the customer can convert redeemers to real grants. | slice 2 |
| N2 | **Site collection admins** appear as an `owner` entry on every item. Readers in Agnes? | validation §2.3 | **Yes (option A).** The entry counts as any user grant: SharePoint lets them open everything. Its shape cannot be told apart from a direct owner grant anyway. | slice 2 |
| N3 | **Unattended agent runs** (schedules, inbound webhook triggers, "run now", artifact-watch runs) act as the agent owner today. | code map §2.8; v7: only the owner can create, change or start a schedule or trigger (`404` for anyone else, so "run now" is always clicked by the owner), and only the owner sees the output; a trigger's sender gets only a `run_id` | **As for tables (option C).** Schedules, "run now" and inbound webhook triggers act as the agent owner; an artifact-watch run acts as the watching user (today's behaviour). The prompt-injection risk of a trigger whose payload a third party writes is in #4063. | slice 6b |
| N4 | Which identity does a **Slack channel answer** use, and is a SharePoint answer held? v7.1: the first wording of N4 assumed a channel bound to an agent runs as the owner. It does not: on `main` every channel mention, bound or not, runs as the person who mentioned the bot (`services/slack_bot/events.py` creates the session with the mentioner's email; `src/access_policy.py::_resolve_identity` binds `AgentPrincipal.caller_user_id`), and the answer is posted in the thread. | `docs/table-access-policies.md` → *Shared agents*; code map §2.9 | **As for tables (option A, re-decided 2026-10-12).** Every channel, bound to an agent or not, runs as the person who mentioned the bot (narrowed by the agent's scope when bound) and posts the answer publicly in the thread. H2's hold-and-ask flow is dropped: tables have none. The thread notice a bound channel posts when the agent's scope has policied tables also names the SharePoint collections in scope. The risk that a channel answer shows the mentioner's data to the whole channel is in #4063, for both sources. | slice 6b |
| N5 | The **admin SharePoint wizard** (tree, search, shard and split plans) shows folder and file names. Exception to D2? | code map §2.13; `docs/table-access-policies.md` → *The admin bypass* | **D2 is dropped (option A).** An Agnes admin reads SharePoint content as they read tables today: a `surface=all` credential bypasses the predicate, a `surface=stack` credential is filtered. Admin surfaces keep names, paths and content. The risk is in #4063. | slices 1, 3, 6a |
| N6 | **Corporate memory** proposals can now apply automatically (`approval_policy: auto`). May one that depends on SharePoint content? | code map §2.6; `src/corporate_memory/policy.py::policy_decision` has no notion of source | **Yes, as for any proposal (option A),** on one condition: the item's dependency manifest is written before the item is applied. Reading is still gated by the manifest (H3, D14). | slice 6a |
| N7 | **Continuing an old chat (D19) in a live sandbox** cannot drop earlier tool results from the model's own transcript. | code map §2.10 | **As for tables: no filtering (option B).** D19 is superseded; earlier turns stay on screen and in the model's context. The risk is in #4063. | slice 6b |
| N9 | **An entry Agnes cannot expand** (a site group with hidden membership, an unknown role or shape). v4 marks the whole ACL set `partial`, which hides the file from everyone, also from the readers listed next to that entry. | validation E10: a hidden-membership group next to the three site groups | **The entry grants nobody (option A).** The ACL set stays usable. The connection page shows the number of ignored entries, and each ignored entry is logged with site id, drive id, item id, permission id, entry kind, principal (group id or login claim) and reason, so the count can be debugged. Safe because SharePoint item permissions only grant (no deny entry); site-level restrictions stay a separate condition (§3.4). As for tables, where a policy naming an unknown group admits nobody through it. | slice 2 |
| N8 | **Corporate memory items made before dependency records exist** cannot show whether they used SharePoint content. | code map §2.6 | **Delivered as today, as for tables (option A):** by audience and domain. Only items made after the release carry a manifest. Recorded in #4063. | slice 6a |

## 1. Where the code is today (verified at `19d7b33d4`; re-checked at `9bcc331e83`, 2026-10-08, and at `e9492a3dcf`, 2026-10-10)

Line numbers below are from the first check unless a bullet says otherwise. The 2026-10-08 changes are marked **v5**,
the 2026-10-10 ones **v6**. The full current map of the code this design touches, with line numbers and sizes, is in
the implementation plan's appendix.

### Access

- **The access unit is the collection.** A mirrored scope is one collection. A broken-inheritance folder becomes a
  "zone" collection (`connectors/sharepoint/acl_sync.py`).
- **Admins see everything.** `accessible_collection_ids` returns `None` for an admin (`app/auth/access.py:900-929`;
  v6: `:1005-1036`). Measured on a local instance: an Agnes Admin with no SharePoint access reads every document,
  claim and preview (validation §2.6). v7: this stays, as for tables (N5).
- **v6: no repository or retrieval call knows who the human caller is.** They receive lists of collection ids only.
  Passing the human caller down to SQL is the first change every surface depends on.
- **Mirroring is opt-in.** Scope `access_mode` defaults to `manual`. Mirrored grants are unioned with manual ones.
- **Permission reading is app-only and partial:**
  - `/permissions` is read on scope and zone roots only, plus `/groups/{id}/transitiveMembers`.
  - Users are matched by email.
  - SharePoint site groups, sharing links, guests and users without an email are dropped.
- **Unique-permission files leak until the sweep.** They are excluded in mirrored scopes, but the crawler never
  checks permissions, so a file ingested before the daily 07:00 sweep sits in the parent collection until then.
- **v5: the unique-permission probe cannot work.** `probe_unique_permissions`
  (`connectors/sharepoint/graph_client.py:1011`) asks Graph for `listItem.hasUniqueRoleAssignments`. Graph answers
  `400` for every item, because the property doesn't exist in v1.0 or beta (issue #3633, "SharePoint
  unique-permission probe always answers unknown"; reproduced on the test tenant 2026-10-07 and in PR #3319 §1.4).
  The sweep treats "unknown" as "excluded" (`acl_sync.py:1428-1453`). **v6: confirmed live** (validation §2.6):
  switching a scope to `mirrored` excluded and purged every file of its root, including the inheriting ones, created
  no zone, and reported success. Going back to `manual` does not restore the files: the exclusions stay, the override
  is refused under `must_not`, and a resync crawl skipped the unchanged files. Mirroring is opt-in, so instances that
  never mirrored are unaffected. This design does not use the probe (§3.3). #3633 measured the replacement signals
  on 2026-10-08 (its fix, PR #3822, was closed unmerged on 2026-10-10); §3.3 uses its result. The plan's slice 0
  refuses the switch to `mirrored` until this design ships.
- **v5: drive and site scopes are never swept.** `_walk_subtree_sweep` passes a whole-library scope's drive id as an
  item id, and Graph answers `400 invalidRequest` (#3633 findings §6b). The sweep of such a scope always errors, and
  the crawler then applies no exclusions.
- **v5: a mirrored scope with no successful sweep yet is crawled in full.** The crawler reads a missing or empty
  `excluded_subtrees` as "nothing excluded" (`connectors/sharepoint/crawler.py:3121-3126`), and the ACL sync does not
  wait for a sweep. Every unique-permission file is ingested under the scope's grants until a sweep succeeds. Together
  with the bullet above, a mirrored drive or site scope never excludes anything. Fail-open; reported by #3633, owned
  here. The model of §3.3 removes it: a file without a verified binding is hidden.
- **v5: the permission snapshot labels inherited entries as direct.** `acl_sync.py:450` tests `inheritedFrom` by
  truthiness, but Graph sends `inheritedFrom: {}` on inherited entries and omits the key on direct ones (PR #3319
  §4.2). It affects only the informational `acl_snapshot`.
- **ACL sync runs every 4 h.** (v6: the scheduler re-reads the interval every 60 s, not once at start.)
- **Several paths fail open:**
  - The switch is off or the scheduler is down.
  - A failed membership read keeps old members and counts as success.
- **Microsoft sign-in stores no Entra identity.** It resolves an email and provisions or matches the Agnes user by it
  (`app/auth/providers/microsoft.py:292-330`). No `tid`/`oid` is persisted. The `sso` (Entra OIDC) provider, which
  the customer uses, does store `(tid, oid)` in `user_external_identities` (H1).
- **Graph provenance is partial:**
  - Every claim carries `corpus_file_id` (`src/models/graph.py:141`).
  - **Aliases do not.** `node_alias_sources` is `(type, natural_key, corpus_id)` and only ever grows
    (`graph_pg.py:945`).
- **Maintained digests bypass per-document access.** `src/knowledge_digests.py:205-208` concatenates **every chunk
  of every source collection** plus the previous output. The result is served under its own digest grant
  (`app/api/knowledge_search.py:580`) and pulled to laptops.
- **Files can leave source-managed collections.** Moving a file **out** is allowed
  (`app/api/collections.py:2193-2199`), so the collection does not reliably tell whether a file came from
  SharePoint. `corpus_file_sources.source_stable_id = "graph:{driveItem.id}"` (`crawler.py:5334`) does, but it is
  not drive-qualified.
- **v5: Folder Reindex adds a second content writer** (v6: all three PRs are **merged**). PRs #3643 ("Library:
  reindex one SharePoint folder on demand", slice 1), #3651 ("Folder Reindex from a pasted SharePoint link; agents
  through their own scope", slice 2) and #3653 ("Notify the person who started a folder reindex when it finishes",
  slice 3) add `POST /api/collections/{id}/folder-reindex`, `agnes collections reindex-folder`, one MCP tool
  (`collection_folder_reindex`), a Library button and the job kind `sharepoint-folder-reindex` on the `interactive`
  lane.
  - Authorization is per **collection**: the caller must read the folder's collection and every zone collection
    nested under it, checked at request and again at run time.
  - The job crawls the folder with a throwaway crawl state. It takes no drive lease, writes no cursor and no run row,
    and reads the connection's cTags only as a seed, so unchanged files are skipped.
  - It respects anonymised scopes, `excluded_subtrees`, `min_modified` and zone routing, and probes no permissions.
  - The 202 answer carries `files_in_folder` and a size level; the notification carries new, removed, unchanged and
    failed counts.
  - A pasted organization link resolves app-only through `/shares`, after a host check.
- **v6: no drive id is stored per file.** `corpus_file_sources.source_stable_id` is `graph:{item id}`; the drive comes
  from the scope. For site scopes it cannot be recovered from stored data, so their bindings must come from the first
  walk (§7). The upload API also accepts a caller-supplied `source_stable_ids`, so a `graph:` prefix is not proof of
  SharePoint origin.
- **v6: no transaction covers a file's chunks and anything else.** File upsert, chunk delete and chunk add are
  separate repository calls (`app/api/collections.py:1345`, `src/ingest/runner.py:102`, `:124`).
- **v6: unattended agent runs act as the agent owner** (schedules, inbound webhook triggers, "run now" even when
  someone else clicks it; `app/api/agent_schedules.py:461-470, 628-640`, `app/api/agent_triggers.py:781-850`), and so
  v7.1: Slack channels bound to an agent do not; they run as the person who mentioned the bot (N4). See N3. v7:
  only the owner can create or start a schedule or trigger, so "run now" is always the owner's click; N3 keeps this
  behaviour.
- **v6: corporate memory was rebuilt** (M2–M7). Next-action mining is deleted and `knowledge_items` dropped
  (migration `0263`). Proposals can apply without a person (`src/corporate_memory/policy.py:22-46`), the default
  audience is everyone, and nothing records which document an item came from. Delivery goes through one funnel,
  `src/corporate_memory/delivery.py`. See N6, N8.

### Freshness

- **Both automatic triggers are off by default:**
  - The scheduled crawl (`extraction.schedule: ""`).
  - The webhook receiver (`app/api/sharepoint_webhooks.py`). It needs a manually minted secret (still stored in the
    connection config, not the vault) and a public HTTPS URL.
- **v5: the webhook crawls only for changes that can touch a scope** (PR #3449, "SharePoint webhook: crawl only for
  in-scope changes, with a minimum interval", merged 2026-10-05):
  - It answers `202` first, then decides in a background task in the API process.
  - The drive is taken only from a subscription id Agnes recorded. The handler reads the drive's delta itself, from
    its own cursor (`config.extraction.webhook_delta_cursors`, at most 5 pages, `connectors/sharepoint/change_scope.py:20-21`),
    and walks each item's parent chain to a scope folder (at most 50 lookups, depth 20).
  - `out_of_scope` skips the crawl; `in_scope` and `unknown` enqueue `corpus-extraction` under the shared key
    `corpus-extraction:{connection_id}`.
  - `run_after` is the later of now + 60 s and the last activity + `extraction.webhook_min_interval_s` (default 300 s,
    `app/api/sharepoint_webhooks.py:82-85`). A failed run counts as activity.
  - A file moved **out** of a scope is not recognised as in scope, so it stays indexed until a later crawl (issue
    #3523, "a crawled file moved out of a scope starts no crawl, so it stays indexed").
- **The subscription still does not signal permission changes.** It is `changeType: updated` on
  `/drives/{id}/root` without `includesecuritywebhooks` (`connectors/sharepoint/subscriptions.py:663`). No delta call
  sends `deltashowsharingchanges`, `hierarchicalsharing` or any other `Prefer` header (grep, 2026-10-08).
- **Changes that arrive during a running crawl are deferred, not lost** (v5):
  - The job idempotency key still dedups against a `queued` or `running` job (`jobs_pg.py:185-186`).
  - Since #3449, when the dispatch folds into a running job, or a sharded run still has live shards, the webhook
    holds its own cursor for in-scope and unknown drives, so the next notification reads the change again.
  - Nothing is enqueued when the run ends. Without a further notification or a schedule, the change waits (issue
    #3525, "an in-scope change during a running crawl waits for the next notification").
  - A run row left `running` with no live shard job no longer blocks the webhook.
- **v5: a full listing removes documents it no longer returns** (PR #3626, slice 0 of #3622, merged 2026-10-07):
  - It runs only after a listing that started without a delta link reaches its end: first crawl, resync,
    `force_reprocess`, or the restart after `410 Gone`. A normal incremental crawl never reconciles.
  - Candidates are the target **collection's** `graph:`-anchored rows, written before the listing began by the
    database clock, that the listing did not return.
  - Every removal is confirmed in Graph (`_item_left_the_collection`, `connectors/sharepoint/crawler.py:6625`): the
    item is gone (404), is on another drive, or its parent chain reaches no scope root that feeds the collection. A
    file moved into another scope of the same collection is kept.
  - Any failure drops the target's delta link, so the next crawl lists in full again.
  - It skips anonymised scopes, site scopes, ambiguous ownership and zone collections (issue #3536 stays open for
    those).
- **v5: a live file without `cTag` and `eTag` fails the crawl** (PR #3599, merged 2026-10-07). The check runs before
  any download or state write, ranks above every other page abort, and repeats on every later run until the item
  changes.
- **v5: per-item time budget** (PRs #3475 and #3496, merged 2026-10-06). The download is bounded by
  `extraction.crawler.item_timeout_s` (default 300 s) + 20 s per MB, at most 30 min. Database statements run under
  the same bound. A bounded ingest stays retryable; a bounded delete fails the shard, so the cursor never passes an
  unconfirmed delete.
- **One EXTRACTION slot serves everything.** By default a single slot handles all connections and fact extraction,
  and fact extraction is chained inside the crawl job. (Folder Reindex, if merged, runs on its own `interactive`
  lane.)
- **After ingest there is no delay.** A chunk is searchable at commit, with no index rebuild.

## 2. Principles

1. **SharePoint decides; Agnes can narrow, never widen.**
   - A SharePoint document is readable only when its SharePoint permissions admit the caller AND every Agnes-side
     restriction admits the caller (the collection grant if set, audience classes).
   - No Agnes grant, correction, digest or package adds a reader. v7: the exceptions are the ones tables have
     today, kept on purpose (§0.1): the admin bypass (N5), runs that act as the agent owner (N3) and channel
     answers that the whole channel reads (N4).
2. **Unknown is hidden.** A document is hidden when any of these holds:
   - its binding to an ACL is unverified or older than the staleness limit (D5, default 24 h);
   - its ACL set is partial or older than the staleness limit;
   - the caller's membership snapshot is older than the staleness limit;
   - the caller has no verified Entra identity.
   - v7: an entry Agnes cannot map or expand does not hide the document; it grants nobody (N9).
3. **One predicate, applied before every cap.** Every surface that returns SharePoint-derived bytes, names, counts
   or embeddings filters through the same SQL predicate, and does so **before** any candidate limit, count or
   ranking step.
4. **Provenance is by document, forever.** SharePoint origin is recorded on the file and never inferred from the
   collection it sits in.
5. **Webhooks are the fast path; the reconcile is the guarantee.** A lost notification costs at most one reconcile
   interval.

## 3. Permission model

### 3.1 Identity

- **Use the identity stored at Entra sign-in (`sso`).** (v5, per H1: no new table.) The `sso` provider already
  stores the ID token's `tid` and `oid` in the existing `user_external_identities` (migration `0079_sso_login`) and
  refuses a changed `oid` (`app/auth/providers/sso.py:309-420`). The rules below apply to those rows. The `microsoft`
  provider does not bind.
  - A guest is keyed by their identity **in the resource tenant**, not their home tenant.
  - `(provider, tenant_id, object_id)` is unique: one Entra identity maps to exactly one Agnes user.
  - A sign-in whose `oid` differs from the one already bound to the matched email is refused. Such a case is an
    email reused or reassigned in Entra.
  - Relinking is an audited admin action, and it drops the user's snapshots.
  - Email-based account merging never carries a binding across.
  - Email stays the login key. It is not an authorization key for SharePoint.
- **Users without a verified identity see no SharePoint content.** That covers a user who never signed in through
  `sso` with their Entra account, and a PAT whose owner has no binding.
- **Delegation carries the human caller.** A delegated agent call, PAT or session evaluates SharePoint access as the
  **original human caller**. Agent scope is an extra restriction.
- **Unattended runs (D16).** SharePoint access follows the credential, not whether the run is scheduled:
  - A run authenticated with a user's PAT, scheduled or not, acts as **that user**. Their identity, snapshots and
    the predicate apply exactly as for an interactive call. When the PAT is revoked or expires, so does the access.
  - An agent PAT counts as a credential of the user who issued it. It acts as that user, further narrowed by the
    agent's scope (`AgentPrincipal`).
  - An interactive call to a shared agent still acts as the **caller**, never the agent's owner.
  - v7 (N3), as for tables: scheduled runs, "run now" and inbound webhook triggers act as the **agent
    owner**. An artifact-watch run acts as the watching user.
  - v7.1 (N4), as for tables: a Slack channel mention, bound to an agent or not, acts as the **person who
    mentioned the bot**, narrowed by the agent's scope when the channel is bound.
  - A system job with no user behind it sees **no SharePoint content**.

### 3.2 Principals

The kinds of principal, all tenant- and site-qualified:

| Kind | Source | Meaning |
|---|---|---|
| `entra_user` | `grantedToV2.user`, `siteUser` resolved to an oid | a person |
| `entra_group` | `grantedToV2.group` (security or M365 group) | members of the group; owners are separate |
| `m365_group_owners` | owners-only claim (`c:0o.c|federateddirectoryclaimprovider|<gid>_o`) | owners of the group |
| `sp_site_group` | `grantedToV2.siteGroup` (site-local id) + site id | members of a SharePoint group on that site |
| `tenant_members` | the "Everyone except external users" claim | every enabled member user of the tenant |
| `tenant_all` | the "Everyone" claim | every enabled member user; guests only if the tenant's SharePoint setting grants guests the Everyone claim |

These two are independent claims: a member holds both. The guest part of `tenant_all` comes from the tenant's
SharePoint setting, read at every reconcile. If that setting cannot be read, guests do not get the claim, which
fails closed. Neither claim is ever inferred from `userType` alone.

**v6: how each `/permissions` entry maps** (every shape seen on the 467 roots of the production-shaped library,
validation §2.3). v7 (N9): an entry whose shape is not in this table, or a site group whose members cannot be
read, grants nobody; the ACL set stays usable, the entry is counted on the connection page and logged:

| Entry | Principal |
|---|---|
| `grantedToV2.user` with `id` (also the synthetic site-collection-admin `owner` entry, N2) | `entra_user` = `user.id` (the Entra object id) |
| `grantedToV2.group` with `id` | `entra_group` = `group.id` |
| `grantedToV2.siteGroup` (with `sharePointGroup`) | `sp_site_group` = (site, `siteGroup.id`); members from the SharePoint REST snapshot |
| `grantedToV2.siteUser` with an Everyone, Everyone-except-external or M365 owners claim | `tenant_all`, `tenant_members`, `m365_group_owners` |
| `grantedToV2.application` | grants no person; ignored, never `partial` |
| `link` with scope `organization` or `anonymous`, **including any `grantedToIdentitiesV2`** (people who redeemed it, N1) | grants no person (D11); a link with redeemers is counted on the connection page and logged (N1) |
| `link` with scope `users` | its `grantedToIdentitiesV2[].user.id` as `entra_user` |
| any role other than `read`, `write`, `owner` (for example `restrictedView`) | grants nobody (N9) |
| a `siteGroup` whose members answer `403` (hidden membership), or any other unmapped shape | grants nobody (N9); counted and logged |

- **Sharing links are not grants.**
  - An organization link or an anyone link is a capability: it works only for whoever holds and redeems the URL.
    SharePoint search does not surface a document to a user just because such a link exists.
  - So these links grant **nobody** in Agnes (D11).
  - v6: a redeemed organization link is different in SharePoint: the redeemer is added to the link's group and opens
    the file by id afterwards (validation §2.4). Agnes still grants nothing for it (N1, decided). SharePoint search
    does not return the file to the redeemer either (measured 9.5 h after redemption, validation G2), so Agnes
    matches SharePoint's discovery rule (§3.4). The connection page counts files with redeemed organization links
    and their redeemers, and each such entry is logged with site id, drive id, item id, permission id, link scope and
    the redeemers' ids (N1).
  - A specific-people link grants the people it names. Graph reports them as `grantedToIdentitiesV2`, and they become
    `entra_user` principals.
- **Limited Access grants nothing.** It is a traversal right, not read.
- **Only roles that allow opening the content count as read.** Read, write, owner and custom levels that include
  Open Items all qualify.
- **Unmapped grants nobody (v7, N9).** A principal we cannot map or expand, or a role we cannot interpret, is
  ignored: it grants nobody, and the other entries of the ACL set still apply. Each ignored entry is logged with
  site id, drive id, item id, permission id, entry kind, principal (group id or login claim) and reason; the
  connection page shows how many there are. `partial` remains only for an ACL set whose `/permissions` read failed
  and that has no complete earlier version. v7: a failed re-read of an ACL set that has a complete version keeps that
  version in use (status `ok`, `fetched_at` unchanged) and records the attempt as failed on the connection page, so
  the set hides only once it is older than the staleness limit, the same rule as membership snapshots (§3.5).

### 3.3 ACL sets and bindings

Most documents inherit their permissions, so each document points at its **ACL root**: the nearest ancestor-or-self
with unique role assignments.

New Postgres-only tables:

- **`corpus_files.sp_origin`** — `non_sharepoint | sharepoint_pending | sharepoint_bound`. (v7: the implementation
  plan stores only `non_sharepoint | sharepoint`; "bound" is derived from the `sp_file_bindings` row, so a bind,
  unbind or rebind never updates two tables. No read uses the pending/bound difference.)
  - This is the immutable source classification (principle §2.4). It is set at ingest from the source, never from
    the collection.
  - Both SharePoint states always go through the SharePoint gate, so a pending, unbound or binding-deleted file is
    **hidden**, never downgraded to the collection rule.
  - Classification of existing files, including files moved out of their source collection and ambiguous legacy
    rows, completes **before** SharePoint reads are enabled (§7). An ambiguous row is classified
    `sharepoint_pending`.
- **`sp_drives`** — PK `(connection_id, drive_id)`. Columns:
  - v6: two cursors (§5.3): `content_cursor` (plain delta) and `acl_cursor` (delta with the four `Prefer` values);
  - `delta_synced_at`, `delta_status` (both about the `acl_cursor`), `content_synced_at`;
  - `requested_gen`, `completed_gen`: notification counters;
  - `lease_epoch`: the fencing token;
  - `binding_version`.
- **`sp_acl_sets`** — `(id, connection_id, drive_id, root_item_id, version, status ∈ ok|partial|error, fetched_at,
  error_detail)`. It has an FK to `sp_drives`, and `(connection_id, drive_id, root_item_id)` is unique.
- **`sp_acl_set_principals`** — `(acl_set_id, version, principal_kind, principal_ref)`, with PK on all four.
- **`sp_file_bindings`** — PK `corpus_file_id`. Columns:
  - `connection_id`, `site_id`, `drive_id`, `item_id`, `acl_set_id`: FKs, all constrained to the same `(connection_id,
    drive_id)`;
  - `binding_state ∈ verified|unverified`;
  - `binding_version`, `bound_at`.
- **`sp_site_policies`** — `(connection_id, site_id, restricted_access, restricted_discovery, status, fetched_at)`,
  plus `sp_site_policy_principals (connection_id, site_id, list ∈ access_allowed|root_granted, principal_kind,
  principal_ref)`. An unknown status or a stale row means the site's content is hidden.

**A binding is current** when all of these hold:

1. `binding_state = verified`;
2. its drive's `delta_status = ok` and `delta_synced_at` is within the staleness limit;
3. its site policy row is `ok`, fresh, and not restricted (§3.4).

`delta_synced_at` is renewed **only** by a walk of the `acl_cursor` that:

- reached the end of the change feed with every page's effects committed;
- ran with all four `Prefer` values (`hierarchicalsharing`, `deltashowsharingchanges`, `deltashowremovedasdeleted`,
  `deltatraversepermissiongaps`).

An interrupted walk, a `410 Gone` re-enumeration still in progress, or a walk that left any subtree `unverified`
does not renew it.

**Fencing:**

- Every `sp-delta` or `sp-acl-refresh` run takes `lease_epoch += 1` on its drive when it acquires the lease.
- Every write it publishes (bindings, ACL set versions, both cursors, `delta_synced_at`) is conditioned on
  `lease_epoch = <its epoch>` and on the `binding_version` it read. A worker whose lease expired, or whose view is
  outdated, fails its writes and exits.
- An ACL refresh that races a move therefore cannot re-verify a subtree the move invalidated.

**Finding ACL roots (v5).** `listItem.hasUniqueRoleAssignments` is not readable through Graph (#3633), so the
existing probe is not used. PR #3319 found two signals, and #3633 ("SharePoint unique-permission probe always answers
unknown") measured them against SharePoint REST `HasUniqueRoleAssignments` as ground truth on 124 items, including
break with and without copy, reset, sharing link and nested inheritance, with `Sites.Read.All`,
`Sites.FullControl.All` and `Sites.Selected` (identical answers):

1. **Per item: `/permissions`.** A direct entry has **no** `inheritedFrom` key; an inherited entry has
   `inheritedFrom: {}`. The test is on key presence, never truthiness (today's `acl_sync.py:450` gets this wrong).
   124 of 124 correct. An item's entries are never mixed and never empty (an item broken without copy still lists
   the synthetic site-admin `owner` entry). `Sites.Read.All` is enough. Cost: 5 resource units per request, also
   inside `$batch`.
2. **Per enumeration: `Prefer: hierarchicalsharing` with `shared` in `$select`.** On a drive or folder `delta`
   listing, the `shared` facet is on the enumeration's root row and on every item with its own permissions; an
   inheriting item has none. 0 mismatches on the drive delta and on four folder scopes. It works **only on a delta
   listing**: on a single `GET`, on `children` and inside `$batch`, every item carries `shared`.

Rules that follow:

- **The enumeration's root row must carry `shared`.** It always does, even when the root itself inherits, so it is a
  positive control: if `shared` was dropped from `$select`, no row has it. A listing whose root row lacks `shared`
  fails, and the drive's walk does not complete. If the Prefer is ignored, every row carries `shared`, which is the
  safe direction (every item becomes a candidate).
- **A row with `shared` is a candidate, confirmed by its `/permissions`.** An item is an ACL root when it carries
  `shared` **and** its `/permissions` has a direct entry. A row without `shared` inherits.
- **Every other item binds to its nearest ancestor root** by item-id ancestry (the same walk `change_scope.py` and
  `_item_left_the_collection` already do), not by path.
- **Accepted risk, no sampling canary.** If Graph ever dropped `shared` on a unique item, the item would bind to its
  ancestor and could be shown to the ancestor's readers. Not observed (0 of 124 in #3633, 0 of 54 in PR #3319, and
  v6: 0 of 470 on the 1.16 M-item production-shaped library, validation §2.1). The user chose to rely on Microsoft
  keeping this behaviour over spot-checking a sample of rows with `/permissions`.
- **v6, measured at scale:** one full walk of a 1.16 M-item library with all four `Prefer` values takes 42 min
  (1,162 pages, no throttling); `shared` was on exactly the 467 declared roots plus 3 test roots. Pages repeat
  ancestors (1.67 M rows for 1.16 M items), so rows are deduplicated by id.

Rejected:

- **`/permissions` on every item.** Exact, but about 5.7M resource units per production-sized full listing (about
  1.1M items), against a per-app budget of 1.2M–6M per 24 h. The prefilter costs about 2–3k units plus 5 per unique
  root.
- **SharePoint REST `HasUniqueRoleAssignments`.** Exact and cheap per item, but it needs a second API permission
  (Office 365 SharePoint Online), consented on every customer tenant, a second token and a REST client.

**Invalidation:**

- **v6: every row the `acl_cursor` re-sends is re-evaluated; `sharedChanged` is not needed.** `$select` drops the
  `@microsoft.graph.sharedChanged` annotation (validation §2.2), and the row is re-sent anyway. A re-sent row with
  `shared` gets its `/permissions` read (a new or changed ACL set); a re-sent row without `shared` that was a root is
  no longer one, and its subtree re-binds to the nearest ancestor root.
- Such a change sets the affected subtree's bindings to `unverified` and bumps `binding_version`, in the same
  transaction as the page's other effects.
- A re-sent folder marks only itself, never its descendants (PR #3319 §1.1). The affected subtree is therefore
  derived from the folder: every bound descendant.
- **A move re-binds even without any sharing marker.** A move under another ACL root changes the item's effective
  permissions, and Graph reports no `sharedChanged` for it (PR #3319 §1.1). Every moved item, and for a folder its
  subtree, is re-bound.
- The subtree is enumerated by `delta` on that folder, or by `children` paging, and re-bound.
- A permission change at the library or web level, a site-group membership change at web level, and a site lock
  always end the `acl_cursor` with `410 Gone`, even with full control (PR #3319 §1.1 item 2; v6: reproduced on the
  1.16 M-item library by adding 3 users to the Members group). The `content_cursor` is not affected. The `410` path
  is therefore a normal path, not an edge case: people join site groups often.
- **Permission rows never go through content processing.** The `acl_cursor` handles bindings only; content comes
  from the `content_cursor`. (v6: permission-only rows carry `cTag` and `eTag` anyway, so #3599's tagless abort is not
  triggered by them; validation §2.1.)
- **A `410 Gone` on the `acl_cursor`** (v7, slice 5 e2e 2026-10-13, change log approved after the parity test):
  1. Re-seed the cursor with `token=latest`, so new changes are tracked again within minutes, and queue a refresh of
     the site's group snapshots.
  2. Read the SharePoint change log (`POST _api/site/getchanges`, app-only, SharePoint-API `Sites.Selected` read)
     from the last good cursor's ticks, permission rows only. Map the changed list items to drive items and re-read
     `/permissions` only for them: a changed known root is refreshed, a folder or file that now has its own
     permissions becomes a new root with its subtree re-bound, a root that now inherits is removed. Measured: 34-49 s
     from the tenant change to the reader, independent of the library's size. Re-applying an overlapping row is
     idempotent (the step re-reads current state).
  3. A library- or web-level row cannot create a root below the library (a break below it is an item row), so it
     falls back to the refresh of known sets only: phase 1 the sets on the path of served files, committed first,
     then the rest. Other fallbacks (more than 120 items, an HTTP error, no token, an unmappable item, an unrecognised
     row, a failed read) run the same refresh and also queue a walk. SP group membership is not in the app-only log;
     the group snapshot refresh of step 1 covers it.
  4. A walk runs only for the first baseline (admin-started), after one of those fallbacks, and once a day for any
     drive with no completed walk in 24 h, as the safety net for whatever the log does not show. On a fallback, a
     folder that newly narrowed its permissions stays readable through its old parent's set until the refresh's path
     phase or the walk reaches it, so the fallback is a widening window, not only a delay; the fallback scenarios
     check that it stays within the bound. Until a needed walk
     finishes, bindings stay as they are; content is hidden only if data passes the staleness limit.

**Ingest:** a file's chunks and its binding are written in one transaction, conditioned on the drive's
`binding_version`. A mismatch leaves the file `unverified`. A write that hits the per-item database bound
(`extraction.crawler.item_timeout_s`, #3496) counts as not committed: the file stays `unverified`, and the cursor does
not advance past it.

**Writers without the drive lease (v5).** Folder Reindex (§4) and any later on-demand path write content and an
`unverified` binding only, then do `requested_gen += 1` on the drive so `sp-delta` verifies the binding under the
lease. They never write `verified`, never move the cursor and never renew `delta_synced_at`. (v7: such files already
exist in SharePoint, so they do not appear in a delta page. Each `sp-delta` run therefore also binds the drive's
`unverified` bindings to their nearest known ACL root and verifies them under the lease, fenced on the epoch.
Ancestry for bindings, removal by absence, the in-scope filter and Folder Reindex comes from one resolver,
`connectors/sharepoint/access/ancestry.py`, which follows Graph `parentReference` for items the walk has not seen and
replaces `change_scope._AncestryWalker` and `_item_left_the_collection`. Each ACL set records `parent_acl_set_id`, so a
root that loses its own permissions rebinds its subtree with one update.)

**Removal by absence (v5).** When a full listing (first walk, `410` re-enumeration) does not return a bound item,
the item is removed only after Graph confirms it left: reuse `_item_left_the_collection`
(`connectors/sharepoint/crawler.py:6625`, PR #3626), keyed on the binding's `(drive_id, item_id)` instead of the
collection, so files moved out of their source collection are covered too. Any Graph error keeps the item and drops
the drive's cursor, so the next walk lists in full again.

**Chunks are joined, not denormalized.** Retrieval joins `corpus_chunks.file_id` (indexed, migration `0098`) through
`sp_file_bindings` to the readable-set CTE. Denormalizing `acl_set_id` onto chunks is deferred until the benchmark in
§8 shows the join is too slow.

### 3.4 Reference behaviour and what we do not model

Two things are defined separately:

- **Authorization:** the user holds a principal that SharePoint grants read access to on the item.
- **Discovery:** Agnes additionally withholds content reachable only through a link capability (D11), as SharePoint
  search does.

The reference behaviour is therefore "authorized, and not withheld from discovery". It is intentionally
**narrower** than what SharePoint lets the user open, never wider.

**Site-level access restriction.** SharePoint Advanced Management lets a tenant admin put a policy on a whole site.
A file on such a site is then readable only by members of the groups the policy names, **even if the file itself is
shared with someone outside them**. So a file-level ACL alone would over-grant there. We model it (D15):

- Per site, at every reconcile, read whether *restricted site access* is on and which groups it allows. These are
  stored in `sp_site_policies` with the allowed groups as principals.
- When it is on, a file on that site is readable only if the caller passes the file ACL **and** holds one of the
  allowed-group principals.
- *Restricted content discovery* removes a site from organization-wide search and Copilot, while access stays
  unchanged. We model it as discovery: files on such a site are shown only to callers who hold a principal granted
  on the site root.
- **v7 addendum (product owner, 2026-10-12): if the policy state cannot be read, the site counts as not
  restricted.** With read-only consent (O2) restricted site access is never readable app-only, so the fail-closed
  fallback this line used to describe would hide every SharePoint file on the first customer's tenant. Instead Agnes
  warns where an admin adds a SharePoint connection or scope and next to the `read_model` switch, and the customer's
  IT confirms before the switch that neither policy is used. A policy that is read (`status = 'ok'`) and restricts
  the site is still applied as described above. Custom permission levels without "Open Items" get the same
  treatment (product owner, 2026-10-13, plan §1): the site is not hidden, and Agnes warns.
- On a tenant that does not use either policy, which is probably the customer's case, nothing changes.
- Whether both policies are readable app-only is a precondition (§9).

What we deliberately do not model:

- **Conditional Access** (device, location, session policies). Agnes is a separate client and cannot evaluate them.
  Content the policy would block for this user on this device is still shown. This is a documented residual
  (D15).

### 3.5 Membership snapshots

The user's **effective principals** are:

- their `entra_user`;
- the transitive `entra_group` set;
- the `m365_group_owners` groups they own;
- the `sp_site_group` groups that contain them or one of their groups;
- `tenant_members` and `tenant_all`, per the table in §3.2;

all taken from the **last complete snapshot**.

How snapshots are built:

- **Built from complete enumerations only.** A paginated read that fails midway keeps the previous complete snapshot
  in use and records the attempt as `failed` (v7: the attempt, not the snapshot; the snapshot stays valid until it
  is older than the staleness limit, so a Graph outage hides nothing before the limit, as §5 says). Membership is replaced **atomically** and never merged. That is how revocations are applied.
- **Kinds:**
  - A per-user Entra snapshot: `/users/{oid}/transitiveMemberOf`, `/users/{oid}/ownedObjects`, and `accountEnabled`.
  - A per-site SharePoint group snapshot.
- **An empty result is a valid snapshot.** Snapshots are stored as `(subject, generation, status, completed_at)` plus
  their members.
- **Derived freshness is the minimum of its inputs.** A site-group membership resolved through an Entra group is as
  fresh as the older of the two snapshots.
- **Disabled means nothing.** An account with `accountEnabled = false` has no principals.
- **A stale snapshot means no SharePoint content.** A caller whose effective snapshot is older than the staleness limit sees nothing,
  with no direct-grant fallback. This is D5 applied consistently.

### 3.6 The read predicate

**v6: the predicate is expressed as readable ACL sets first, then joined to chunks and files through the bindings,**
with a covering index `sp_file_bindings (acl_set_id, corpus_file_id) WHERE binding_state = 'verified'`. The
benchmark (validation §2.5, mirror-a shape) at production scale (12.7 M chunks): today's query 1.39 s for a common
term; the per-file form below 7.02 s; the ACL-set form 2.33 s for a broad reader and 1.95 s for a narrow one. A
denormalized `acl_set_id` on chunks took 11.7 s for a narrow reader at 2.9 M chunks, so it is rejected. The build
keeps a plan test with one broad and one narrow reader.

```sql
readable_sp_sets(user) :=
  SELECT s.id
  FROM sp_acl_sets s
  JOIN sp_drives d ON (d.connection_id, d.drive_id) = (s.connection_id, s.drive_id)
                  AND d.delta_status = 'ok' AND now() - d.delta_synced_at <= :max_age
  WHERE s.status = 'ok' AND now() - s.fetched_at <= :max_age
    AND EXISTS (SELECT 1 FROM sp_acl_set_principals p
                JOIN effective_principals(:user) e ON (e.kind, e.ref) = (p.principal_kind, p.principal_ref)
                WHERE p.acl_set_id = s.id AND p.version = s.version)

-- a chunk or file is readable when its binding is verified, points at a readable set, and its site passes §3.4:
--   ... JOIN sp_file_bindings b ON b.corpus_file_id = c.file_id AND b.binding_state = 'verified'
--       AND b.acl_set_id IN (SELECT id FROM readable_sp_sets(:user))
--       AND <site policy conditions below>
```

The per-file form, kept as the definition the set form must equal:

```sql
readable_sp_files(user) :=
  SELECT b.corpus_file_id
  FROM sp_file_bindings b
  JOIN sp_drives d        ON (d.connection_id, d.drive_id) = (b.connection_id, b.drive_id)
                          AND d.delta_status = 'ok'
                          AND now() - d.delta_synced_at <= :max_age
  JOIN sp_acl_sets s      ON s.id = b.acl_set_id
                          AND (s.connection_id, s.drive_id) = (b.connection_id, b.drive_id)
                          AND s.status = 'ok' AND now() - s.fetched_at <= :max_age
  JOIN sp_site_policies sp ON (sp.connection_id, sp.site_id) = (b.connection_id, b.site_id)
                          AND sp.status = 'ok' AND now() - sp.fetched_at <= :max_age
  WHERE b.binding_state = 'verified'
    AND EXISTS (SELECT 1 FROM sp_acl_set_principals p
                JOIN effective_principals(:user) e
                  ON (e.kind, e.ref) = (p.principal_kind, p.principal_ref)
                WHERE p.acl_set_id = s.id AND p.version = s.version)
    AND (NOT sp.restricted_access OR EXISTS (
          SELECT 1 FROM sp_site_policy_principals a
          JOIN effective_principals(:user) e ON (e.kind, e.ref) = (a.principal_kind, a.principal_ref)
          WHERE (a.connection_id, a.site_id) = (sp.connection_id, sp.site_id) AND a.list = 'access_allowed'))
    AND (NOT sp.restricted_discovery OR EXISTS (
          SELECT 1 FROM sp_site_policy_principals r
          JOIN effective_principals(:user) e ON (e.kind, e.ref) = (r.principal_kind, r.principal_ref)
          WHERE (r.connection_id, r.site_id) = (sp.connection_id, sp.site_id) AND r.list = 'root_granted'))
```

- **One row per file.** `EXISTS` keeps the result to one row per file, so counts stay correct.
- **`effective_principals(user)`** returns the empty set when any of these holds:
  - the user has no verified identity;
  - the account is disabled;
  - an input snapshot has never completed (no complete generation exists);
  - the last complete input snapshot is older than `:max_age` (v7: a failed refresh attempt alone does not empty
    the set; it only shows on the connection page).
- **`:max_age` is the staleness limit (D5): 24 h by default, set by an admin, clamped to 1–72 h.** (v4: ≤ 3 h; changed by H8b.)
- `can_read_file(user, file)` is defined by `sp_origin`:
  - **SharePoint origin (`sharepoint_bound` or `sharepoint_pending`; v7: `sharepoint`):** the file is in `readable_sp_files` AND the collection-grant rule
    (only if an admin restricted the collection) AND the audience class.
  - **`non_sharepoint`:** today's rule, unchanged.
- **The per-request cache TTL never exceeds the earliest expiry among its inputs.** Any change invalidates it through
  the coordination pub/sub, so every replica drops it.
- **v7 (N5): admins bypass the predicate as they bypass table policies.** A member of `Admin` with a `surface=all`
  credential reads every SharePoint-bound file; a `surface=stack` credential is filtered like any user. The bypass
  uses the same check as tables, so both sources change together (#4063).

### 3.7 Collections and zones

- **Scope collections become containers, not boundaries.** A scope still maps to one collection, which organizes
  documents but no longer decides access.
- **A collection's existence, name and counts** are visible only if the caller can read ≥1 document in it. Counts
  shown are counts of readable documents only (D13).
- **Zone collections stay in phase 1** as containers:
  - Their mirrored group grants become irrelevant, since the document predicate decides.
  - Admin-made narrowing on a zone is preserved.
  - Zones are retired in a later phase, once bindings are proven.
- **Files with unique permissions are ingested** under their own ACL set instead of being excluded.

## 4. Enforcement surfaces

| Surface | Change |
|---|---|
| Knowledge search, REST and MCP (`src/ingest/retrieval.py`, `knowledge_search.py`) | The predicate is applied inside **both** the body and the filename candidate queries, and in every count and embedding fetch, before any cap. v5: the audience-tier check that preview and raw apply (`_document_text_visible`) is applied here and to the `knowledge.duckdb` download too (H7). |
| Collection list, file list, preview, raw file (`collections.py`) | Per-file predicate, which also hides names and paths. Collections follow §3.7. |
| Chat document links (`app/chat/document_links.py`) | Per-file predicate. |
| Fact graph (`graph_pg.py`) | Claims are filtered by `corpus_file_id`. Everything shown is **projected from readable claims only**: node labels, attribute values, edge evidence and counts. One readable claim does not unlock a subject's other claims. **O1 decided (b):** an entity with no readable claim answers `404`, identical to an unknown id (today's behaviour, `tests/db_pg/test_graph_read_pg.py:561`). |
| Library entity facets and typeahead (`graph_pg.py:3950`, `:3982`; H7) | v5 row. Labels come from aliases with a readable file source only; facet membership and document counts use readable claims only, with audience tiers and `wrong`/`restricted` corrections applied. The typeahead matches readable labels only. Today they use `MIN(natural_key)` over all aliases and skip tiers and corrections. |
| Folder Reindex (PRs #3643, #3651, #3653, merged; O4) | v5 row; v6: close O4's three gaps. Who may start it follows O4. The answer, the Library page ("Files up to date as of", size warning) and the notification count and name readable documents only (D13). A pasted link to a folder the caller cannot open is refused with the same answer as a folder that doesn't exist. Reindexed files land `unverified` (§3.3) and become visible only after `sp-delta` verifies them. Its Graph calls go through the per-tenant rate limiter (§5.2). |
| Slack and Telegram channel answers | v7.1 (N4), as for tables: every channel mention runs as the person who mentioned the bot and the answer is posted in the thread, with no hold (H2's hold-and-ask flow is dropped). The thread notice a bound channel posts when the agent's scope has policied tables also names the SharePoint collections in scope. |
| Corporate memory (H3; v6: rebuilt, next-action mining deleted) | Each item revision stores a dependency manifest of `(corpus_file_id, content sha256)`, collected from the signals and proposal evidence behind it. It is served only to a caller who can read every dependency at read time; the check sits in the delivery funnel (`src/corporate_memory/delivery.py`) and in the readers that bypass it (`domain_items.py`, the pull bundle). v7: approval follows the same rule as for any source, automatic included (N6), but the manifest is written before the item is applied. Items made before the release carry no manifest and are delivered as today (N8). |
| Agent output file links (#3582) | v6 row. A link to a file an agent wrote from SharePoint content follows D17 (the agent's user produced it); the link carries no more than the run's caller could read. |
| Collection-derived SQL tables | v6 row. Already safe (H6: the crawl stores every SharePoint file as Markdown, so none becomes a `table_registry` row); the build adds a test that keeps it so. |
| Admin SharePoint wizard (tree, search, shard and split plans) | v7 (N5): no change; it keeps folder and file names, as admin table pages keep table data. |
| Aliases | `node_alias_sources` gains `corpus_file_id`. An alias is visible only through a readable file source. When a file is replaced or deleted, its rows are removed in the same transaction as its claims, and an alias left with no source is deleted. A legacy row whose collection-level source cannot be attributed to a file is hidden, even after the file moves. Legacy rows (collection-only) for SharePoint collections are hidden until re-extraction backfills them. |
| Graph corrections | A "revealed" correction never widens SharePoint-bound claims. |
| Maintained digests (`src/knowledge_digests.py`) | Each digest version keeps an immutable **dependency manifest** of `(corpus_file_id, content sha256)` for every file included. A version is served only to a caller who can read **every** dependency at use time; otherwise the route returns 404. Regeneration never feeds the previous output forward across a dependency that has been removed. When the source set shrinks, the digest is rebuilt from scratch. D7 applies for laptops (D14). |
| Agent memory notebooks | A memory stores the same kind of dependency manifest and enters a new turn only if the caller can read every dependency (D14). |
| Past chat transcripts | Kept and displayed, per D9. v7 (N7): continuing an old conversation re-feeds earlier turns into the model unfiltered, as for tables (D19 superseded). |
| Chat agent, shared agents, delegation (`src/agent_scope_intersection.py`) | An interactive call, an agent PAT and a delegation use the **human caller's** principals, never the agent owner's (§3.1). v7 (N3): schedules, "run now" and inbound triggers act as the owner, as for tables; the `/agents` builder warning that names policied tables in the agent's scope also names the SharePoint collections in scope. v7.1 (N4): a Slack channel mention, bound or not, acts as the mentioner. |
| `agnes pull` packages (`sync.py`, `knowledge_packaging.py`) | With `sharepoint.laptop_distribution=false` (the default): SharePoint-bound content, digests and embeddings are excluded, and every earlier package URL returns 403. With `true`: a per-user package carries a manifest of `(corpus_file_id, content sha256, binding_version, ACL set version)` plus the user's snapshot versions, the audience class and the collection grants. At **download time**, the manifest is re-checked against the predicate, and any mismatch rebuilds the package. The D7 residual is that an existing offline copy stays on disk until the next pull removes it, which the client test suite must prove. |
| Admin UI and APIs (`admin_sharepoint.py`, coverage, health, ingest runs) | v7 (N5): no change. An admin reads names, paths, claims and content there, as for tables. The connection page adds the count of ignored permission entries (N9) and of files with redeemed organization links and their redeemers (N1). |
| Logs, audit, telemetry | No document text. v7: names and paths may appear in operator logs, as for tables; the N9 log line carries ids only. |
| Artifacts | No change. An author may copy content into a published artifact and is accountable for it (D17). |

**Guards:**

- A contract test enumerates every route and MCP tool that returns corpus-, graph-, digest- or package-derived data
  and fails when one of them does not go through the predicate.
- Because route enumeration cannot prove the internal filtering, each surface also gets a leak test against the
  fixture inventory (§8).

## 5. Freshness

### 5.1 Signals

| Change in SharePoint | Signal | Target |
|---|---|---|
| File new, changed, moved or deleted | driveItem subscription on the drive root, then `delta` | minutes |
| Item permissions changed | the same subscription created with `Prefer: includesecuritywebhooks` (v6: measured on 1.16 M items, 32–34 s for file, folder and site-group changes, both consents); `delta` with `deltashowsharingchanges`, `deltashowremovedasdeleted` and `deltatraversepermissiongaps`, which marks items `@microsoft.graph.sharedChanged`. PR #3319: security notifications arrive in about 30 s, also with read-only consent; one revoke did not notify | minutes |
| Folder, library or web permissions changed; site lock | with full control, `sharedChanged` on the folder only (descendants re-bound by §3.3); otherwise, and always at library or web level, `410 Gone` and a full re-enumeration | minutes with full control; one re-enumeration otherwise |
| Entra membership or account status | 3 h snapshot; Entra membership changes never produce a SharePoint notification (PR #3319 §5.1) | ≤ 3 h |
| SharePoint group membership, site access policy | 3 h snapshot; v6: a membership change of a group with a web-level role also ends every `acl_cursor` of the site with `410` (validation §2.2). A security webhook fires for it in about 30 s (measured, validation §2.2); as a backstop every `acl_cursor` is also read every 5 minutes (one request when nothing changed). The `410` triggers the immediate refresh of §3.3 | minutes for a group with a web-level role (≤ 10 min if the webhook is lost); ≤ 3 h otherwise |
| Anything missed | 3 h reconcile: delta catch-up per drive and a refresh of every ACL set | ≤ 3 h |

`hierarchicalsharing` only marks which items carry their own sharing, and only on a delta listing (§3.3). It does
not return the ACLs themselves, so every marked root still needs its `/permissions` read (5 resource units each).
v6: the `@microsoft.graph.sharedChanged` annotation in the table above is dropped whenever the request uses
`$select`; the design does not depend on it (§3.3).

### 5.2 Refresh cadence and the staleness limit

v4 used one number, 3 h, for both how often permission data is refreshed and when stale data is hidden. v5 separates
them (H8b):

- **Refresh cadence: every 3 h** (D4, D6). Every drive, ACL set and snapshot is refreshed at `fetched_at + 2 h`, with
  jitter, so a working refresh keeps everything younger than 3 h. A successful refresh applies revocations, so
  revocation latency while Graph works is ≤ 3 h (§5.5).
- **Staleness limit: 24 h by default** (D5 as changed by H8b). Data older than the limit is hidden. The limit is
  reached only when refresh has failed for about 21 h in a row.
- **Configuration is clamped.**
  - Staleness limit between 1 h and 72 h.
  - Refresh interval + maximum jitter < staleness limit.
  - The server-config panel refuses anything else.
- **What the limit means.** It bounds **hiding** during an outage, not processing: stale data is hidden once the limit
  passes; a change is not necessarily processed within it.
- **Why not keep 3 h.** With 3 h, any Graph or worker outage longer than about an hour hides all SharePoint content.
  H8b accepted a longer exposure window during an outage in exchange for availability.
- **Cost is measured, not guessed.**
  - Each refresh costs pages, not calls. Per ACL root: `/permissions` pages. Per user: `transitiveMemberOf`,
    `ownedObjects` and the user read, each paginated. Per site: the group list, member pages per group, and the
    policy read.
  - A refresh scheduled for an entity that was refreshed recently is coalesced, and the reconcile skips entities
    whose refresh is not yet due.
  - The benchmark (§8) measures pages per day, queue wait and retry budget at production scale. The connection page
    shows the projected and actual load.
- **One rate limiter per tenant** is shared by all jobs, with capacity reserved for ACL and membership work, so a big
  content crawl cannot starve the refreshes that D5 depends on. More workers do not mean more Graph calls per second.
  v6: the limiter counts **resource units**, because that is what Microsoft limits per app and tenant: `/permissions`
  costs 5, a delta or list page 1–2. Measured on the small test tenant: about 1,100 units per minute before `429`
  (documented 1,250). Inside `$batch`, each sub-request can answer `429` with its own `Retry-After` (5–64 s
  observed): the client retries those sub-requests only, after the longest delay (validation §2.3).

### 5.3 Job model (no lost notifications)

- **The generic job dedup is not changed.** Freshness is tracked per drive in `sp_drives`, and the job queue is only
  a wake-up mechanism:
  - A webhook, reconcile or manual trigger does `requested_gen += 1` and enqueues an `sp-delta` job for the drive.
    The existing queued/running dedup may fold it into a live job; that is fine, because the counter carries the
    request.
  - An `sp-delta` job takes the drive lease (`lease_epoch += 1`) and **loops**:
    1. Read `target = requested_gen`.
    2. Process delta to the end.
    3. Commit `completed_gen = target` together with both cursors, fenced on its epoch.
    4. Re-read `requested_gen`. While `requested_gen > completed_gen`, repeat. Otherwise release the lease and exit.

    A request that arrives mid-run is picked up by the same job. Nothing is enqueued behind a running job.
  - **Recovery dispatcher.** A light scheduler row runs **every 5 minutes** and enqueues `sp-delta` for every drive
    with `requested_gen > completed_gen` and no live lease. A crash, or a request raced against lease release, is
    recovered within minutes, not at the next 3 h reconcile.
- **The cursor advances only after effects commit** (§3.3).
- **Separate job kinds:**
  - `sp-delta` per drive;
  - `sp-acl-refresh` per ACL set, in batches;
  - `sp-membership-refresh` per user batch and per site;
  - fact extraction as its own job, never chained in the crawl.
- **The webhook fast path** is `sp-delta` on that drive only:
  - no shard planner;
  - failed-item backlog replay moves to the reconcile run.
- **What replaces today's webhook path (v5).** Since #3449 the webhook handler reads delta itself, from a second
  cursor per drive, to decide whether a change touches a scope, holds that cursor while a crawl runs, and spaces
  crawls by `extraction.webhook_min_interval_s` (default 300 s). Under this design:
  - **v6: two cursors per drive, both owned by `sp-delta` under the same lease and generation counter.** The
    `content_cursor` is a plain delta and drives downloads, moves and deletes; the `acl_cursor` carries the four
    `Prefer` values and drives roots and bindings. v5 proposed one cursor, but every site-group membership change ends
    a `Prefer` cursor with `410` (validation §2.2), and with one cursor content freshness would stop for a full
    re-enumeration (42 min on 1.16 M items) each time. Reading each change twice costs one extra delta page per
    change, which is cheap. The re-enumeration after a `410` runs as its own job, never inside `sp-delta`, so it does
    not hold up content; files that arrive meanwhile stay `unverified` until the re-seeded `acl_cursor` or the walk
    has seen them. The handler's own cursor (`config.extraction.webhook_delta_cursors`) and the crawler's
    per-target delta links both go.
  - **The in-scope filter moves into `sp-delta`.** The handler only does `requested_gen += 1` and enqueues, so the
    window between the `202` and the enqueue becomes one database write. `sp-delta` skips out-of-scope items cheaply
    while it walks. Its ancestry walker (`change_scope.py`) is reused there.
  - **The held cursor is replaced by `requested_gen`.** A change that arrives during a run is picked up by the same
    job's loop (fixes #3525). A file moved out of a scope is seen by `sp-delta`, which unbinds it at once (fixes
    #3523).
  - **The minimum interval applies to content work only.** A page whose items changed only their permissions is
    processed at once; content downloads and fact extraction honour the interval. Throughput is bounded by the
    per-tenant rate limiter (§5.2), not by the interval.
- **Folder Reindex** (PRs #3643, #3651, #3653) stays a separate on-demand job on its own lane. It writes content and
  `unverified` bindings and bumps `requested_gen` (§3.3); it never takes the drive lease.
- **EXTRACTION lane slot count becomes a runtime setting.** The throughput cap is the per-tenant rate limiter, not
  the slot count.

### 5.4 Webhook preconditions and on-prem parity

- **Setup is part of connecting a source.** Minting the secret (vault: `sharepoint/<connection_id>/webhook_secret`)
  and creating the subscriptions with `includesecuritywebhooks` happen when the source is connected. Today (v5
  check) the secret still lives in the connection config (`admin_sharepoint.py:671`) and the subscription has no
  `includesecuritywebhooks`; both are part of the build. The new subscription also seeds the drive's delta cursor, so
  the first change after subscribing doesn't start a full crawl.
- **An instance Microsoft cannot reach** runs on the reconcile alone. Its freshness is then **≤ 3 h (one reconcile), not minutes**.
  This is accepted (D12), is shown on the connection page, and is recorded in
  `docs/on-prem-deployment.md` together with an Appendix A row for Microsoft Graph and SharePoint REST.

### 5.5 Revocation latency

| Change | Typical | Worst case while refresh works | Worst case while refresh keeps failing |
|---|---|---|---|
| Item permission removed (file) | minutes (webhook + `sp-delta`) | 3 h (reconcile) | hidden at the staleness limit (24 h) |
| Folder, library or web permission changed | minutes with full control; a full re-enumeration (`410`) without it (O2) | 3 h | 24 h |
| Removed from an Entra group; account disabled | ≤ 2 h | 3 h | 24 h |
| Removed from a SharePoint site group with a web-level role (v6) | minutes (webhook in about 30 s, `410`, snapshot refresh); ≤ 10 min through the 5-minute `acl_cursor` read if the webhook is lost | 3 h | 24 h |
| Site access policy turned on | ≤ 2 h | 3 h | 24 h |
| Graph unreachable, or consent revoked | — | — | hidden at 24 h |
| Offline laptop copy (distribution on) | next pull | never, for the file on disk | never |

Entra membership changes never notify a drive (PR #3319 §5.1), so the membership rows are bounded by the 3 h refresh,
not by drive webhooks. One revoke in PR #3319's tests produced no security notification; the 3 h reconcile is what
bounds that case. Update (#4639): Membership Change Tracking reads the tenant's `/groups/delta` and `/users/delta`
every 5 minutes and marks the people affected due, so with `GroupMember.Read.All` an Entra group change or a disabled
account is applied within about 5.5 minutes; see `docs/sharepoint-document-access.md` → *Freshness and latency*.

## 6. Consent and authentication

- **Microsoft Graph, app-only:**
  - `Sites.FullControl.All`, which Microsoft's delta documentation names for processing permissions. Full-control
    `Sites.Selected` is an alternative, to be proven on the test tenant (§9).
  - `User.Read.All`, for transitive membership, ownership and `accountEnabled`. v7: alone it is enough (experiments
    E-L and E-M, 2026-10-12): `transitiveMemberOf` (M365, dynamic and nested security groups), `ownedObjects` (M365
    and security groups) and `accountEnabled` answer complete ids; only group names are empty, and the snapshot needs
    ids only. `GroupMember.Read.All` alone answers `403` on all three.
  - `GroupMember.Read.All` (#4639), for Membership Change Tracking: `/groups/delta` with `members` and `owners`, and
    listing the members of a group that changed. Without it tracking is off and snapshots follow their schedule.
- **SharePoint REST, app-only**, for site-group membership and the site access policy (v6: **required**, not
  optional: 455 of 467 roots on the production-shaped library name a site group, and a Graph-only app gets `401` on
  SharePoint REST; validation §2.3):
  - A separate token audience (`https://<tenant>.sharepoint.com`).
  - Requires **certificate** authentication; the connector already supports certificate credentials.
  - Graph consent alone does not cover it.
  - v7: SharePoint-API `Sites.Selected` with a per-site grant works instead of `Sites.Read.All` (research
    experiment E-H, 2026-10-12). With site role `read`, the calls this design uses answer: site groups and members
    with visible membership (each member carries `AadObjectId.NameId`) and role definitions. Members of a group with
    hidden membership answer `403` below `fullcontrol`; under N9 such a group grants nobody, so `fullcontrol` only
    widens access to what SharePoint already grants. `roleassignments` and `IsSiteAdmin` need `fullcontrol` (`read`
    returns an empty admin list without an error), but the design reads neither: ACLs come from Graph
    `/permissions`, and site collection admins are readers through their `owner` entry (N2). The restricted site
    access read returns `{}` for every role, so it stays open (§9). Graph `/permissions` answers the same entries
    with Graph `Sites.Selected` at `read` as with `Sites.FullControl.All` (experiment E-I); `read` still gets the
    `410` path for folder, library and web permission changes (O2). Adding SharePoint-API `Sites.Selected` to an
    app that already has Graph `Sites.Selected` and a Graph-made `read` grant makes SharePoint REST answer within a
    minute, with no new grant (experiment E-K). Caveat from the documentation check: Microsoft documents the full
    `/permissions` list only for the owner (full control); that `read` returns it is observed, not documented, and
    could narrow. Fail closed covers it (affected files hide). The first customer grants `read` only (O2 decided
    (c)), so that risk is accepted and the connection page's consent check watches for it. A newly created app may answer Graph
    `401` for about 40 minutes while SharePoint REST already works; onboarding tests Graph explicitly.
- **Graph's `sharePointGroup` resource is not usable here.** It covers SharePoint Embedded containers, not
  classic-site groups.

## 7. Configuration and migration

### Runtime settings

All are keys in `instance.yaml`, edited in `/admin/server-config`, with no new environment variables:

(v6: the implementation plan groups them in one `sharepoint.access` section with one typed reader, and adds the
`sharepoint.read_model` switch of the switch-over; `laptop_distribution` arrives only with D7's `true` path.)

| Key | Default | Rule |
|---|---|---|
| `sharepoint.access.max_age_hours` | 24 (v4: 3) | the staleness limit (D5, H8b); 1–72 |
| `sharepoint.access.refresh_interval_hours` | 2 | refresh interval + jitter must be less than the staleness limit |
| `sharepoint.access.reconcile_interval_hours` | 3 | |
| `sharepoint.access.rate_limit_ru_per_minute` | 1,000 | resource units per minute per tenant and app; adapts down on `429` |
| `sharepoint.read_model` | `collection` | the switch-over (§7 step 3); removed in slice 8 |

v7: `sharepoint.laptop_distribution` is not added; only its `false` behaviour is built (packages never carry
SharePoint content), and the key comes with D7's `true` path.

Existing settings that stay (v5): `extraction.webhook_min_interval_s` (default 300 s, #3449) applies to content work
only (§5.3); `extraction.crawler.item_timeout_s` (default 300 s, #3475/#3496) bounds each item's download and
database statements, including binding writes.

### Superseded

- `acl_sync.interval_hours`;
- `acl_sync.sweep_interval_days` and the 07:00 sweep;
- `acl_guarantee_mode`;
- scope `access_mode`.

### Migration

1. **Schema.** New tables, plus `node_alias_sources.corpus_file_id`, in an Alembic revision. The DuckDB app-state
   backend answers a typed `501` for SharePoint content.
2. **Backfill.**
   - Per drive: build `sp_drives`, the ACL sets and `sp_file_bindings` from a full delta with the sharing
     preferences.
   - Bindings are keyed by `(drive_id, item_id)`, taken from `source_stable_id` and the scope's drive. v6: for site
     scopes the drive is not stored per file, so their bindings come from the first walk only.
   - A file moved out of its source collection keeps its binding.
   - **In `document` mode, a file that is not bound is hidden.** The switch happens after the first walk, and
     admins are told before it (D18).
3. **Cut-over (v7; the implementation plan §2 and §6 are authoritative).** There is one release line and one
   instance setting, `sharepoint.read_model`, with no deny gate, no `sharepoint.read_gate` and no second release.
   - `collection` (the default) is exactly today's rule, before the switch and after a rollback. After a rollback
     the content stream and the notification subscription return to today's path (#3449 handler, subscription
     without permission changes). A webhook secret that the switch moved into the vault stays there (it is never
     copied back into connection config); rotating it then writes the vault, in either mode. A connection whose
     secret never reached the vault keeps today's rotate route byte for byte.
   - The switch to `document` happens once, after every slice that converts a surface is deployed and the whole test
     plan passes, so no surface is left unconverted.
   - The one hard stop is that the origin classification has finished. Readiness (first walk, freshness, consents)
     is shown on the connection page; an unwalked or stale drive hides its content in `document` mode anyway.
   - There is no switch guard and no process registry: since `collection` is today's rule, no state makes `document`
     wider than `collection` (an unclassified file and an old process both follow today's rule).
   - Existing webhook subscriptions are recreated once with `includesecuritywebhooks`.
   - Libraries with sensitive documents are added only after slice 8 removes the switch.
   (v4–v6 described a two-release rollout with a deny gate, `sharepoint.read_gate`, revoked packages at Release A
   and a schema marker against rollback. It is superseded; see the v6 and v7 change logs in §13.)
4. **Cleanup.**
   - Delete only group memberships and grants the SharePoint sync itself wrote (`source`-tagged).
   - Never delete `entra:<oid>` groups shared with sign-in group sync.
   - Zones are retired in phase 3.

## 8. Verification

**v5: the end-to-end test plan** is published as an Agnes artifact in the "End-to-end test plan" content system
(`agnes/e2e-test-plan@1`): https://artifacts.agnes.keboola.systems/p/BbJeUL9mokxhg-kUO3Adld17. Its source is `docs/superpowers/specs/2026-10-08-sharepoint-document-level-access-e2e-test-plan.md`. It turns the list below into numbered scenarios with exit criteria. It also
covers TEAG-314's negative test (O1) and Folder Reindex (O4). It runs on the production-shaped tenant of #3776
("SharePoint test tenant: mirror the client's production corpus shape") once that exists. #3776 is not built yet:
the ETA is about 2026-10-23, probably on the next trial tenant, because the current trial ends 2026-10-29. Until then, a
provisional run uses the current test tenant. Users who sign in to Agnes during the run need licensed Entra accounts;
#3776's synthetic users are unlicensed and have no passwords.

- **The fixture inventory is the oracle,** not `sharedWithMe`, which is incomplete for this purpose and deprecated.
  - The test tenant holds a known inventory.
  - About 12 users cover these combinations:
    - a direct grant;
    - a nested Entra group;
    - M365 group owner-only and member-only;
    - a SharePoint site group;
    - Everyone and Everyone-except-external;
    - an org link and an anyone link, which must NOT grant;
    - a specific-people link;
    - a guest;
    - a disabled account;
    - a broken-inheritance folder and a unique-permission file;
    - a site with restricted site access, where a file is shared with a user outside the allowed groups (it must NOT be
      visible);
    - a site with restricted content discovery.
  - For each user, the expected set is the inventory's declared truth.
  - It is cross-checked with a delegated **content** download (`GET /items/{id}/content`) per item, which proves
    authorization.
  - Discovery expectations (link-only items, restricted sites) are asserted separately, from the inventory.
  - Links are never redeemed.
- **Every surface in §4** returns exactly the expected set for every user, including counts, aliases, digests and
  packages. v7: an admin with a `surface=all` credential reads everything (N5); with a `surface=stack` PAT, exactly
  their own set.
- **Timing and failure cases:**
  - grant and revoke;
  - a move across ACL roots;
  - inheritance broken and restored;
  - a webhook lost;
  - a worker crash mid-delta;
  - an expired snapshot;
  - consent revoked;
  - a `410 Gone` resync.
- **v6: validation run of 2026-10-10** on the #3776 tenant: `2026-10-10-sharepoint-document-level-access-validation.md`
  (root detection, change detection, permission reads, links, the predicate benchmark, and Run A of the test plan).
- **Scale benchmark** on the #3776 tenant (about 975,000 files in one library, 66,000–98,000 folders, depth up to 16,
  467 scope roots with broken inheritance; v4 assumed ~443k files):
  - R;
  - the initial load time;
  - daily call volume;
  - throttling;
  - retrieval latency with the predicate for users with high and low selectivity.
- `scripts/leak_matrix.py` is extended. PR #2702 ("Probe the knowledge graph in the leak-matrix sweep", open) adds
  the graph probes and reports entity existence separately from findings, which is the axis O1 turns on.

## 9. To verify before build

Settled by PR #3319 ("docs: SharePoint delta and permissions reference", about 90 experiments on the test tenant;
open, not yet merged), v5:

- **Full-control `Sites.Selected`** gives 410-free tracking of folder-level permission changes, like
  `Sites.FullControl.All`. With read-only consent, file-level changes still arrive (`sharedChanged`), and
  `/permissions` is fully readable, but folder, library and web changes return `410` (§10.5 there). D20 stands; O2
  records the read-only alternative.
- **Security webhooks** fire for permission changes in about 30 s, also with read-only consent. One revoke did not
  notify, so the reconcile stays the guarantee. Entra membership never notifies (§5.1 there).
- **Principal shapes** in app-only `/permissions` are documented in §4.2 there: `siteGroup` and an undocumented
  `sharePointGroup`; Everyone-except-external as `siteUser` with claim
  `c:0-.f|rolemanager|spo-grid-all-users/<tid>`; M365 group owners as `<gid>_o`; site collection admins as a synthetic
  `owner` entry on every item; deleted users and groups still listed; guests before redemption without an Entra id.
- **ACL roots** cannot be read from `listItem.hasUniqueRoleAssignments` (#3633). §3.3 uses `hierarchicalsharing` and
  `inheritedFrom` instead. #3633 measured both on 124 items with three app permissions: exact, including folder delta
  on a non-root folder.

Settled by the v6 validation (2026-10-10, production-shaped library, validation report):

- **`hierarchicalsharing` at scale:** exact on 1.16 M items (470 of 470 roots), 42 min per full walk, no throttling.
- **Cost of a `410` re-enumeration:** 42 min and 1,162 pages; frequent, because site-group changes cause it.
- **Permission-only delta rows carry `cTag` and `eTag`.**
- **The size of R and retrieval latency with the predicate:** the ACL-set form costs about 1.7× today's query for a
  broad reader and less for a narrow one (§3.6).
- **Throttling:** about 1,100 resource units per minute on a small tenant; per-sub-request `429` in `$batch`.
- **Site collection admins** are an `owner` entry on every item; they read in Agnes (N2, decided).
- **SharePoint search as a discovery oracle for redeemed links:** 9.5 h after redemption (2026-10-11 06:22 UTC),
  SharePoint search returns nothing to the redeemer of an organization link, while a direct reader finds the file.
  Opening is allowed, discovery is not; N1 follows it.

Still open:

- **Custom permission levels.** PR #3319 saw Graph report a custom level as `read` even when it lacked Open Items.
  v6 (validation E11): a level built from View Items, Open, View Pages and Browse User Information, without Open
  Items, is reported as `restrictedView`, and the user cannot download the file. Which other combinations Graph
  flattens to `read` is still open; the site's role definitions are readable app-only, so the build flags any site
  that defines a level without Open Items (implementation plan §1). Decided 2026-10-13 (product owner): such a
  site is not hidden. Agnes warns on the connection panel, in the wizard scope step and in the `read_model` help
  text that Graph may report the level as `read` and its holders may then read the content; the customer's IT is
  consulted before the switch (plan §6 step 6).
- **Site groups with hidden membership** (v6: measured, E10): such a group appears as an ordinary `siteGroup` entry
  and its members answer `403` through SharePoint REST with read-only consent. Whether a SharePoint-API full-control
  app can read them is not tested (no such app exists on the tenant); under N9 such a group grants nobody.
- **Restricted site access and restricted content discovery**: readable app-only or not. Needs a SharePoint Advanced
  Management licence on the test tenant. If not readable, a site using either policy stays hidden (D15 fallback).
- **The production tenant's rate limit** (it depends on its licence count) and the number of roots on its other
  libraries. The data-room connection (79 roots, 128,780 files) was not walked separately.

## 10. Decisions

Product decisions are recorded in §0 (D1–D20), §0.1 (O1, N1–N9) and §12 (H1–H8). v7: O1–O4 and N1–N9 are decided (§0.1).
The remaining unknowns are technical and are listed in §9. They are settled on the test tenant before the build plan
is final, and if one fails, the dependent decision (D15, D20, O2) comes back to the product owner.

## 11. Review log

Adversarial review, round 1 (OpenAI gpt-6-astra, high effort, 2026-09-30). Accepted and applied:

- organization and anyone links are capabilities, not grants;
- the site access policy and account status;
- digests and memories bypassing the predicate;
- alias provenance by file;
- stale bindings under fresh ACL roots;
- persisting the Entra identity;
- atomic membership snapshots and derived freshness;
- the principal taxonomy (owners, site-local groups, Everyone claims);
- `hierarchicalsharing` only marks roots;
- SharePoint REST auth for site groups;
- a durable per-drive generation instead of changing the generic job dedup;
- early refresh and a per-tenant rate limit;
- file-level provenance for moved files and source-tagged cleanup;
- download-time package checks;
- filtering before every candidate cap;
- the fixture inventory instead of `sharedWithMe`;
- keeping zones in phase 1;
- a join instead of denormalization.

Round 2 (same reviewer). Applied:

- the immutable `sp_origin` classification, so a pending or unbound file is hidden;
- the full SQL predicate, with site policy, composite keys, `EXISTS` and the stale-snapshot rule;
- independent Everyone claims driven by tenant settings;
- lease epochs and versioned fencing, and what renews `delta_synced_at`;
- a looping per-drive job plus a 5-minute recovery dispatcher, instead of a successor enqueue that the running-job
  dedup would swallow;
- authorization and discovery defined separately, with narrowings needing owner approval;
- dependency manifests with content hashes for digests, memories and packages, and transcript re-feed;
- a two-release deny-gate rollout;
- page-based cost accounting, a clamped max age, and "the bound is on hiding";
- identity uniqueness and relinking;
- alias cleanup;
- a content-download oracle.

## 12. Open decisions from the code analysis (2026-10-01)

A read-only analysis of `main` at `3a6d0ceb4` found the questions below. The code can't settle them, and §0 doesn't
cover them. Each needs a person to decide. Evidence is in `file:line` form at that commit.

| # | Decision | Why it is open | Options | Decided by |
|---|---|---|---|---|
| H1 | **Where the verified identity (§3.1) is stored** | Users sign in through `sso` with their Entra account. `sso` already writes `(tid, oid)` into the existing `user_external_identities` (migration `0079_sso_login`) and refuses a changed `oid` (`app/auth/providers/sso.py:309-420`). | **Decided (2026-10-01): reuse the existing table.** No new table; §3.1 reads the rows `sso` already writes, and its "at Microsoft sign-in" becomes "at Entra sign-in (`sso`)". The `microsoft` provider does not bind. PR #3150's `principal_identities` may generalise the table later (H8). | — |
| H2 | **SharePoint-derived answers in Slack channel threads (and linked Telegram groups)** | A channel @mention gets a public reply in the thread (`services/slack_bot/events.py:452-456`). The building blocks exist: an ephemeral message only the asker sees (`sender.send_ephemeral_to_user`), Block Kit buttons, and the `/agnes` "Share to channel" flow that keeps the answer server-side until the asker shares it (`blocks.share_to_channel_blocks`, `interactivity._on_share`). | **Decided (2026-10-01): the asker decides,** as if they wrote the message themselves (like D17). When a turn used SharePoint-bound content, Agnes holds the answer and shows the asker, privately: "This answer uses documents some people here may not be able to open", with **Post anyway** / **Post without details (may miss some)** / **Send only to me** (by DM). The middle button is an LLM rewrite without SharePoint facts and quotes, and is best effort. v7.1: **superseded by N4**: tables have no hold, so channel answers are posted in the thread as for tables, and channels bound to an agent run as the asker, as they already do on `main`. Engineering (v7.1): none; the hold is not built. | — |
| H3 | **Corporate memory, including next-action mining** | ✅ Re-verified 2026-10-01. When at least 3 distinct users accept the same suggested follow-up after an answer citing the same document, mining proposes a knowledge item titled "Follow-ups readers take after document `<ref>`", where `<ref>` is the name the answer cited, and whose content is those follow-up texts (`app/worker/kinds_next_action_mining.py:31`, `:195-212`). It is always `pending` until an admin approves it. An approved item with a NULL audience is served to everyone (`src/repositories/knowledge_pg.py:343`). ~ Session-transcript extraction (`services/session_processors/verification.py`, off by default) can also turn SharePoint-derived facts from analyst sessions into items. | **Decided (2026-10-01): a tip is shown only to a user who can open every file it came from.** D14 is extended to corporate memory: each item stores a dependency manifest, re-checked at read time. | — |
| H4 | **How far D2 reaches into admin views** | **Decided (product owner, 2026-10-01): best effort.** An admin may *see* SharePoint content incidentally, in transcripts, session facets and debug views (`app/api/admin_chat.py:298`, `admin_sessions.py:546`, `admin_user_sessions.py:217`, `src/session_analysis/prompt.py:72-102`, `admin_extraction.py:2657-2690`). That is a documented residual, with no redaction. An admin must not *actively receive* SharePoint content from the graph, search or retrieval: on those surfaces D2 holds in full (no admin bypass, §3.6). v7: moot, D2 is superseded by N5 (admins bypass as for tables). | Nothing left to decide. Engineering: state the residual in the admin docs, and drop the admin-view rows from §4. H5 (export) stays open, because an export actively sends content out. | — |
| H5 | **Conversation export and span content export** | When `observability.content_export` allows it, tool outputs and raw extraction prompts (document text) leave the instance (`src/conversation_export.py:217-227`, `src/observability/llm_tracing.py:263-271`, `connectors/sharepoint/facts_extraction.py:2779`). | **Decided (2026-10-01): the admin's choice, documented.** Export of SharePoint content stays under the admin's `content_export` setting. The docs and the setting's hint state plainly that SharePoint text leaves the instance when it is on. A documented residual, like H4. | — |
| H6 | ~~SharePoint spreadsheets that become catalog tables~~ | **Closed (2026-10-01): the premise was false.** The crawl converts every SharePoint file, spreadsheets included, to markdown and stores it as `<stem>.md` (`connectors/sharepoint/crawler.py:4785`, `:5031`), so `ingest_file` never takes its tabular branch (`src/ingest/runner.py:132-150`, keyed on the stored extension). Uploads into a SharePoint-managed collection are refused (`app/api/collections.py:1635`). Only user-uploaded files become `source_type='collection'` tables. A spreadsheet's content is governed as document text, by the normal per-document rule. | — | — |
| H7 | **Fix the live leaks now on the current model, or wait for this design** | **Decided (product owner, 2026-10-01): the leaks must be plugged as part of this design**, not left as residuals or follow-ups. Each one becomes a §4 row with its own leak test (§8). ✅ Re-verified 2026-10-01: (1) Library facet labels and typeahead. They list only entities that have a claim in a readable collection, but label them with `MIN(natural_key)` over **all** their aliases, including aliases minted from unreadable collections. They also skip audience tiering and `wrong`/`restricted` corrections, which is a deliberate performance approximation (`graph_pg.py:3950`, `:3982`, `:3994-4070`); (2) a shared agent's `auto` memory: a note written in one user's session is `active` at once (`app/api/agent_memory.py:256`) and is loaded into every later session of that agent, whoever runs it (`app/chat/agent_profile.py:1074-1097`, `app/chat/manager.py:3254`); (3) `knowledge_search` and the `knowledge.duckdb` download skip the tier check that preview and raw apply (`_document_text_visible`, `app/api/collections.py:2518`). This matters only for collections with audience classes configured (`app/api/knowledge_search.py:292`, `:458`). The fail-open paths of the current ACL sync are removed together with the sync itself, which the new model replaces: transport and DB errors skipping the staleness check (`graph_client.py:306-319`), sweep truncation overwriting exclusions (`acl_sync.py:1395`), and memberships it can't revoke (`user_group_members_pg.py:218-236`). | Engineering: add the missing §4 rows, and decide whether any leak ships ahead of the main release as its own PR. | — |
| H8 | **One model across this spec and PR #3150 (`zs/source-permissions-map`)** | PR #3150 is a draft (71 commits, 12 of 12 phase-1 tasks with commits, in whole-branch review). Its **implementation** is BigQuery-only; its **design** covers every source, SharePoint included (its phase 3), with `principal_identities`, a generic `mirrored_acl` mirror engine, provenance on derived content, and a 24 h staleness default. | **Decided (2026-10-01):** (a) **Align, then build SharePoint inside #3150's model.** Petr and Zdeněk agree on three shared pieces before building: identity (H1), the mirrored-permission store, and staleness. Then this spec is built as the first `mirror`-mode source of #3150's design. (b) **Staleness: 24 h by default, configurable by an admin.** This supersedes D5's 3 h. It applies only while permission refresh is failing; normal changes still arrive within minutes through webhooks and the reconcile. After the limit, SharePoint content is hidden until a refresh succeeds. **v5 update (2026-10-08):** PR #3150 was closed on 2026-10-05 without merging. Its BigQuery parts landed as #3427–#3430, and its design as `docs/superpowers/specs/2026-09-30-source-native-permissions-design.md` (#3392). `principal_identities` and `mirrored_acl` exist only in that spec, which still lists SharePoint with delegated Graph and as rollout step 3. (a) now points at that spec; who owns the store is O3. (b) is applied in D5, §3.6, §5.2 and §7. | Petr, Zdeněk |

**To check on the customer instance, to know which leaks are live today** (read-only, by someone with access):

- whether any shared agent runs with `auto` memory;
- whether there are Slack channel bindings, approved next-action memory items, or digests over SharePoint collections;
- whether `content_export` is enabled;
- whether `entra:*` groups hold `microsoft_sync`- or admin-written memberships;
- (v5) whether any SharePoint scope is in `access_mode: mirrored`. If so, #3633 means its sweep has excluded and
  purged every child of the scope root; check `acl_sweep_last_run.unknown_probes` and the `sharepoint_acl.content_purged`
  audit rows. A mirrored drive or site scope was never swept at all, so its unique-permission files are ingested under
  the scope's grants (§1).

## 13. Change log

### v7.2, 2026-10-13

| Change | Where | Why |
|---|---|---|
| O2 re-decided (b): read-only `Sites.Selected` on Graph and SharePoint plus the SharePoint change log (`POST _api/site/getchanges`) after a `410`, with (c) (known-set refresh and walk) as the fallback; a walk runs only for the first baseline, after a fallback, and daily | §0.1, §3.3, §6 | Parity test (REPORT §12.6): with Sites.Selected read, app-only getchanges shows folder breaks, grants and revokes with the item id within 0.35 s; slice 5's e2e applied folder changes 34-49 s after the change, independent of library size. SP group membership is not in the app-only log and stays on the snapshot refresh. |

### v7.1, 2026-10-12

| Change | Where | Why |
|---|---|---|
| N4 re-decided (A): every Slack channel answer runs as the person who mentioned the bot and is posted in the thread; H2's hold, the buffering and the residual mode check for it are dropped; the bound-channel thread notice names SharePoint collections | §0.1, §3.1, §4, H2 | `sp-acl-impl-lead` found during slice 1, and `main` confirms, that bound channels run as the mentioner, not the owner. Under "same as tables", H2 was stricter than tables. Product owner, 2026-10-12. |

### v7, 2026-10-11

The product owner decided N1–N9. The common rule: SharePoint behaves the same as tables do today; where that is
wider than the data's own rules, the risk is tracked for both sources in #4063 (Security: data access wider than the
data's own rules (owner-run triggers and bound Slack channels, admin bypass)).

| Change | Where | Why |
|---|---|---|
| N1–N9 decided; the "same as tables" rule | §0.1 | Product owner, 2026-10-11. |
| D2 superseded: admins bypass the predicate with a `surface=all` credential, as for table policies | D2, §1, §2, §3.6, §4, H4 | N5. |
| D16 refined: schedules, "run now" and inbound triggers act as the owner; artifact watch as the watcher | D16, §3.1, §4 | N3; only the owner can create or start them and only the owner sees the output (code check of `main`). |
| Bound Slack channels run as the owner and post publicly; the hold flow stays for unbound channels (superseded in v7.1, see the N4 row at the end) | §4, H2 | N4. |
| D19 superseded: a continued chat is not filtered | D19, §4 | N7. |
| Corporate memory: same approval rule as any source, manifest written before apply; old items delivered as today | §4 | N6, N8. |
| An unmapped or unexpandable entry grants nobody, counted and logged | §2, §3.2, §4 | N9; E10. |
| `document` mode is switched on once, after all converting slices and the whole test plan | §7 | Product owner, 2026-10-11: the slices are built in days, so a partial switch after slices 3–5 would hide derived content for a short time and is not worth a split rollout. |
| Redeemed organization links grant nobody but are counted on the connection page and logged | §0.1, §3.2 | N1 (option A). |
| Redeemed organization links: SharePoint search does not return the file to the redeemer after 9.5 h | §3.2, §9 | Validation G2 recheck; supports N1. |
| O1(b) needs no customer sign-off on the reworded TEAG-314 | §0.1 | Product owner, 2026-10-12. |
| O4 decided (b): Folder Reindex needs the caller to be able to open the folder in SharePoint | §0.1, §4 | Product owner, 2026-10-12. Same rule as reading; it closes the pasted-link path and keeps the feature for users. Table source refresh is admin-only, but Folder Reindex is a shipped user feature. |
| O3 decided: this plan ships its own SharePoint tables; they move onto the source-native store once that is implemented | §0.1 | Agreed with Zdeněk Šrotýř, 2026-10-12. |
| Graph `User.Read.All` alone is enough for membership snapshots; `GroupMember.Read.All` is not needed | §6 | Experiments E-L and E-M, 2026-10-12. Superseded in part by #4639: `GroupMember.Read.All` is needed for Membership Change Tracking, not for the snapshots. |
| O2 decided (c), superseded by v7.2 (b): read-only `Sites.Selected` (site role `read`) on Graph and SharePoint | §0.1, §6 | Product owner, 2026-10-12: the customer will not grant full control. Folder, library and web permission changes take the `410` path; hidden-membership groups grant nobody (N9). |
| The dependency store keeps a SharePoint name (`sp_content_dependencies`) and maps onto the source-native `provenance` at the O3 move | §4, plan §2a | Product owner, 2026-10-12: a generic name now would compete with the source-native design's own `provenance` (§3.6 there). |
| Plan review (Gemini, structural, 2026-10-12): no switch guard or process registry; one typed `sp_enforced` field and four named mode checks; the scope emits readable relations; `sp_origin` holds only the origin; one ancestry resolver with `parent_acl_set_id`; `sp-delta` verifies `unverified` bindings; existing subscriptions recreated with `includesecuritywebhooks`; generic dependency store with `legacy` records | §3.3, §7 | The guard protected availability, not security, once `collection` mode became today's rule; Folder Reindex files would otherwise stay hidden; the other changes delete duplicated state and helpers. |
| H2 unchanged: in a channel not bound to an agent, the whole turn is buffered (superseded in v7.1: no hold at all) | §4, H2 | Gemini review 2026-10-12 proposed streaming until the first SharePoint mark and holding only the rest; the product owner rejected it on 2026-10-12 in favour of the simpler always-buffer flow. |
| A failed refresh attempt (membership snapshot or ACL set re-read) keeps the last complete version in use until the staleness limit; only a missing or too old complete version hides | §3.2, §3.5, §3.6 | Devin review on #4162: "any input snapshot is `failed`" contradicted the 24 h staleness window (§5), since one transient Graph error would hide everything at once. |
| SharePoint-API `Sites.Selected` (site role `read`) is enough for site groups and role definitions | §6 | Research experiment E-H, 2026-10-12; the client already uses `Sites.Selected` for Graph. |
| `collection` mode stays exactly today's rule; sensitive libraries are added after the switch is removed | §7 | Product owner, 2026-10-11: today every user may read every ingested document, so S21 is not a leak there; hiding files before the switch would only take content away. |

### v6, 2026-10-11

Measured on the production-shaped test tenant of #3776 (SharePoint test tenant: mirror the client's production corpus
shape) and checked against `main` at `e9492a3dcf`. Evidence: `2026-10-10-sharepoint-document-level-access-validation.md`.

| Change | Where | Why |
|---|---|---|
| O1 decided (b): no readable source, no entity | D8, §0.1, §4 | Product owner, 2026-10-10. Today's code already behaves so. |
| Two cursors per drive (`content_cursor` plain, `acl_cursor` with `Prefer`) under one lease and generation | §3.3, §5.3 | A site-group membership change ends every `Prefer` cursor with `410` (measured); one cursor would stop content freshness for 42 min each time. |
| `410` on the `acl_cursor`: refresh known ACL sets and site groups at once, re-seed, re-enumerate in the background | §3.3, §5.1, §5.5 | Most `410` causes change only those; a full walk takes 42 min. |
| No dependence on `sharedChanged`; every re-sent row is re-evaluated from `shared` | §3.3, §5.1 | `$select` drops the annotation (measured). |
| `hierarchicalsharing` confirmed at scale | §3.3, §9 | 470 of 470 roots on 1.16 M items. |
| Principal mapping table; `application` and organization/anyone links (with their redeemers) grant nobody explicitly | §3.2 | 288 and 301 of 467 roots carry them; unmapped would hide 62 % of roots. A redeemed organization link is a lasting SharePoint grant (measured), hence N1. |
| SharePoint REST consent required | §6, O2 | 455 of 467 roots name a site group; Graph-only apps get `401`. |
| Rate limiter in resource units; per-sub-request `429` retry in `$batch` | §5.2 | 144 of 471 sub-requests throttled without retry; ~1,100 units per minute on a small tenant. |
| Predicate as readable ACL sets joined through bindings; denormalization rejected | §3.6, §3.3 | Benchmark: 2.16 s vs 6.46 s (broad reader), 0.47 s vs 11.7 s (narrow reader, denormalized). |
| §1 updated: Folder Reindex merged; mirrored mode confirmed destructive and not reversible; no caller identity in repositories; no drive id per file; unattended runs act as owner; corporate memory rebuilt | §1 | Code survey of `e9492a3dcf` and the local run. |
| New §4 rows: agent output file links, collection-derived SQL tables, admin wizard, ingest runs and data-source labels | §4 | Code survey. |
| O4's three gaps; new decisions N1–N9 | §0.1 | Folder Reindex merged as designed for collections; code survey. |
| §9 split again: items settled by the validation | §9 | Validation. |
| Switch-over by `sharepoint.read_model` (`collection` until ready, then `document`) instead of hiding everything at Release A | §7 | Hiding SharePoint content for the months the build takes is not acceptable on an instance in daily use; `collection` mode is today's behaviour, so no wider path is added. |

### v5, 2026-10-08

Re-checked against `main` at `9bcc331e83` after the SharePoint changes merged 2026-10-01..07, and the open PRs
for Folder Reindex. Tracking: #3787 (SharePoint document-level access: update design to v5 and add an e2e test plan).

| Change | Where | Why |
|---|---|---|
| Staleness limit 24 h by default, set by an admin (1–72 h); refresh still every 3 h | D5, §2, §3.3, §3.5, §3.6, §5.2, §5.5, §7 | H8b (2026-10-01) superseded the 3 h in D5. v4 used one 3 h value for both refresh and hiding; v5 separates them, so an outage of more than about an hour no longer hides everything. |
| New §0.1 with open decisions O1–O4 | §0.1, §10 | v4 said no product question was open. New evidence opened four. |
| O1: entity existence for a user without access | §0.1, §4 fact graph row | The access model agreed with the customer on 2026-09-17 and TEAG-314's negative test (TEAG-90's done-when) want existence visible and content hidden; D8 and today's code hide existence. |
| O2: full control or read-only plus `site/getchanges` | §0.1, D20, §5.5 | PR #3319's tenant tests: with read-only consent, folder-level changes return `410`. PR #3420 proposes the change log instead of full control. |
| O3: which document owns the permission store | §0.1, H8 | PR #3150 closed; its design moved to the source-native permissions spec, and #3420 claims the same store. |
| O4: who may start a Folder Reindex | §0.1, §4 | Folder Reindex (#3622) authorizes by collection and reveals counts, which conflicts with D1 and D13. |
| §1 rewritten for current main | §1 | #3449 (webhook in-scope filter, own delta cursor, 300 s minimum interval, held cursor), #3626 (removal on a full listing, Graph-confirmed), #3599 (tagless file fails the crawl), #3475/#3496 (per-item time budget), #3633 (unique-permission probe always unknown), Folder Reindex PRs. |
| ACL roots from `hierarchicalsharing` + `inheritedFrom`, not `hasUniqueRoleAssignments` | §3.3 | #3633: Graph has no such property. PR #3319 found two signals that work. |
| #3633's chosen signal: `/permissions` per item; delta with `hierarchicalsharing` as prefilter; root row as positive control; no sampling canary; per-item `/permissions` on everything and SharePoint REST rejected | §3.3, §5.1, §9 | #3633 measured both signals on 124 items with three app permissions (2026-10-08). `hierarchicalsharing` works only on a delta listing. |
| Drive and site scopes never swept; a mirrored scope with no successful sweep is crawled in full | §1, §12 | Found by #3633; fail-open in today's code. The v5 model hides a file until its binding is verified. |
| Moves re-bind without any sharing marker; `sharedChanged` marks only the item; `410` is a normal path | §3.3, §5.1 | PR #3319 §1.1. |
| Permission-only items bypass content processing and the tagless abort | §3.3 | #3599 would otherwise stop `delta_synced_at` and hide a whole drive. |
| Writers without the lease (Folder Reindex) write `unverified` bindings and bump `requested_gen` | §3.3, §5.3, §4 | Folder Reindex is a second content writer outside the job model. |
| Removal by absence reuses `_item_left_the_collection`, keyed on the binding | §3.3 | #3626 built the guard; keying on the collection misses files moved out of it. |
| One delta cursor per drive; the in-scope filter moves into `sp-delta`; the minimum interval applies to content only | §5.3 | #3449 added a second cursor per drive and an interval that would delay permission changes. Fixes #3523 and #3525. |
| New §4 rows: Library facets, Folder Reindex, Slack/Telegram channels, corporate memory; tier check in knowledge search | §4 | H2, H3 and H7 asked for them; Folder Reindex is new. |
| §9 split into settled (by PR #3319) and still open | §9 | #3319 answered most v4 questions and raised new ones (custom levels, hidden-membership groups, site admins). |
| §8 points at the e2e test plan; scale figures from #3776 | §8 | #3787 asks for the plan. #3776 measured about 975,000 files, not 443,000. |
| H8 updated | §12 | PR #3150 closed on 2026-10-05. |

### v4, 2026-09-30

Two rounds of adversarial review (§11); product decisions D1–D20.

### 2026-10-01 (between v4 and v5)

Open decisions H1–H8 from the code analysis, all decided the same day (§12).
