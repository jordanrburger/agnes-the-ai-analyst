# SharePoint document-level access: validation on the production-shaped tenant (2026-10-10)

Tracking: GitHub #3787 (SharePoint document-level access: update design to v5 and add an e2e test plan), Linear TEAG-90
(Role-based access to documents and data). Design: `2026-09-30-sharepoint-document-level-access-design.md` (v6 after
this report, v7 with the decisions N1–N9). Implementation plan: `docs/superpowers/plans/2026-10-11-sharepoint-document-level-access.md`.

This report checks the design's assumptions against a real SharePoint library of production size, and checks today's
code (`main` merged at `e9492a3dcf`) on a local instance. Every number below was measured on 2026-10-10 unless a row
says otherwise. Raw evidence (scripts, request logs without tokens, JSON results) is in the knowledge-graph-ACL
worktree under `.scratch/validation/` (`PROGRESS.md` is the run log); it is not committed.

## 1. Environment

| Item | Value |
|---|---|
| Tenant | test tenant `agnesdocumentingestion` (M365 E3 trial, ends 2026-10-29). No production system was touched. |
| Library | `/sites/mirror-a`, `Documents`, built by #3776 (SharePoint test tenant: mirror the client's production corpus shape): 1,160,149 items, 186,521 folders, 973,628 files, 467 roots with unique permissions, 79 synthetic users, 3 site groups, 1 Entra group, 220 organization links, 1 people link. |
| Fixture | `Documents/zz-acl-analysis-2026-10-10/` with `A/`, `B/`, `C/` and 8 synthetic files, built for the e2e test plan. `B/` has broken inheritance (Entra group `e2e-G-proj`, Read); `A/unique.xlsx` has broken inheritance (`e2e-p-direct`, Read); `B/linked.docx` has an organization link. Recorded in the tenant record. |
| Personas | 8 licensed users `e2e-p-{full,a-only,direct,link,none,admin,nosso,disabled}`; `p-full`, `p-a-only`, `p-disabled` in the site Members group; `p-full`, `p-disabled` in `e2e-G-proj`. Delegated sign-in (username and password) works, so each persona's real SharePoint access can be checked. |
| Apps | `sp-crawler`: Graph `Sites.Read.All` (production has the same consent). `sp-loader`: Graph `Sites.FullControl.All`. `research-delta-sprest`: SharePoint API `Sites.Read.All`. `research-delta-lab`: Graph `Sites.FullControl.All`, `Group.Read.All`, `GroupMember.Read.All`, `User.Read.All`. |
| Agnes | local instance from this branch (`e9492a3dcf`), own Postgres database and data directory, connection `sp-crawler`, scopes `A/`, `B/`, `C/` in `manual` mode, LLM fact extraction with Claude Haiku 4.5 (total LLM cost of the night: under 0.05 USD). |
| Predicate benchmark | local Postgres 16, a separate database, the real mirror-a shape (973,628 files bound to 467 ACL sets), 2.92 M and 12.66 M synthetic chunks. |

## 2. Results

Status: ✅ confirmed, ❌ the design (or today's code) is wrong, ⚠ confirmed with a condition the design must state.

### 2.1 Finding ACL roots at scale

| # | Experiment | Result | Status |
|---|---|---|---|
| E1 | One full drive delta of the 1.16 M-item library, `sp-crawler` (Read.All), all four `Prefer` values combined (`hierarchicalsharing, deltashowsharingchanges, deltashowremovedasdeleted, deltatraversepermissiongaps`), `$top=999` | 1,162 pages, 1,671,400 rows for 1,160,162 distinct items, **2,502 s (42 min)**, 2.15 s per page on average, **0 × 429**, 0 errors. 186,522 items came more than once (ancestors are re-sent; the drive root comes on every page), so a consumer must deduplicate by id. | ✅ |
| E1 | `shared` facet vs the 467 roots the #3776 manifest declares | `shared` on exactly 471 rows: the drive root, the 467 manifest roots, and 3 fixture roots. **0 missing, 0 extra.** Combining the four `Prefer` values does not break `hierarchicalsharing`. | ✅ |
| E1 | Files without `cTag`/`eTag` in a full listing | 0 | ✅ |
| E5c | A permission-only delta row (file grant) | carries `cTag` and `eTag`, so #3599's tagless abort is not triggered by permission changes. Closes that §9 item. | ✅ |
| E6 | SharePoint REST list query with `HasUniqueRoleAssignments` (`$top=5000`) as an alternative way to find roots | 233 pages, 1,160,161 items, **83 min**, no throttling: slower than the Graph delta, so not a faster path. It found exactly **470** items with unique permissions, the same 470 as E1's `shared` rows: an independent confirmation of `hierarchicalsharing` on the whole library. | ✅ (path rejected, result confirms E1) |

### 2.2 Change detection at scale

Fresh cursors (`token=latest`) on the 1.16 M-item drive, one action each, read 20 s and 80 s later.

| Action | Read.All + `Prefer` | FullControl + `Prefer` | Plain delta (no `Prefer`) | Status |
|---|---|---|---|---|
| Grant on a file (break inheritance with copy + add a user) | the file and its ancestors, file with `shared` | same | nothing | ✅ |
| Grant added on a folder that already has unique permissions | **`410 resyncRequired`** | the folder with `shared` | nothing | ✅ (O2) |
| Move a file into a folder with other permissions | the file, no `shared` (it now inherits) | same | the file | ✅ |
| Add 3 users to the site **Members** group | **`410`** | **`410`** | nothing | ❌ design cost assumption |
| The same file grant with cursors created **without `$select`** | the file with `@microsoft.graph.sharedChanged: true` | — | — | ⚠ |

Webhooks (E9): two subscriptions on the drive root with `Prefer: includesecuritywebhooks`, one per consent, a
receiver behind a temporary tunnel. **Every one of seven actions notified both subscriptions in 32–34 s**, including
3–8 s for the admin call that made the change: a content edit, a file grant, a file reset, a folder grant, a folder
revoke, adding a user to the Members group and removing them. So a site-group membership change does notify at this
scale.

What this means:

- **A site-group membership change ends every `Prefer` cursor of the site, whatever the consent.** With one cursor per
  drive (v5 §5.3), each such change costs a full re-enumeration (42 min here) and stops content freshness for that
  time. In real tenants people join the Members group often. A plain cursor is not affected.
- **`$select` drops `@microsoft.graph.sharedChanged`.** The design must not depend on that annotation. It does not need
  it: with `hierarchicalsharing`, a changed item is re-sent with or without `shared`, and that is enough to decide.
- **With Read.All, every folder-level permission change costs a full re-enumeration.** This strengthens O2's
  recommendation of full control.
- **Webhooks are fast for every kind of change measured (about 30 s),** so the minutes target holds when a
  notification arrives. PR #3319 saw one revoke without a notification, so a cheap periodic read of each cursor stays
  as the backstop.

### 2.3 Reading permissions

| # | Experiment | Result | Status |
|---|---|---|---|
| E3 | `/permissions` of all 471 roots, `$batch` of 20, Read.All | All 471 read. A first run without retry got **144 of 471 sub-requests `429`**. Honouring each sub-request's `Retry-After` (5–64 s): 41 retries, **128 s** in total, about 3.7 reads per second, which is about 1,100 resource units per minute: the documented per-app limit of a small tenant (1,250 per minute). | ⚠ the client must retry per sub-request |
| E3 | Entry kinds on the 471 roots | `user` 3,956 (`grantedToV2.user.id` is the Entra object id, checked against Entra); `siteGroup` 1,368 (only Owners, Members, Visitors); `link` (organization) 301; `application` 288; `group` (Entra) 14; `link` (specific people) 1. The site collection admin is an `owner` entry on every item. | ⚠ see below |
| E3 | Direct vs inherited | 470 roots have direct entries; the drive root has only inherited ones. Key presence of `inheritedFrom` decides, as #3633 found. | ✅ |
| E2 | Site group members through SharePoint REST, app-only | Graph-only apps get `401`. The SharePoint-API app reads the groups and members. Each member carries `AadObjectId.NameId`, which is the Entra object id (checked). 312 `SharingLinks.*` groups and the Limited Access groups answer `403` (members only), but they never appear as `siteGroup` in `/permissions`, so they do not make ACL sets partial. | ✅ (consent needed) |
| E8 | Directory reads for membership snapshots | `transitiveMemberOf`, `ownedObjects`, `accountEnabled` and group `transitiveMembers` answer `403` for every app with only `Sites.*`, and `200` for the app that also has `GroupMember.Read.All` and `User.Read.All`. Which of the two is strictly needed was not isolated. | ✅ (consent needed) |
| E11 | A custom permission level without "Open Items" (View Items, Open, View Pages, Browse User Information) given to `p-none` on a fixture file | Graph `/permissions` reports the role as **`restrictedView`**, not `read`; `p-none` can read the item's metadata (`200`) but not its content (`403`). The site's role definitions are readable app-only through SharePoint REST. | ✅ (mapper: only `read`, `write`, `owner` grant) |
| E12 | "Everyone except external users" granted Read on a fixture file | `siteUser` entry with login `c:0-.f|rolemanager|spo-grid-all-users/<tenant id>`, role `read`; `p-none` (a member) downloads the file. | ✅ (`tenant_members` row) |
| E13 | Disable `p-disabled` in Entra | Sign-in is refused at once (`AADSTS50057`); Graph still returned `accountEnabled: true` 5 s later (directory replication). Irrelevant for a 3 h snapshot, but a test must wait before checking. | ✅ |
| E10 | A site group set to "only members can view membership", granted Read on a fixture file next to the three site groups | `/permissions` lists it as an ordinary `siteGroup` entry; SharePoint REST answers `403` for its members; its member `p-none` opens the file. | ⚠ see below |

What this means:

- **The principal mapper must name every kind it sees.** If `application` and organization links were "unmapped →
  partial" (v5 §3.2), 288 of 467 roots (62 %) would be hidden. Both must be explicit "grants no person" kinds.
- **Without SharePoint-API consent, site groups cannot be read,** and 455 of 467 roots name a site group. The
  customer must consent to a second API (Office 365 SharePoint Online), which the design already lists (§6). It is
  not optional.
- **An entry Agnes cannot expand should grant nobody, not hide the whole file** (E10). Under v5's rule ("unmapped →
  ACL set `partial` → hidden"), one hidden-membership group on a file hides it also from the Owners, Members and
  Visitors listed next to it. SharePoint item permissions only grant (there is no deny entry; site-level
  restrictions are modelled separately, design §3.4), so ignoring an entry can only make access narrower. Proposed
  as N9.
- **The rate limit is per app and tenant, measured in resource units.** A full ACL refresh of 467 roots takes about
  2 minutes at the small-tenant limit. The production tenant's limit depends on its licence count and is not known.

### 2.4 Sharing links

| # | Experiment | Result | Status |
|---|---|---|---|
| G3 | `p-link` opens `B/linked.docx` through its organization link (`/shares/{link}/driveItem`) | Before: `403` by id. After: `200` by id, and `/permissions` lists `e2e p-link` under the organization link's `grantedToIdentitiesV2`. A redeemed organization link is a lasting grant in SharePoint. | ⚠ |
| E3 | Organization links that already list people | 32 of 301 on mirror-a | ⚠ |
| G2 t5 | SharePoint search for `linked.docx` as `p-link` and `p-full`, 2026-10-11 06:22 UTC, about 9.5 h after the redemption (`scripts/g2_recheck.py`) | `p-link`: no result, both path-scoped and plain. `p-full`: finds `linked.docx`. A redeemed organization link lets the redeemer open the file but not find it. | ✅ (N1) |

D11 ("links grant nobody") stays safe, because it is narrower than SharePoint. But the mapper must ignore
`grantedToIdentitiesV2` on organization and anyone links explicitly, and the product owner must know that people
who redeemed a link lose that access in Agnes (decision N1 in the design; decided 2026-10-11: no access in Agnes, a
count of such files and redeemers on the connection page, and one log line per entry).

### 2.4b The permission model against what SharePoint allows

A prototype of the design (P1): each fixture file's `/permissions` mapped with the table of design §3.2; each
persona's principals from Entra (`transitiveMemberOf`, `accountEnabled`) and from the site groups through SharePoint
REST (members by `AadObjectId`); a file is readable when its principals and the persona's intersect. Compared with
what each persona can actually open (delegated download, §2.7):

| Persona | Model = SharePoint? |
|---|---|
| `p-full`, `p-a-only`, `p-direct`, `p-none`, `p-admin`, `p-disabled` | yes, file for file |
| `p-link` | no: SharePoint opens `B/linked.docx` (a redeemed organization link), the model does not. Intended (D11, N1). |

No entry shape was unmapped. The model is therefore exact for direct user grants, an Entra security group, the site
Members group (users added directly) and a unique-permission file, and narrower by design for redeemed links.

### 2.5 The read predicate (benchmark)

Knowledge search candidate query, today's shape (`rank_cap` 20,000, `limit` 5,000), 2.92 M chunks, second run of each.
"member" reads 970,024 files (the site Members group); "narrow" reads 17,698 files (one user's direct grants).

| Query shape | member, common term (7.4 % of chunks) | member, two common words | narrow, common term | narrow, rare term |
|---|---|---|---|---|
| Today, no predicate | 1.29 s | 0.69 s | — | — |
| v5 §3.6 as written: `file_id IN (readable files)` | 6.46 s | 1.53 s | 1.16 s | 6 ms |
| **Readable ACL sets first, chunks joined through bindings** | **2.16 s** | **0.65 s** | **0.47 s** | **4 ms** |
| Denormalized `acl_set_id` on chunks | 1.31 s | 0.73 s | **11.7 s** | 3 ms |

**At production scale** (B3: 12,657,164 chunks, 13 chunks per file as on the production instance, 13 GB):

| Query shape | member, common term | member, rare term | member, two common words | narrow, common term | narrow, rare term | narrow, two common words |
|---|---|---|---|---|---|---|
| Today, no predicate | 1.39 s | 20 ms | 0.66 s | — | — | — |
| `file_id IN (readable files)` | 7.02 s | 251 ms | 1.60 s | 5.93 s | 109 ms | 1.36 s |
| Readable ACL sets first | 2.38 s | 132 ms | 0.69 s | 2.71 s | 103 ms | 0.76 s |
| Readable ACL sets first + index `sp_file_bindings (acl_set_id, corpus_file_id) WHERE binding_state = 'verified'` | **2.33 s** | 414 ms | **0.66 s** | **1.95 s** | **9 ms** | **0.68 s** |

Express the predicate as the caller's readable **ACL set ids** and join chunks through `sp_file_bindings`, with the
covering index above. For common terms that costs 1.4–1.7× today's query at production scale. Do not
build a list of readable file ids, and do not denormalize: the denormalized plan is as fast as today for broad readers
but takes 12–14 s for narrow ones, because the full-text matches are filtered only after the heap fetch. A plan test
with one broad and one narrow user must guard the query.

### 2.6 Today's code, on the local instance (Run A of the test plan)

Scopes in `manual` mode with grants made by hand, as the test plan's provisional run says.

| Persona | What they reach | Expected | Status |
|---|---|---|---|
| `p-none`, `p-link`, `p-nosso` | nothing on search, preview or graph; graph claims answer `404` like an unknown id | nothing | ✅ (O1(b) is today's behaviour) |
| `p-a-only` | `A/unique.xlsx` ("Salary review 2026 (confidential) … bonus pool 2.3 million") in search, preview and the Orvantis graph claims | not that file | ❌ high (S21) |
| `p-direct` | nothing | `A/unique.xlsx` | ❌ medium (S06) |
| `p-admin` (Agnes Admin, no SharePoint access) | everything | nothing | ❌ high (S08, D2) |

Other checks on today's code:

- **Mirrored mode empties a scope (#3633), now confirmed live.** Switching scope `A/` to `mirrored` and running the
  sweep: `ok=true`, `unknown_probes=4`, `excluded=4`, `removed_files=4`, audit `sharepoint_acl.content_purged`
  removed 4. Every file went, including the three that inherit.
- **Going back to `manual` does not bring the content back.** `excluded_subtrees` stay on the scope; the override is
  refused under the default `must_not` (`409 must_not_forbids_subtree_override`). After removing and re-adding the
  scope and a crawl with `resync`, only 1 of 4 files came back; the other 3 came back only after their content was
  re-uploaded. So a mistaken switch to `mirrored` on today's code loses content until the files change. Slice 0 of
  the plan refuses the switch.
- **Deleting the only source of an entity** (`B/only-kelvenna.docx`) removed the file, its claims, the entity, its
  alias and the alias source (S23 passes for the single-source case).
- **The Library typeahead** only knows fixed facet types (`client`, `industry`, `service_offering`, `doc_type`), so the
  test plan's fixture ontology must define one of them for S04.

### 2.7 Ground truth for personas

Delegated content download per persona and file matched the tenant's permissions exactly, including temporary grants
during the experiments. SharePoint search (Graph `/search/query`, delegated) needed more than an hour to index the
fixture; at about 22:00 UTC, 70 minutes after the upload, **its results equalled the open set for every persona**,
including the site-group members, with one exception: `p-link`, who had redeemed the organization link of
`B/linked.docx` about 30 minutes earlier, could open the file but search did not return it, and still did not 75
minutes after the redemption, nor about 9.5 hours after it (2026-10-11 06:22 UTC, G2 t5). That matches D11
("hidden, as in SharePoint search").

## 3. Changes to the design (v6)

| Change | Why (evidence) |
|---|---|
| O1 decided: (b), existence stays hidden (D8) | product owner, 2026-10-10 |
| Two delta cursors per drive: a plain **content cursor** and a **permission cursor** with the `Prefer` values; one lease, one generation counter | §2.2: site-group changes `410` every `Prefer` cursor; the plain cursor is unaffected |
| A 5-minute read of every permission cursor as a backstop to webhooks | §2.2: webhooks arrive in about 30 s, but PR #3319 saw one missed |
| `410` on the permission cursor: refresh every known ACL set and the site's group snapshots at once, then re-enumerate in the background; content stays visible until the staleness limit | §2.2, §2.1 (42 min per re-enumeration) |
| No dependence on `@microsoft.graph.sharedChanged`; every re-sent row is re-evaluated from `shared` | §2.2 |
| Principal mapper table with explicit kinds for `application`, organization and anyone links (including their `grantedToIdentitiesV2`), specific-people links, site collection admins | §2.3, §2.4 |
| SharePoint-API consent is required, not optional; directory reads need `GroupMember.Read.All` and `User.Read.All` as §6 says | §2.3 |
| Rate limiter in resource units, per app and tenant, with per-sub-request `Retry-After` in `$batch` | §2.3 |
| Predicate rewritten as readable ACL sets joined through bindings; plan test for a broad and a narrow reader | §2.5 |
| §1 updated for today's `main`: Folder Reindex merged, corporate memory rebuilt, unattended agent runs act as the owner, no drive id per file, mirrored mode confirmed destructive | code map and §2.6 |
| An entry Agnes cannot expand grants nobody instead of hiding the whole ACL set (proposed as N9) | §2.3, E10 |
| New open decisions N1–N9 | §2.4, E10 and the code map |
