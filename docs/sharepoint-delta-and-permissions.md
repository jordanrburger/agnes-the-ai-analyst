# SharePoint delta feed vs. every action that can change access (test tenant, 2026-10-01/02, 2026-10-12/13)

> **Status:** research reference, 2026-10-01/02 (round 2 on FullControl vs Read.All: §10; round 3 on the app-only change log: §11), round 4 on Sites.Selected 2026-10-12/13 (§12). Empirical: every claim is tagged with
> the experiment that showed it on a Microsoft 365 trial tenant (E-numbers, P-numbers).
> Scope: what SharePoint / Microsoft Graph *do*, independent of how Agnes calls them.
> It is the map for the future SharePoint change-detection and permission-mirroring
> design; it proposes no design. Tenant ids, site names and accounts are placeholders.
> The appendix lists which claims were independently re-checked against the raw logs.
> Related: [`unstructured-data-permissions.md`](unstructured-data-permissions.md),
> [`sharepoint-extraction.md`](sharepoint-extraction.md).

This is a reference for a reader who will ONLY call delta: drive (library), folder, list items, and sites. For every action it answers three questions: (1) is the action visible in delta, and how; (2) the one read that reconciles it; (3) if delta does not show it, the cheapest signal that does. It describes SharePoint and Graph only.

Raw evidence lives in the researcher's local, git-ignored `.scratch/sharepoint-delta-perms/` (not in the repo):
- `scripts/` holds one script per experiment (E01-E33).
- `logs/` holds every request and response with tokens removed: `perm-results.jsonl` (permission catalogue), `perm-summary.txt` (one line per action), `matrix.jsonl` and `poll.jsonl` (content matrix), `E*-results.jsonl`, `webhook.jsonl`.
- `TENANT_CHANGES.md` lists every tenant change and how to undo it.

**Re-running the experiments.** The reusable part of the research tooling lives in the private repository [`keboola/agnes-sharepoint-corpus`](https://github.com/keboola/agnes-sharepoint-corpus), package `deltalab/` (branch [`deltalab`](https://github.com/keboola/agnes-sharepoint-corpus/tree/deltalab/deltalab) until it is merged). Its [`deltalab/README.md`](https://github.com/keboola/agnes-sharepoint-corpus/blob/deltalab/deltalab/README.md) covers:
- the setup order against a test tenant and the tenant and site guards;
- the permission catalogue (P01–P58) and the probes;
- a table that maps the E and P ids used in this document to its commands. E05, E22b, E26 and E32–E34 were one-off re-checks and are not ported.
- the app-only SharePoint REST app (`sprest`, "Office 365 SharePoint Online" Sites.Read.All) that §10.3–§11 rely on.

The later rounds are ported too: E-A to E-G (§10–§11) as the probes `selected_fullcontrol`, `readall_escapes`, `changelog_apponly`, `prefer_matrix`, `sitegroups_apponly` and `changelog_primary`, plus an offline `deltalab changelog decode|start` helper that turns a delta token into a change-log start token.

## 0. What was tested

| Area | Status |
|---|---|
| Content actions on drive / folder / list / site delta (E03, E07-E13) | tested, root site, apps sp-crawler (Sites.Read.All) and sp-loader (Sites.ReadWrite.All) |
| Permission action catalogue, 58 actions P01-P58 (E20, E24, E27, E28, E31, E33) | tested on `/sites/research-delta-comm` (communication site) and `/sites/research-delta-m365` (M365-group site) |
| The same permission actions done through Graph only (links, invite) on the root site (E06) | tested |
| Library-level settings and permissions (E23, E24) | tested |
| Sites.Selected app and permission gaps (E21 S1-S4, E22b) | tested with app `research-delta-lab-sel` |
| Webhooks, plain vs `Prefer: includesecuritywebhooks` (E30) | tested, 5 subscriptions, 14 actions |
| /groups/delta, /users/delta | tested inside every permission action |
| SharePoint change log `site/getchanges` (all change types) | tested inside every permission action |
| GetUserEffectivePermissions vs. Entra membership changes (E25, E26, E32) | tested; the result needs a human sign-in to explain (see Open questions) |
| Guest users | tested on 2026-10-02 (E35, §2.8); the earlier day-1 status was: NOT tested: the tenant refuses B2B invitations ("Guest invitations not allowed for your company"). I have no guest mailbox to use, so this is on the "needs a human" list |
| Restricted Access Control, sensitivity labels, information barriers, conditional access | NOT tested: no SharePoint Advanced Management licence (`EnableRestrictedAccessControl` False, `RestrictedSharePointLicense` False); no Purview labels (`EnableMipSiteLabel` False). Documented only |

Apps used:
- `sp-crawler`: Sites.Read.All.
- `sp-loader`: Sites.ReadWrite.All.
- `research-delta-lab`: Sites.FullControl.All, Group.Read.All, GroupMember.Read.All, User.Read.All, User.Invite.All.
- `research-delta-lab-sel`: Sites.Selected, later also Lists/ListItems/Files.SelectedOperations.Selected.

All are app-only, with certificates. The writes came from the delegated m365 CLI (Global Admin = site owner) through SharePoint REST, and from Graph.

Tenant findings:
- Device-code sign-in is blocked by security defaults (AADSTS530035); only browser sign-in works.
- B2B invitations were refused on day 1 (2026-10-01) and accepted on day 2 with no setting changed (§2.8, E35).
- The communication site was created with external sharing Disabled (SharingCapability 0), so anyone links there needed a site setting change.

Evidence tags:
- `[OBSERVED Exx/Pnn]`: seen on the tenant.
- `[DOCUMENTED url]`: from the docs only, with the reason it was not tested.
- `[CONTRADICTS DOCS]`: observed behaviour differs from the docs.
- `[UNKNOWN]`: could not be established.

Delta variants used in the tables:

| Short name | Request |
|---|---|
| DRIVE | `GET /drives/{d}/root/delta` with no Prefer |
| DRIVE+P | same, plus `Prefer: deltashowremovedasdeleted, deltatraversepermissiongaps, deltashowsharingchanges, hierarchicalsharing` |
| DRIVE+P-H | the Prefer set without `hierarchicalsharing` |
| FOLDER / FOLDER+P | `GET /drives/{d}/items/{folder}/delta` without / with the Prefer set |
| LIST | `GET /sites/{s}/lists/{l}/items/delta` |
| SITES | `GET /sites/delta` |

App suffix: (R) = Sites.Read.All, (RW) = Sites.ReadWrite.All, (FC) = Sites.FullControl.All.

"SC" means the item came back with `@microsoft.graph.sharedChanged: "True"`. "anc" means the item's ancestors (drive root, parent folders) came back too. The drive root row is included in every DRIVE response.

Lag: for every action that showed up in delta, it showed up on the first read. E04 measured the true lag at 1-second polling: median 0.3 s on root delta, 0.6 s on folder delta, 0.9 s on list delta. Delta is effectively synchronous with the write. A "+10s" in the tables is just my first poll. The cursors also survived 10 hours idle overnight with no 410 (drained 2026-10-02 06:10), so every 410 in this report comes from the action, not from token age.

## 1. Summary of surprises

### 1.1 Invisible in delta, or only a 410
1. **Plain delta shows no permission change at all.** DRIVE (no Prefer) and LIST never reported a grant, revoke, role change, break or reset of inheritance, link, group or site change. This held for 45 of 45 permission-only actions, for every app. `[OBSERVED P01-P58]`
2. **Permission changes above the drive give a 410, not an item.** These actions answer every Prefer cursor (drive and folder, every app, FC included) with 410 `resyncRequired`, and plain delta shows nothing:
   - a grant or revoke at web (site) level `[OBSERVED P25]`
   - a grant, revoke or reset at library level `[OBSERVED E24 c-e]`
   - a membership change of an SP group that holds a web-level role, e.g. the site Members group `[OBSERVED P23, P24]`
   - site lock ReadOnly / Unlock `[OBSERVED P44, P45]`
   - a change to site external sharing `[OBSERVED P50, P53]`
   - visibility Public→Private on a group site `[OBSERVED E21 G6]`
3. **The re-enumeration after such a 410 contains no "what changed" marker.** No sharedChanged and no deleted rows. The reader must re-read permissions of everything. `[OBSERVED E24]`
4. **Entra group changes never reach delta.** Adding or removing members of a security, nested, dynamic or M365 group is invisible in every delta variant, in the SharePoint change log, and in webhooks. Only `/groups/delta` shows it, about 10-60 s later. `[OBSERVED P12, P13, P15, P17, P19, E30 F/N]`
5. **Site collection admin add/remove is invisible in delta**, even though Graph `/permissions` then lists the admin as `owner` on every item. Only `site/getchanges` shows a `User` Update. `[OBSERVED P26, P27]`
6. **Lifecycle events are invisible in delta and do not touch the ACL.** Disable or delete a user, rename a UPN, remove a licence, delete a group. The deleted user and the deleted group stay in the ACL. The SP user row keeps the OLD login name after a UPN rename. `[OBSERVED P32-P35, P54-P58]`
7. **Folder-level ACL changes do not mark the descendants.** A grant on a folder marks only the folder with SC. Its inheriting descendants, whose effective ACL changed, are not re-sent. `[OBSERVED P08, P09, P10]`
8. **`clearSubscopes=true` erases child scopes silently.** Breaking inheritance on a library with `clearSubscopes=true` wipes a child item's unique permissions. Delta returns only the root row, with no SC on the child. `[OBSERVED E24 i]`
9. **Moves can change the ACL without SC.** Moving an inheriting file into a folder with unique permissions changes its ACL, but delta reports a plain move. Moving a folder never re-sends its children. `[OBSERVED P49, E03 C09]`
10. **NoAccess lock does not give a 410.** Every delta call answers 423 `resourceLocked` while the site is NoAccess. After unlock the old deltaLinks keep working with no 410. `[OBSERVED P46, P47]` (`m365 spo site set --lockState Unlock` cannot undo NoAccess, because the CLI first reads the locked site and gets 403. The tenant-admin CSOM `SPOSiteProperties.LockState` works, `scripts/unlock_site.py`.)

### 1.2 Depends on the app permission
11. **Sites.Read.All and Sites.ReadWrite.All get a 410 for folder ACL changes.** With the sharing Prefer headers, any role-assignment change or reset ON A FOLDER returns 410. Sites.FullControl.All gets the folder with SC for the same change. This was reproduced with fresh cursors, so token age is not the cause. File-level changes and folder break-inheritance give SC for all three apps. `[OBSERVED E31 steps 2, 4, 6, 7; P08-P10]` This is the concrete form of the documented "you need Sites.FullControl.All to process permissions correctly". `[DOCUMENTED https://learn.microsoft.com/en-us/graph/api/driveitem-delta]`
12. **Sites.Read.All is enough for SC on file-level changes and to READ every item's full `/permissions`.** The docs and many clients assume FullControl is needed for both. `[OBSERVED E05, P01-P58]`
13. **A Sites.Selected app at read level gets a 410 for a file-level break-no-copy**, but it can still read and download that item: app access ignores item ACLs. Revoking the site grant turns even the old deltaLink into 403. `[OBSERVED E21 S2-S4]`

### 1.3 Contradicts the docs
14. A 410 `Location` header repeats the failing URL (the same dead token), so following it loops forever. `[CONTRADICTS DOCS][OBSERVED E03, E07, E13, E24]`
15. The 410 error code is always `resyncRequired`. `resyncChangesApplyDifferences` / `resyncChangesUploadDifferences` only appear as two message texts. `[CONTRADICTS DOCS][OBSERVED E13]`
16. `inheritedFrom` on SharePoint:
    - The permission resource says it is not returned. The list-permissions page says it points to the ancestor.
    - Reality: inherited entries have `"inheritedFrom": {}` (an empty object, no id, no path); direct entries have no `inheritedFrom` key at all. Key presence, not truthiness, tells inherited from direct.
    - `[CONTRADICTS DOCS][OBSERVED E05, P01-P58]`
17. `permissions` "cannot be expanded" on driveItem: `GET /items/{id}?$expand=permissions` works. On delta it returns 501. `[CONTRADICTS DOCS][OBSERVED E05, E08]`
18. "Non-owner callers only see their own permissions": every app-only caller (R, RW, FC) saw the full list. `[CONTRADICTS DOCS][OBSERVED E05]`
19. `parentReference.path` IS returned in drive and folder delta. It is missing only on deleted rows, and it goes stale for the descendants of a renamed or moved folder. `[CONTRADICTS DOCS][OBSERVED E03]`
20. `deltaExcludeParent` works only as a `Prefer:` value (it drops the intermediate ancestors and keeps the root row). As the documented request header it does nothing. `[CONTRADICTS DOCS][OBSERVED E12]`
21. `token=<timestamp>`:
    - works on root delta;
    - returns 410 on folder delta;
    - returns 400 "Object must implement IConvertible" on list delta.

    `[CONTRADICTS DOCS][OBSERVED E08]`
22. With `Prefer: includesecuritywebhooks`, `Preference-Applied` is never returned and `notificationQueryOptions` is null, yet permission notifications DO arrive (§5.1). `[OBSERVED E30]`
23. The admin docs disagree about whether Global/SharePoint admins have automatic access. In Graph `/permissions`, the site collection admin appears as `owner` on every item, including items whose broken ACL excludes them. `[OBSERVED P06, P26]`

### 1.4 What a naive delta consumer gets wrong
24. **Graph listItem has no `hasUniqueRoleAssignments`.** The property does not exist in v1.0 or beta: `$expand=listItem($select=hasUniqueRoleAssignments)` returns 400 for every item, also inside `$batch`. The only Graph-side signals of a unique scope are:
    - with `Prefer: hierarchicalsharing`, a full enumeration puts a `shared` facet only on the roots of permission hierarchies (the drive root has `shared:{}`, a unique item has `shared:{scope:users}`, an inheriting item has no facet);
    - `/permissions` entries without an `inheritedFrom` key.

    `[OBSERVED E05, E24, P48/P49]`
25. **Folder-scoped delta 410s when content moves.** It gives 410 when any FOLDER leaves the scope (even an empty one) and when the scope folder itself is renamed or moved. The re-enumeration has no deleted rows for what left. Deleting the scope folder gives 404. `[OBSERVED E07]`
26. **A folder rename or move re-sends only the folder.** Every descendant's path is stale. Folder delta re-sends the children only when the folder moves INTO the scope. `[OBSERVED E03 C06, C09; E07 f]`
27. **A folder delete sends one deleted row per descendant.** List delta sends those children as `"id": "-1"`, so you cannot tell which ones. `[OBSERVED E03 C14, E12 b]`
28. **Pages repeat ancestors.** `$top=2` gave 44 rows for 20 items; the default page (~200) produced 27 duplicates over 623 items; `$top=999` gave one page with no duplicates. Parents always came before children. `[OBSERVED E08, E11]`
29. **`cTag` is not a content hash.** Re-uploading identical bytes bumps it. A version restore set it to `,0` (it went down). Metadata edits, renames and moves leave it unchanged while `eTag` changes. `[OBSERVED E03]`
30. **A cross-site move changes every id.** driveItem id, listItemUniqueId, listItemId and eTag GUID are all new, and the old ids return 404. It looks exactly like delete + create. A same-drive move or rename keeps the ids. A recycle-bin restore keeps the ids. `[OBSERVED E09, E03 C15]`
31. **List and web GUIDs repeat across site collections.** Sites created from the same template share the same Documents list GUID (`<guid>` on both the root site and research-delta-comm) and the same webId (`<guid>`). Only `siteId+webId+listId`, or the driveId, is unique. `[OBSERVED E16, E20 setup]`
32. **Graph role names flatten SharePoint levels.**
    - Owners = `owner`, Members (Edit) = `write`, Visitors = `read`, Contribute = `write`.
    - A custom permission level shows as `read`.
    - Limited Access is HIDDEN in Graph but present in SP REST (it piles up on parents and the web as "Limited Access").

    `[OBSERVED P05, P28, P10]`
33. Editing a permission level's definition re-sends, with SC, every scope root where that level is directly assigned. This was tested on two files and one folder; the folder's inheriting child was not re-sent. A Sites.Read.All cursor gets 410 instead when one of those roots is a folder. `[OBSERVED P29, E34]`
34. **An SP group membership change re-sends, with SC, the items where that group is assigned directly** (custom group on a file). When the group holds a web-level role, it gives a 410 instead (§1.1, item 2). `[OBSERVED P21, P22 vs P23]`
35. **ensureuser of the M365 owners claim depends on the site.** On a site NOT connected to the group, `ensureuser("c:0o.c|federateddirectoryclaimprovider|<gid>_o")` returns the MEMBERS principal, so a grant meant for owners goes to members. On the group's own site it resolves to a separate "Owners" principal. `[OBSERVED P36 attempt, E33]`
36. **SharePoint's own effective-permission answer did not follow Entra security-group membership changes.**
    - Never-signed-in test users only.
    - `GetUserEffectivePermissions` kept answering 0 for users added to an Entra security group or matched by a dynamic group after the grant: 84 min, 14 h, and also when the user was a member from the moment the group was created.
    - Memberships that existed before the users were first seen by the site were honoured. M365 group membership was honoured within 20-60 s (E21, E33).
    - `ensureuser` again did not refresh it.
    - `[OBSERVED E25, E26, E32]` Cause `[UNKNOWN]`; needs a sign-in test (see Open questions).
37. **Sharing links are visible but never redeemed here.**
    - Org, anyone and specific-people links show up with SC like any grant, so they cannot be filtered out from delta alone. You must read `/permissions` and drop entries that have a `link` facet.
    - In SP REST a link is an SP group `SharingLinks.<guid>.<Kind>.<id>`. An anyone link also adds a claim `c:0u.c|tenant|a.<id>` with "System.LimitedView", and "Limited Access System Group For List <guid>" entries.
    - `[OBSERVED P39, P41, P51]`
38. **Graph `invite` breaks inheritance as a side effect** (copying the parent's grants) and appears exactly like an SP REST grant. `[OBSERVED P38]`
39. **`/sites/delta` is not a content feed.** It reports a site after site-level changes (sharing capability, unlock, break on a folder, sometimes nothing). It lists OneDrive sites. There is no `deleted` property on site. `[OBSERVED E08, P07, P53, P46]`
40. **Library rename, add column, versioning, content approval: DRIVE returns only the root row; LIST returns nothing.** `[OBSERVED E23]` Deleting the library makes every cursor 404. `[OBSERVED E23 L13]`
41. **Permission gaps (app sees only part of a library):**
    - Without Prefer, root delta silently returns only `root`.
    - `deltatraversepermissiongaps` alone is rejected (400 "Must also prefer deltashowremovedasdeleted").
    - With the full set, root delta returns the granted subtrees.
    - Folder delta on an inaccessible folder returns 404.
    - LIST returns the granted items without any Prefer.
    - Ungranted items return 404, not 403.

    `[OBSERVED E22b]`
42. **Plain FOLDER delta (no Prefer) re-sends only the scope folder row, with no SC, after a permission change inside it.** It is a weak "something changed" signal. `[OBSERVED E06 P02, P08]`

## 2. Action catalogue

Every delta row below appeared on the first read (< 1 s after the write) unless it says 410/403/423.

**The reconcile read (R1)** is the same for every row: `GET /drives/{d}/items/{id}/permissions` (Graph, any app).
- It returns the full ACL of the item.
- Direct entries have no `inheritedFrom` key; inherited entries have `"inheritedFrom": {}`.
- It hides Limited Access and maps custom levels to `read`.

**The faithful alternative (R2)** is SP REST `.../items(n)/roleassignments?$expand=Member,RoleDefinitionBindings` plus `?$select=HasUniqueRoleAssignments`.
- It shows real level names, Limited Access and SharingLinks groups.
- It needs a delegated or SharePoint-resource token; Graph app tokens do not work for it.

**The change-log signal (CL)** is `POST /_api/site/getchanges` with all ChangeQuery flags true. It needs SP REST access (in this tenant: delegated). It is not security-trimmed.

### 2.1 Item and folder permissions (actor: site owner, or anyone with Manage Permissions; P38/P39/P41 also an end user sharing)

| # | Action | DRIVE / LIST | DRIVE+P, FOLDER+P (R, RW) | DRIVE+P, FOLDER+P (FC) | CL (site/getchanges) | After reconcile R1 you see |
|---|---|---|---|---|---|---|
| P01 | break inheritance on a file, copy | nothing | file +SC, anc (root, parent) | same | ScopeAdd + AssignmentAdd (ItemId) | entries lose `inheritedFrom` (become direct); same principals |
| P06 | break inheritance, no copy | nothing | file +SC | same | ScopeAdd, AssignmentAdd | only the actor (FullControl) + site admin(s) |
| P02 | grant user on unique file | nothing | file +SC | same | AssignmentAdd (ItemId) | new `user`+`siteUser` entry, `read` |
| P03 | change role Read→Edit (add+remove) | nothing | file +SC | same | AssignmentAdd + AssignmentDelete | role `write` |
| P04 | revoke grant | nothing | file +SC | same | AssignmentDelete | entry gone. R2 shows "Limited Access" left on the parents/web for that user |
| P05 | reset inheritance on file | nothing | file +SC | same | AssignmentDelete + ScopeDelete | `inheritedFrom:{}` on all entries |
| P07 | break inheritance on a folder (with child) | nothing | folder +SC; child NOT re-sent | same | ScopeAdd (ItemId) | folder direct; child still inherits (unchanged set) |
| P08, E31-4 | grant on a broken folder | nothing | **410** | folder +SC; descendants NOT re-sent | AssignmentAdd (folder) | descendants now include the new grantee as inherited; you must re-read the whole subtree |
| P09, E31-7 | break+grant on a folder with 3 levels | nothing | **410** | folder +SC only | ScopeAdd, AssignmentAdd | same as P08 for every descendant |
| P10, E31-6 | reset inheritance on a folder | nothing | **410** | folder +SC only | AssignmentDelete, ScopeDelete | descendants inherit from the new parent; re-read the subtree |
| E31-1 | break inheritance on an empty folder | nothing | folder +SC | same | ScopeAdd | |
| E31-2 | grant on an empty unique folder | nothing | **410** | folder +SC | AssignmentAdd | |
| E31-5 | break+grant on a file inside a folder | nothing | file +SC, folder | same | ScopeAdd, AssignmentAdd | |
| P38 | Graph `invite` on an inheriting file (end user / app) | nothing | file +SC | same | ScopeAdd + AssignmentAdd | inheritance broken with copy; new `user` entry |
| P43 | Graph PATCH a permission's roles | nothing | file +SC | same | AssignmentDelete + AssignmentAdd | |
| P28 | create custom permission level + assign | nothing | file +SC | same | RoleAdd, RoleUpdate, ScopeAdd, AssignmentAdd | R1 says `read` (WRONG for custom); R2 shows the level name |
| P29, E34 | edit a custom level's definition | nothing | **410** when the level is assigned on a folder (R, RW); otherwise every scope root with that level +SC | every scope root where the level is DIRECTLY assigned gets +SC (n=3: two files and a folder); items that inherit it through a folder are NOT re-sent | RoleUpdate | R1 unchanged (still `read`); R2 or GetUserEffectivePermissions shows the new bits; walk the descendants of the SC folders |
| P30 | grant "Everyone except external users" | nothing | file +SC | same | AssignmentAdd | entry with ONLY `siteUser` "Everyone except external users" (no user/group key); claim `c:0-.f|rolemanager|spo-grid-all-users/<tenantId>` |
| P48 | move a unique file into another unique folder | normal move rows (file, both folders, root) | same, no SC | same | Rename (ItemId) | file keeps its own ACL |
| P49 | move an inheriting file into a unique folder | normal move rows, no SC | same | same | Rename | ACL is now the new folder's ACL; re-read on every move |
| E24 i | break library inheritance with `clearSubscopes=true` | nothing | root row only | same | Scope events on the list | child items silently lost their unique ACL; a full re-read is needed |

**Webhook (`Prefer: includesecuritywebhooks`):** a notification about 33 s after break, grant, revoke, reset, link and folder grant. One revoke (D) of four produced none (§5.1).

**If the reader only has DRIVE / LIST (no Prefer):** every row is invisible. The cheapest signal is to add the Prefer set to the same delta call. The next cheapest is CL or a security webhook.

**Where a 410 appears:** only for folder-level role changes, and only for R and RW apps. The reconcile is a full re-enumeration plus `/permissions` on everything. With FC the same change costs one SC item plus a subtree walk.

### 2.2 Group membership (who: SP group owner / site owner; Entra admin or group owner; HR/dynamic rule)

| # | Action | Any drive / folder / list delta (any app, any Prefer) | /groups/delta (Group.Read.All) | CL | GetUserEffectivePermissions |
|---|---|---|---|---|---|
| P20 | create a custom SP group + grant it on a file | file +SC (with Prefer) | — | Add(Group), AssignmentAdd | |
| P21/P22 | add/remove a user in an SP group that holds an ITEM grant | that item +SC (with Prefer) | — | MemberAdd / MemberDelete (GroupId) | follows at once |
| P23/P24 | add a user / an Entra group to the site Members group (web-level role) | **410** on every Prefer cursor; nothing in plain/LIST | — | MemberAdd (GroupId) | follows at once |
| P12/P13 | add/remove a member of an Entra security group that holds a grant | **nothing** | `members@delta` on that group, 10-45 s | nothing | **did not change** (§1.4, item 36) |
| P15 | add a user to the INNER group of a nested pair (the outer group holds the grant) | nothing | change only on the INNER group; the outer group is NOT reported | nothing | nested expansion is real: members of the inner group via the outer got Read (P14) |
| P17, E21 G1/G4 | add/remove an M365 group member | nothing | `members@delta`, 10-60 s | nothing (on the group site: MemberAdd/Update noise) | group site: granted within 60 s; removal took effect after 3-9 min |
| E21 G2/G3, E33 | add/remove an M365 group OWNER | nothing | `owners@delta`, ~20 s | nothing | owner = site admin within 20 s (full control) |
| P19 | change a user attribute that makes a dynamic group add them | nothing | `/users/delta` at 10 s, `members@delta` on the dynamic group at 60 s | nothing | **did not change** after 14 h |
| E21 G5/G6 | M365 group visibility Private↔Public | Private→Public: nothing; Public→Private: **410** on drive+P (EEEU added to/removed from Members about 5 min later) | visibility change | MemberAdd/MemberDelete | |

Reconcile:
- For an SP group: `GET /_api/web/sitegroups(id)/users` (SP REST), then R1 of the SC items. App-only (SharePoint-API Sites.Read.All) this works only for groups whose membership everyone may view: a group with `OnlyAllowMembersViewMembership = true` answers **403** app-only and needs delegated access (§10.6).
- For an Entra/M365 group: `GET /groups/{id}/transitiveMembers` after `/groups/delta`. `/groups/delta` reports only DIRECT member changes per group; you must expand nesting yourself.
- Graph `/permissions` shows the group as `grantedToV2.group` (`@odata.type: sharePointIdentity`, `id` = Entra object id) plus `siteUser` (loginName = claim). An M365 group grant appears as group "<name> Members" (claim `c:0o.c|…|<gid>`) or "<name> Owners" (`…_o`).

### 2.3 Web / site / tenant level (who: site owner, site admin, SharePoint admin)

| # | Action | DRIVE / LIST | Any +P cursor (R, RW, FC) | SITES | CL | Reconcile |
|---|---|---|---|---|---|---|
| P25 | grant/revoke a user directly at the web (site) level | nothing | **410** | — | AssignmentAdd (web) | full re-enumeration + R1 on everything; or R2 on the web: `/_api/web/roleassignments` |
| E24 b | break inheritance on a library | nothing | root row (`shared:{}`) only | — | ScopeAdd (list) | R2 on the list `/_api/web/lists(guid)/roleassignments` |
| E24 c-e | grant / revoke / reset at the library level | nothing | **410** | — | AssignmentAdd/Delete, ScopeDelete (list) | same as above |
| P26/P27 | add/remove a site collection admin | **nothing** | **nothing** | — | delegated: Update (User) only; app-only: an anonymous SystemUpdate on the User Information List (§11.1) | **delegated only:** `/_api/web/siteusers?$filter=IsSiteAdmin eq true` (SP REST) or `m365 spo site admin list --asAdmin`. R1 lists admins as `owner` on every item (app-only SharePoint-API Sites.Read.All returns an EMPTY list and `IsSiteAdmin: false` for the real admin, §10.6; the app-only signal is the synthetic `owner` entry in Graph R1, which must be polled on a schedule because nothing triggers it) |
| P44/P45 | site lock ReadOnly / Unlock | nothing | **410** | — | Update (web) | while ReadOnly, R1 returns only the site admin entry (the group entries vanish); effective rights drop to read |
| P46/P47 | site lock NoAccess / Unlock | **423** resourceLocked on every delta call | 423 | site row after unlock | — | admin API `GetSitePropertiesByUrl` → LockState. After unlock the old deltaLinks still work |
| P50/P53 | site external sharing capability change | nothing | **410** | site row | Update (web) | `m365 spo site list` → SharingCapability |
| — | Restricted Access Control, sensitivity labels, information barriers, conditional access, block download | not tested (licence) | — | — | — | admin `Get-SPOSite` properties (RestrictedAccessControl, Groups, SensitivityLabel, InformationBarriersMode); never visible in Graph `/permissions` `[DOCUMENTED https://learn.microsoft.com/en-us/sharepoint/restricted-access-control]` |
| E21 S2/S4 | grant / revoke a Sites.Selected app on a site | not a user ACL; the app's own delta becomes 200 / 403 | — | — | — | `GET /sites/{id}/permissions` (FC only; R/RW → 403) |

### 2.4 Principal lifecycle (who: Entra admin, licence admin)

| # | Action | Any delta | /users/delta | /groups/delta | ACL afterwards (R1 and R2) |
|---|---|---|---|---|---|
| P32/P33 | disable / enable a user | nothing | the user, 10 s | — | unchanged; a disabled user stays in the ACL |
| P34/P35 | delete / restore a user | nothing | `@removed` at 60 s / back at 60 s | — | unchanged; the deleted user stays (orphan) and R1 still shows it |
| P54/P55 | rename a UPN | nothing | new UPN, 10 s | — | SP user row keeps the OLD loginName; R1 shows `user.id` (stable). Map by Entra object id, never by UPN or claim |
| P56/P57 | remove / add a licence | nothing | nothing | — | unchanged; effective permissions unchanged |
| P58 | delete a security group that holds a grant | nothing | — | `@removed` at 10 s | the group stays in the ACL as an orphan (`c:0t.c|tenant|<deleted id>`), R1 still lists it by name |
| — | guest invite / expiry / removal | not tested (tenant refuses B2B) | — | — | `[DOCUMENTED]` the guest UPN is `…#EXT#@tenant`; tenant ExternalUserExpireInDays = 60, expiry not required here |

### 2.5 Sharing links (out of scope for mirroring; listed here so the reader can recognise them)

| # | Action | DRIVE / LIST | DRIVE+P / FOLDER+P (all apps) | R1 shows | R2 shows |
|---|---|---|---|---|---|
| P39 | organization view link | nothing | file +SC (inheritance broken with copy) | entry with a `link` facet {scope: organization, type: view}, no grantee | group `SharingLinks.<guid>.OrganizationView.<permId>`=Read |
| P41 | specific-people edit link (u3) | nothing | file +SC | `link` {scope: users, type: edit} + `grantedToIdentitiesV2` [{user, siteUser}] | `SharingLinks.<guid>.Flexible.<id>`=Contribute + "Limited Access System Group For List <guid>" |
| P51 | anyone view link (site sharing had to be enabled first, P50) | nothing | file +SC | `link` {scope: anonymous} | `SharingLinks.…AnonymousView…`=Read + claim `c:0u.c|tenant|a.<id>`=System.LimitedView |
| P40 | anyone link while site sharing is Disabled | — | — | 403 `sharingDisabled` | |
| P42/P52 | delete links | nothing | file +SC | link entry gone; inheritance stays broken | SharingLinks group deleted (CL DeleteObject Group) |

Recognising links: any R1 entry with a `link` facet, and any R2 member whose LoginName starts with `SharingLinks.` or is `c:0u.c|tenant|a.`. Delta alone cannot tell a link change from a grant. Note that an org link gives no access until someone redeems it. `[DOCUMENTED https://learn.microsoft.com/en-us/graph/api/driveitem-createlink]`

### 2.6 Content actions (who: member / editor; root site, E03 and E07-E13)

| # | Action | DRIVE | DRIVE+P | FOLDER | LIST | Fields that change | Reconcile |
|---|---|---|---|---|---|---|---|
| C01/C02 | create file / folder | item + anc | same (`shared` facet only on root) | item + scope folder | item + parent | new id | GET item |
| C03 | new version (new bytes) | item + anc | same | same | same | cTag, eTag, quickXorHash, size | download |
| C03b | re-upload identical bytes | item | same | same | same | cTag and eTag bump, hash the same | compare quickXorHash |
| C04 | metadata column only | item | same | same | same (`fields`) | eTag only | LIST gives the fields |
| C05 | rename file | item | same | same | same | name, eTag; cTag the same | — |
| C06 | rename folder | **folder only** | same | same | same | children's paths stale | walk the folder's children |
| C07 | move file out of a folder scope | item (new parent) | same | **`deleted` row** | item, new path | | — |
| C09 | move folder into the scope | folder only | same | folder + children | folder only | | walk |
| C10, E07 | move folder out of the scope | folder only | same | **410** | folder only | | full re-enumeration, diff by id |
| E09 | cross-site move (needs `Prefer: respond-async`) | source: `deleted` rows for item + each descendant; target: new ids | same | `deleted` rows (no 410) | `deleted` (real ids) | all ids new | treat as delete + create |
| C11 | copy | new item, new id | same | same | same | | — |
| C13/C16 | delete / permanentDelete | `deleted` row | same | same | `deleted` | no name, no path, cTag `,-1` | — |
| C14 | delete a folder tree | `deleted` row per descendant | same | same | children `id:"-1"` | | — |
| C15, E12 | recycle-bin restore (beta `sites/{id}/recycleBin/items/restore`; v1 `driveItem/restore` is notSupported) | item (+ each child), same ids | same | same | same ids | | — |
| E12 c3 | purge from the recycle bin | nothing | nothing | — | nothing | | — |
| C17/C18 | check-out / check-in | item + anc; no checkout field | same | same | same | eTag only on check-in | GET `?$select=publication` or LIST fields `CheckoutUser` |
| C19 | restore an older version | item | same | same | same | cTag can DROP (`,0`) | |
| E23 L4-L9 | minor version, publish, unpublish, approval pending / approve | item each time | same | — | item | | draft/pending visibility is NOT in the ACL `[DOCUMENTED]` (DraftVersionVisibility); only approvers/authors see drafts |

### 2.7 Library-level settings (who: site owner; E23)

| Action | DRIVE / DRIVE+P | LIST | SITES | CL | Reconcile |
|---|---|---|---|---|---|
| rename library, add column, versioning settings, enable content approval | root row only | nothing | nothing | Update (list) | `GET /drives/{d}` (name) or `/sites/{s}/lists/{l}` |
| create library | nothing on other drives | — | nothing | Add (list) | `GET /sites/{s}/drives` |
| delete (recycle) library | every cursor **404** itemNotFound | 404 | nothing | DeleteObject (list) | drop the drive |
| library permission break / grant | see §2.3: root row / **410** | nothing | — | Scope/Assignment (list) | R2 on the list |

Needed rights: these settings need Sites.Manage.All / FullControl (Sites.ReadWrite.All gets 403). `[OBSERVED E12 d]`

### 2.8 Guest (B2B) actions (addendum, E35, 2026-10-02 07:36-07:48 UTC)

Who: Entra admin or user inviting; site owner granting; the guest redeeming.

Setup:
- One invitation went to guest@example.org. The guest UPN became `guest_example.org#EXT#@<tenant>.onmicrosoft.com` (userType Guest, creationType Invitation).
- The site needed SharingCapability ≥ ExistingExternalUserSharingOnly; it was 0 (Disabled), changed for the test and restored to 0.
- Tenant B2B settings were already open; no tenant setting was changed.

| Action | DRIVE / LIST | DRIVE+P, FOLDER+P (R and FC) | CL (site/getchanges) | /users/delta | After reconcile R1 / R2 you see |
|---|---|---|---|---|---|
| Invite (Entra) | nothing | nothing | nothing | `[UNKNOWN]` (cursor started after the invite) | Entra: externalUserState PendingAcceptance |
| ensureuser + grant the guest Read on a file, BEFORE redemption | nothing | file +SC | Add(User), ScopeAdd, AssignmentAdd | nothing | R1: guest ONLY as `siteUser` {loginName `i:0#.f|membership|<mail with _ for @>#ext#@<tenant>`, email}; **no `user` key, no Entra id**. R2: same claim, PrincipalType 1; SP row IsShareByEmailGuestUser true. Effective: Read (138612833), even though the invite is still pending |
| Guest redeems (user clicked through `inviteRedeemUrl`) | nothing | nothing | Update of SP user row 30 + many Add/Update without ItemId (the guest's first visit / profile) | the guest, externalUserState Accepted (~1 min) | R1 now has `user` {id = Entra object id, email} + `siteUser`. SP row unchanged (same Id 30, same login name, no duplicate SP user). Entra identities gained {signInType federated, issuer "mail"} (email one-time passcode) |
| Revoke the guest's grant | nothing | file +SC | AssignmentDelete | nothing | entry gone from R1 and R2; effective 0 |
| Delete the guest in Entra | nothing | nothing | nothing | `@removed {reason: "changed"}` (soft delete, restorable 30 days) | the SP site-user row stays in the site's user list (not in any ACL here, because the revoke came first). For a deleted principal still in an ACL, see P34/P58: it stays as an orphan |

Findings:
1. **Invitation refused on day 1, accepted on day 2.** On 2026-10-01 16:07 the tenant refused a guest invitation to research-delta-guest@example.com ("Guest invitations not allowed for your company"). On 2026-10-02 07:36 it accepted one to a Gmail address, with no tenant setting changed in between. `[OBSERVED E10, E35]` The cause is `[UNKNOWN]`: a new-trial restriction that lifted after about a day, or a block on the example.com domain.
2. **The invitation email did not arrive** (spam or delay). The user redeemed through the `inviteRedeemUrl` returned by the invitation API. `[OBSERVED E35]`
3. **A not-yet-redeemed guest is an ACL entry with no Entra id in Graph.** Its only Graph identity in `grantedToV2` is `siteUser.loginName`/`email`. **Trap:** the legacy `grantedTo.user.id` for the same entry is `"30"`, the SharePoint site-user id, not an Entra object id; after redemption it becomes the Entra object id. A mirror that resolves principals by `user.id` would miss the pending guest or mis-key it. The claim encodes the UPN: decode `<local>_<domain>#ext#@<tenant>` → UPN `…#EXT#@…` → look it up in Entra. `[OBSERVED E35 pre]`
4. **A guest has access before accepting.** SharePoint already answers Read for a pending guest; redemption only makes sign-in possible. `[OBSERVED E35 pre]`
5. **Redemption is invisible in every delta variant.** It shows only in /users/delta (externalUserState) and as noise in the change log. After redemption, R1 gains the `user` key without any delta signal, so a mirror that cached the pre-redemption shape must re-resolve principals on its own schedule. `[OBSERVED E35 post]`
6. **Guest grants and revokes behave like member grants** in delta (+SC with the Prefer set, nothing without). Deleting the guest is invisible in delta. `[OBSERVED E35]`

Not tested: guest expiry (the tenant has ExternalUserExpirationRequired = False, 60 days), "specific people" links to a guest, organization links (documented: they do not work for guests), and a guest in an Entra group.

## 3. Delta feed reference (only what a consumer needs)

### 3.1 Variants
| Variant | Works app-only with | Token | Notes |
|---|---|---|---|
| `/drives/{d}/root/delta` | Sites.Read.All and up; Sites.Selected after a site grant | list-scoped (`4;#4;#1;3;<listId>;<ticks>;<changeNo>…`, base64) | the main feed |
| same + sharing Prefer set | same | usually SITE-scoped (`…;1;<siteId>;…`), but list-scoped tokens occur too (see the note below the table) | only variant that shows permission changes |
| `/drives/{d}/items/{folder}/delta` | same | site-scoped | 410 on any folder leaving the scope, and on a rename/move of the scope folder; 404 when it is deleted |
| `/sites/{s}/lists/{l}/items/delta` | Sites.Read.All | list-scoped | adds `fields`; never shows permissions; deleted children are `id:"-1"`; no timestamp token |
| `/sites/delta` | Sites.Read.All (v1.0 and beta) | — | site rows only (incl. OneDrive); fires on site-level settings, not content |

**Token scope is not fixed by the variant.** Decoding every deltaLink in the logs (base64, then URL-decode; the 4th field is the scope) showed: plain drive delta mostly list-scoped (3) and rarely site-scoped (1); Prefer-all drive delta mostly site-scoped (1207) but list-scoped in 140 cases; folder delta both. Read the scope from each token before building a change-log start token (§11.2), never assume it from the request. `[OBSERVED all delta logs, E-C]`

### 3.2 Options
- `token=latest`: an empty page and a deltaLink.
- `token=<ISO time>`: root delta only. A time older than ~2 months gives 410; a future time gives 410 with the "upload differences" text. Exact retention `[UNKNOWN]`.
- `$select` is honoured and copied into the deltaLink. Leave out `deleted` and you cannot see deletes.
- `$top` is a hint; ancestors are added on top. Default page ~200; `$top=999` gave one 623-item page with no duplicates.
- `$expand`: `permissions` gives 501; `listItem` gives only a navigation link.
- `Prefer` values (none is echoed in `Preference-Applied`):
  - `hierarchicalsharing`: the `shared` facet only on hierarchy roots (drive root `{}`, unique items `{scope:users}`). Without it EVERY item has `shared:{scope:users}`, which means nothing.
  - `deltashowsharingchanges`: adds `@microsoft.graph.sharedChanged:"True"`. Accepted alone (and it switches the token scope).
  - `deltatraversepermissiongaps`: requires `deltashowremovedasdeleted` (400 otherwise). Needed to see granted subtrees under ungranted ancestors.
  - `deltaExcludeParent`: drops the intermediate ancestors (the root row stays).

### 3.3 Payload
- Item: id, name, eTag, cTag (files), parentReference {driveId, driveType, id, path, siteId}, file {hashes.quickXorHash, mimeType} or folder {childCount}, fileSystemInfo, createdBy/lastModifiedBy, webUrl, size, shared, and an undocumented `isAuthoritative:false`. `sharepointIds` only if you `$select` it.
- Deleted row: id, `deleted:{state:"deleted"}`, parentReference {id, driveId, siteId} with no path, file/folder facet (hash all zeros), cTag `…,-1`, size 0, NO name.
- Permission marker: `@microsoft.graph.sharedChanged:"True"` on the changed item only, never on descendants. It carries no detail about who got what.

### 3.4 Paging, order, duplicates
- Parents always come before children.
- Every page repeats the ancestors of its items, so use the last occurrence and key by id.
- One delta call per drive returns everything changed since the token. It is a state feed, not an event log: two changes to one item come back as one row.

### 3.5 410 resync
- Body: `{"error":{"code":"resyncRequired","message":…}}`. Folder and Prefer cursors add `"@delta.lastProcessedChange":"1;1;<siteId>;<ticks>;<n>"`.
- `Location` = the same URL. Following it loops; restart from the base URL with no token.
- After a resync, nothing tells you what changed. Diff the full enumeration by id against local state, and re-read `/permissions` for everything (or, with `hierarchicalsharing`, at least for every item that has a `shared` facet: those are the unique-scope roots).
- A token from another drive gives 410. A malformed token gives 400 "Provided sync token is malformed".

Triggers seen for 410:

| Trigger | Which cursors |
|---|---|
| folder leaves the folder scope; scope folder renamed or moved | folder delta |
| web-level grant/revoke; library grant/revoke/reset; membership change of an SP group with a web-level role; site lock ReadOnly/Unlock; site sharing capability change; group visibility Public→Private | all Prefer cursors, every app |
| role change or reset ON A FOLDER | Prefer cursors of Sites.Read.All / ReadWrite.All / a Sites.Selected read app (FullControl gets SC) |
| file-level break-no-copy | a Sites.Selected read app |

Never seen: a 410 from token age over 10 h idle.

### 3.6 Other errors
- 423 `resourceLocked` while the site is NoAccess.
- 404 after library deletion or scope-folder deletion.
- 403 after a Sites.Selected grant is revoked (also for an old deltaLink).
- 404 (not 403) for an item outside a selected-scope app's grant.

### 3.7 Lag and throttling
- Lag < 1 s (§0).
- 600 uploads with 8 threads (41 s) and 300 GETs with 16 threads (4 s): no 429, and no `RateLimit-*` or `Retry-After` headers. `[OBSERVED E11]`
- Documented cost: delta with a token = 1 resource unit; permission reads = 5 RU; per-app limit 1,250-6,250 RU/min depending on licences. `[DOCUMENTED https://learn.microsoft.com/en-us/sharepoint/dev/general-development/how-to-avoid-getting-throttled-or-blocked-in-sharepoint-online]`

### 3.8 Identifiers
| Id | Same-drive move / rename | Recycle restore | Cross-site move |
|---|---|---|---|
| driveItem id | same | same | new |
| listItemId | same | same | new |
| listItemUniqueId (= the GUID inside eTag/cTag) | same | same | new |
| path | changes; descendants are NOT re-sent | | new |

List and web GUIDs repeat across sites made from one template, so key by driveId (or siteId + listId).

## 4. Permission model map (enough to read the reconcile results correctly)

### 4.1 Layers, from outside in
| Layer | What decides access | How to read it | Shows in delta? |
|---|---|---|---|
| Tenant policies: RAC, Restricted Content Discovery, conditional access / unmanaged devices, information barriers, sensitivity labels with encryption | can BLOCK a user despite an ACL grant (RCD only hides from search/Copilot) | SPO admin: `Get-SPOSite` (RestrictedAccessControl, Groups, SensitivityLabel, InformationBarriersMode), tenant settings (`m365 spo tenant settings list`) | not tested (licence); never in `/permissions` `[DOCUMENTED]` |
| Tenant sharing settings | which link types and guests are possible | `m365 spo tenant settings list` (here: SharingCapability ExternalUserAndGuestSharing, DefaultSharingLinkType AnonymousAccess, EEEU claim shown) | no |
| Site lock state | NoAccess = 423 for everyone including apps; ReadOnly = write rights removed | admin `GetSitePropertiesByUrl` / `m365 spo site list` | ReadOnly: 410 on +P; NoAccess: 423 |
| Site sharing capability | allows/blocks link kinds on that site | `m365 spo site list` → SharingCapability | 410 on +P |
| Site collection admins | full control everywhere, even through broken inheritance | `/_api/web/siteusers?$filter=IsSiteAdmin eq true`; on group sites the `…_o` claim is primary admin | invisible (CL User Update only) |
| M365 group connection | group owners = `_o` claim in the site Owners group + primary admin; members = members claim in the Members group | Graph `/groups/{id}/owners`, `/members`; SP `AssociatedOwnerGroup`/`MemberGroup` users | membership invisible; only /groups/delta |
| Web role assignments | inherited by every list and item that does not break | `/_api/web/roleassignments?$expand=Member,RoleDefinitionBindings` | 410 on +P |
| Library role assignments | same, one library | `/_api/web/lists(guid)/roleassignments` | break: root row; grant: 410 |
| Folder / item | unique scope or inherited | R1 `/permissions`, R2 `roleassignments`, `HasUniqueRoleAssignments` (SP REST only) | +SC on that item with +P (folder changes give 410 for R/RW apps) |
| Draft / approval visibility | minor versions and pending items are visible only to editors/approvers | list settings DraftVersionVisibility, EnableModeration | no `[DOCUMENTED]` |

Limits `[DOCUMENTED https://learn.microsoft.com/en-us/office365/servicedescriptions/sharepoint-online-service-description/sharepoint-online-limits]`: 50,000 unique scopes per list (5,000 recommended); inheritance cannot be broken or reset on lists/folders over 100,000 items.

Limited Access:
- A grant on an item adds "Limited Access" for that principal on every parent up to the web, and it stays after the revoke. `[OBSERVED P04/P05/P10]`
- Graph hides it. It grants nothing on its own (ViewPages/Open bits, `134287360`).

### 4.2 How each principal looks
| Principal | Graph `/permissions` (`grantedToV2`) | SP REST LoginName | Resolve to Entra |
|---|---|---|---|
| User | `user` {id = Entra object id, displayName, email} + `siteUser` {id = site user id, loginName} | `i:0#.f|membership|<upn>` (stays the OLD upn after a rename) | `user.id` |
| Entra security group (also dynamic, nested) | `group` {@odata.type sharePointIdentity, id = Entra object id, displayName} + `siteUser` | `c:0t.c|tenant|<groupId>` | `group.id`; SharePoint expands nesting (P14: the inner group's member got access) |
| Entra directory role (Global Administrator as admin) | `group` {id = role object id} + `siteUser` `c:0t.c|tenant|<roleId>` | same | looks like a group; it is a role |
| M365 group members | `group` {displayName "<name> Members", id = group id} + `siteUser` | `c:0o.c|federateddirectoryclaimprovider|<gid>` | `/groups/{gid}/members` |
| M365 group owners | `group` "<name> Owners" + `siteUser` | `…|<gid>_o` (on other sites ensureuser maps `_o` to the members principal) | `/groups/{gid}/owners` |
| Everyone except external users | `siteUser` only, "Everyone except external users" | `c:0-.f|rolemanager|spo-grid-all-users/<tenantId>` | all internal users |
| SP group | `siteGroup` {id = principal id, displayName, loginName} + `sharePointGroup` {id = base64("<siteId>_<principalId>"), title, principalId} (undocumented key) | group title | `/_api/web/sitegroups(id)/users`; members may be users, Entra groups or claims |
| Site collection admin (synthetic) | `user` + `siteUser`, role `owner`, on EVERY item, even when not in the item's role assignments | IsSiteAdmin=true | `user.id` |
| Sharing link | `link` {scope, type, preventsDownload} (+ `grantedToIdentitiesV2` for specific people), no grantedToV2 | `SharingLinks.<guid>.<Kind>.<id>`; anyone link also `c:0u.c|tenant|a.<id>` | exclude |
| Guest | before redemption: `siteUser` only (no `user` key; legacy `grantedTo.user.id` = the SP site-user id); after redemption: `user` {id = Entra object id} + `siteUser` `[OBSERVED E35]` | `i:0#.f|membership|<local>_<domain>#ext#@<tenant>` | decode the claim to the `…#EXT#@…` UPN and look it up in Entra (§2.8) |
| Deleted user / deleted group | still listed with the old displayName | still listed | Entra returns 404 / `@removed` |

Permission `id`: base64 of the SP group title or of the claim login name, so it is stable per principal.

### 4.3 Roles
| Graph role | SharePoint level |
|---|---|
| `owner` | Full Control, and site admins |
| `write` | Edit (Members), Contribute |
| `read` | Read (Visitors), and **custom levels** |

Hidden in Graph: Limited Access, Web-Only Limited Access, System.LimitedView. The real bitmask comes from R2 `RoleDefinitionBindings.BasePermissions` or from `GetUserEffectivePermissions`. Observed `Low` values: Read 138612833, Contribute 1011028719, Edit 1011030767, Full Control 4294705151, Limited Access 134287360.

### 4.4 Which read is the faithful source of truth
- R2 (SP REST `roleassignments`, `HasUniqueRoleAssignments`, `RoleDefinitionBindings`) is the complete ACL: real level names, Limited Access, SharingLinks groups.
- R1 (Graph `/permissions`) is complete for principals and links. It adds synthetic site-admin entries, maps every level to read/write/owner, and hides Limited Access. With any app it is enough to know WHO has at least read, except for custom levels that do not include Read.
- Neither one reflects tenant policies, lock state ReadOnly (R1 then showed only the admin), or Entra group membership. Those need their own reads (§4.1, /groups).

## 5. Gap signals (for what delta does not show)

### 5.1 Webhooks (E30, 2026-10-02 06:16-06:52 UTC)
Setup: five subscriptions on the research-delta-comm library, `changeType: updated`:
- w1: lab (FC), drive root, plain
- w2: lab (FC), drive root, `Prefer: includesecuritywebhooks`
- w3: crawler (R), drive root, `Prefer: includesecuritywebhooks`
- w4: lab, the list resource
- w5: crawler, drive root, plain

All five validated. `Preference-Applied` was absent and `notificationQueryOptions` was null on all of them, yet the header clearly took effect.

| Action | w1 plain (FC) | w5 plain (R) | w4 list | w2 security (FC) | w3 security (R) |
|---|---|---|---|---|---|
| A content edit | yes | yes | yes | yes | yes |
| B break inheritance on a file | — | — | — | yes | yes |
| C grant user on the file | — | — | — | yes | yes |
| D revoke that grant (2 min later) | — | — | — | **no** | **no** |
| K/L/M grant, revoke, reset on the same file (re-test) | — | — | — | yes ×3 | yes ×3 |
| E add user to an SP group that holds a grant | — | — | — | yes | yes |
| F/N add/remove a member of an Entra security group that holds a grant | — | — | — | **no** | **no** |
| G break+grant on a folder | — | — | — | yes | yes |
| H/I grant/revoke at web level | — | — | — | yes | yes |
| J org link | — | — | — | yes | yes |

Findings:
- Plain subscriptions fire only on content changes. With `includesecuritywebhooks`, permission-only changes also fire, for Sites.Read.All as well as FullControl.
- Notifications came 31-35 s after each action.
- One revoke (D) did not notify; a later revoke (L) did, so do not rely on a notification for every single change.
- Entra group membership changes never notify.
- The payload carries no item: `{subscriptionId, clientState, resource:"/drives/{d}/root", tenantId, resourceData:{"@odata.type":"#Microsoft.Graph.DriveItem"}, subscriptionExpirationDateTime, changeType:"updated"}`. It is only "go call delta".
- Documented: driveItem subscriptions work on the drive root only, max 42,300 min; latency usually < 1 min, up to 6 h. `[DOCUMENTED https://learn.microsoft.com/en-us/graph/api/resources/subscription]`

### 5.2 /groups/delta and /users/delta (lab app, Group.Read.All / User.Read.All)
- No `token=latest`. A full first pass is needed; with `$filter=id eq '<gid>'` a single group can be tracked (E21, E25, E33).
- `$select=members,owners` returns `members@delta` / `owners@delta` with only the changed member ids. Removals carry `@removed:{reason:"deleted"}`.
- **Changes are reported on the DIRECT group only.** Adding a user to sec1 (nested in sec-outer) reported only sec1 (P15). Expand with `/groups/{id}/transitiveMembers`.
- A dynamic-rule change appeared as an attribute change in `/users/delta` (10 s) and as `members@delta` on the dynamic group (60 s). P19
- Lag 10-60 s. A deleted group appears as `@removed` (P58). A deleted user appears in /users/delta as `@removed` (P34); restored users reappear.
- Documented: directory delta tokens expire after 7 days (`syncStateNotFound`). `[DOCUMENTED https://learn.microsoft.com/en-us/graph/delta-query-overview]` (not tested: too long)

### 5.3 SharePoint change log `POST /_api/site/getchanges` (delegated here)

> **Delegated vs app-only.** Everything in this subsection was observed with a DELEGATED site-admin token. Read app-only (SharePoint-API Sites.Read.All), the log keeps the item, list and web assignment/scope rows but DROPS the ChangeGroup (MemberAdd/MemberDelete) and ChangeUser rows: SP group membership and site-admin changes then show only as anonymous SystemUpdate rows on the User Information List, or not at all (§11.1).
Change types seen:
- 17 ScopeAdd (break), 18 ScopeDelete (reset), 11 AssignmentAdd, 12 AssignmentDelete (with ItemId for items; without it for web/list).
- 13 MemberAdd, 14 MemberDelete (SP groups only, with GroupId).
- 8 RoleAdd, 10 RoleUpdate (permission levels), 2 Update with UserId (site admin flag).
- 2 Update (web) for lock state and sharing capability; Add/DeleteObject with GroupId for SharingLinks groups; 4 Rename for moves.

It gives detail (which item, which group, which role definition) that delta lacks. With a delegated token it is the only signal for site-admin changes (app-only it is not: §11.1; use the synthetic `owner` entries in Graph R1 instead). It shows nothing for Entra or M365 membership or lifecycle. It is site-scoped. The token format matches the delta tokens (`1;1;<siteId>;<ticks>;<n>`), so a site token can be built from a delta token's ticks.

### 5.4 Sites.Selected and permission gaps (E21 S1-S4, E22b)
- No site grant: delta 403.
- Site-level read grant: delta sees everything, including items whose ACL excludes everyone, and the app can download them.
- A break-no-copy on a file gave 410 for this read app.
- Revoking the grant: even old deltaLinks answer 403.
- Item/folder-level grants (ListItems/Files.SelectedOperations.Selected):
  - root delta without Prefer → `root` only;
  - with the full Prefer set → the granted folder subtree and the granted deep file;
  - folder delta on an ungranted parent → 404;
  - LIST → the granted items with no Prefer;
  - GET of an ungranted item → 404.
- Creating the item-level app grant broke the item's inheritance (visible as SC to other apps).

## 6. Why some earlier results looked odd (resolved)
- **E25 "403"**: GetUserEffectivePermissions failed at 19:09 UTC because the site was in NoAccess lock (P46) at that moment. It was not a permission problem.
- **E25 groups_delta "empty"**: the one `members@delta` arrived at t = 70 s; later polls were empty because nothing else changed. P12/P13 saw it at 45 s for the same reason (their poll times were 10/45/100 s).
- **cD1/cF1 410 from P08**: not token age. E31 reproduced it with tokens taken seconds before the action: folder-level role changes give 410 to R and RW apps and SC to FC (§1.2, item 11).
- **P10 (folder reset) in the first run**: it ran at 16:41 UTC before the network failed. Logs show lab +P cursors with `inh` +SC and crawler +P cursors with 410. The re-run was a no-op (already reset).

## 7. Open questions (could not establish)
| # | Question | What was tried | What it needs |
|---|---|---|---|
| Q1 | **Decision 2026-10-02 (user): recorded as unknown, no sign-in test.** Working rule for consumers: resolve Entra security/dynamic group membership from Entra (`/groups/delta` + `transitiveMembers`), never from SharePoint's effective-permission answer. — Why does SharePoint's GetUserEffectivePermissions ignore Entra security-group and dynamic-group membership changes, including membership a user had when the group was created, while memberships older than the user's first appearance on the site were honoured and M365 group changes applied in under a minute? Is this only for never-signed-in users (SharePoint refreshes a user's group claims at sign-in)? | E25 (84 min), E26 (14 h), E32 (new group, re-ensureuser) | a human signs in as research-delta-u3 / u2 and opens the site, then re-check (see needs-a-human 1). Until then, for a mirror: Entra membership must be resolved from Entra, not from SharePoint's answer |
| Q2 | **Mostly resolved by E35 (§2.8).** Still open: guest expiry, a guest in an Entra group, links to guests. Original question: how a B2B guest appears in R1/R2, guest expiry, guest removal | tenant refuses invitations ("Guest invitations not allowed for your company"), even app-only with User.Invite.All | a mailbox outside the tenant + temporarily allowing B2B invitations (needs a human) |
| Q3 | RAC, sensitivity labels, information barriers, conditional access: do they ever appear in delta or in `/permissions`? | — | SharePoint Advanced Management licence; Purview label setup |
| Q4 | Teams private / shared channel sites, hub permission sync | not run | a team + channel; documented: separate sites, membership synced from Teams; a hub syncs Visitors only |
| Q5 | Why one revoke (E30 D) produced no security webhook | re-test L notified | more repetitions |
| Q6 | Exact change-log / delta-token retention | timestamp 2026-09-01 ok, 2026-08-01 410; 10 h idle ok | weeks of waiting; documented 60 days (on-prem) |
| Q7 | Whether `/sites/delta` reliably reports site create/delete/rename | only observed on setting changes | site lifecycle test (not run; would delete a research site) |
| Q8 | Large-library behaviour of 410 re-enumeration and of the 50k unique-scope limit | 623 items only | a big corpus |
| Q9 | Second-stage recycle bin, publish/unpublish under content approval in detail | partial (E23) | more runs |
| Q10 | Whether SC is ever set on descendants (e.g. with `hierarchicalsharing` removed) | DRIVE+P-H behaved like DRIVE+P | — |

## 8. Needs a human
1. **Sign-in test for Q1** (declined on 2026-10-02; Q1 stays open). Sign in once in a private browser window as `research-delta-u3@<tenant>.onmicrosoft.com` and as `research-delta-u2@…` (MFA registration may be asked). Open https://<tenant>.sharepoint.com/sites/research-delta-comm/Shared%20Documents/pl. Check whether u2 can open `f06.txt` (granted via the dynamic group) and u3 can open `f19.txt`. Note: u3 was removed from sec3 by E32 step 4, so first add u3 back to research-delta-sec3. Then re-run `scripts/e26_recheck.py`.
2. **Guest rows** (done on 2026-10-02 as E35, §2.8). Provide an external mailbox you control. Then allow B2B invitations for one experiment (record and revert the value), invite it, and redeem the invite.
3. **Search and policy visibility.** As u1, search for `f10.txt` (Everyone except external users) and `f14.txt` (an org link, now deleted): is search trimmed the same as the ACL? Optional; licence-bound parts (RAC/labels) are not possible on this trial.
4. **Cleanup decision.** Everything is listed in `TENANT_CHANGES.md`. Left in place on purpose:
   - sites research-delta-comm and research-delta-m365;
   - users u1-u5; groups sec1, sec-outer, dyn, m365, sec3;
   - apps research-delta-lab(-sel);
   - root-site folders, and <admin> as an extra admin of the m365 site.

   Already cleaned:
   - all webhook subscriptions deleted, tunnel and receiver stopped;
   - all anonymous links deleted (the root-site one by hand after a script parse bug, logged);
   - the All Company folder grant revoked;
   - site locks and sharing capability reverted.

   Still present and harmless: an org view link on research-delta-comm/pl/f20.txt (E30 J). The trial ends 2026-10-29.

## 9. Change log of this report
- E03-E13 (content, delta options, lag, scale, 410, ids) are as in the first version and are still valid.
- New this round: the permission catalogue P01-P58, E21/E22b/E23/E24/E31/E32/E33 (group site, Sites.Selected and gaps, library level, the Read.All 410 cause, owner claim, membership cache), the webhook run E30, and the Graph-only rerun E06 with cleanup.
- Tenant findings: device-code sign-in is blocked by security defaults (AADSTS530035); B2B invitations were refused on day 1 and accepted on day 2 (§2.8).
- 2026-10-12/13, round 4 (§12): Sites.Selected for document-level access. SharePoint-API Sites.Selected per site role (E-H), Graph R1 at Selected-`read` (E-I), one site grant for Graph and SharePoint REST (E-J, E-K), checked against Microsoft's documentation; Graph application permissions for membership reads (E-L), User.Read.All alone for a user-side snapshot (E-M); the combined app on the mirror library, a hidden-membership site group, and site metadata readable without a grant (E-N); and, on 2026-10-13, the SharePoint change log at Sites.Selected `read` (E-O).

## 10. Addendum, round 2: E-A..E-E (FullControl vs Read.All), 2026-10-02 12:41-13:08 UTC

Raw data: logs/EA-results.jsonl, EB-results.jsonl, EC-results.jsonl, EDE-results.jsonl.

### 10.1 E-A Sites.Selected at site role `fullcontrol` (research-delta-lab-sel on research-delta-comm)
- `POST /sites/{id}/permissions` with `roles:["fullcontrol"]` was accepted directly (201). PATCH to `read` worked too. `[OBSERVED EA]`
- Fresh Prefer-all cursors were taken right before each action:

| Action | labsel, Selected = fullcontrol | lab, FullControl.All | crawler, Read.All |
|---|---|---|---|
| P07 break inheritance on a folder | folder +SC | folder +SC | folder +SC |
| P08 grant on a broken folder | folder +SC | folder +SC | **410** |
| P10 reset inheritance on a folder | folder +SC | folder +SC | **410** |
| P06 break-no-copy on a file | file +SC | file +SC | file +SC |
| after PATCH back to `read`: P07 again | folder +SC | folder +SC | folder +SC |
| after PATCH back to `read`: P08 again | **410** | folder +SC | **410** |

Conclusion: the 410-free behaviour comes from the full-control ROLE, not from the tenant-wide scope. A Sites.Selected grant with `fullcontrol` on a site behaves exactly like Sites.FullControl.All for delta. `[OBSERVED EA]` The labsel grant is left at `read`.

### 10.2 E-B Escapes from a Read.All 410 (sp-crawler, P08-shaped folder grant)
1. **Timestamp token taken 2 min before the grant:** `GET /root/delta?token=<T0>` with the Prefer set → 410 `resyncRequired`, with `@delta.lastProcessedChange`. No escape. `[OBSERVED EB]`
2. **Folder-scoped +P cursor on the parent of the changed folder:** also 410. `[OBSERVED EB]`
3. **Full re-enumeration with `$top=999` + the full Prefer set:**
   - `$top=999` is honoured with the Prefer set: 1 page, 54 rows = 54 unique items, 588 ms.
   - Items with a `shared` facet: 27. Items whose `/permissions` contain at least one entry with no `inheritedFrom` key: 27. **Exact match 27/27**: 0 shared-but-inheriting, 0 unique-without-shared. The drive root is in both sets.
   - `/permissions` read: 309 ms per item, sequential, no throttling.

   `[OBSERVED EB]`

Sizing, extrapolated linearly; the per-page time at 999 items is `[UNKNOWN]`, since only 54 items were measured:
- Re-enumeration: about 11 ms per item → about 55 min for 300k items in 301 pages. Throttling cost: 301 delta calls.
- Then `/permissions` only for the `shared`-facet items (= unique scope roots). At 309 ms each sequentially: 1% unique (3k) ≈ 15 min; 10% (30k) ≈ 2.6 h. Parallel reads shorten this; the documented cost is 5 RU per permission read.
- Inheriting items do not need a read: their ACL equals the nearest ancestor that has a `shared` facet.

### 10.3 E-C App-only SharePoint REST change log
- A Graph-only app gets a token for `https://<tenant>.sharepoint.com/.default` (a token with no SharePoint roles), but every `_api` call answers **401**. This was true for sp-crawler (Graph Sites.Read.All) and for research-delta-lab (Graph Sites.FullControl.All). `[OBSERVED EC]`
- A new app **research-delta-sprest** has exactly one permission: application `Sites.Read.All` on "Office 365 SharePoint Online" (resource appId 00000003-0000-0ff1-ce00-000000000000; the CLI needed the SPN `https://microsoft.sharepoint-df.com`). Admin consent was needed and granted at creation. It got 200 on `_api/site` and `POST _api/site/getchanges` immediately. "ACS app-only is disabled" does not matter here: this is an Entra certificate token. `[OBSERVED EC]`
- **Folder grant detail:** the change log returns `ChangeType 11 AssignmentAdd` with ItemId (= the folder's listItemId 55), UniqueId, ListId, WebId and Time. **It does NOT name the principal or role**: `SharedWithUsers` and `SharedByUser` are null. `[OBSERVED EC]` So it says "which item", like SC, but works for Read.All, with no 410.
- **ChangeTokenStart from a delta token:**
  - The decoded delta token is `4;#4;#1;<scope>;<objectId>;<ticks>;<changeNo>;…`.
  - Rule: scope 3 = list → `POST _api/web/lists(guid'<objectId>')/getchanges`; scope 1 = site → `_api/site/getchanges`. Build the start token as `1;<scope>;<objectId>;<ticks>;-1`.
  - It worked for both the plain and the Prefer-all crawler drive token: 200, 41 changes for the hour before.
  - Mixing objects fails: a list-scoped token against `_api/site` → 500 "Cannot use the changeToken from one object against a different object".
  - The crawler's Prefer-all drive token used here was LIST-scoped; the scope varies per token (§3.1 note), so take it from the token.
  - `[OBSERVED EC]`
- **How far back:**
  - On research-delta-comm (created 2026-10-01 16:07), start tokens 1-365 days back all returned 200, starting at the site's first change. A page is capped at 1000 changes (default FetchLimit).
  - On the root site (created 2026-09-07), every start from 20 to 365 days back returned 200 and began at 2026-09-29 12:40 (that is when the root site's first change entries start).
  - A start older than the log does NOT throw, contrary to the on-prem doc: it starts from the oldest entry. The real retention is `[UNKNOWN]` because the tenant is younger than the documented 60 days.
  - `FetchLimit` must be sent as a string ("5"); a number gives 400 "Cannot convert a primitive value to … Edm.Int64".
  - `[OBSERVED EC]`

### 10.4 E-D and E-E: sp-crawler (Sites.Read.All) under every Prefer combination
Setup:
- A new library, research-delta-prefermx-46288. Folder `fold` and file `top.txt` both already have unique permissions; later the library itself is broken too.
- Fresh cursors (`token=latest`) for every combination, taken right before each action, read 20 s after. `[OBSERVED EDE]`

Combinations tried (Prefer header value):
- C0: no Prefer
- C1: `deltashowsharingchanges`
- C2: `hierarchicalsharing`
- C3: `deltashowremovedasdeleted`
- C4: `deltashowremovedasdeleted, deltatraversepermissiongaps`
- C5: `deltashowsharingchanges, hierarchicalsharing`
- C6: `deltashowremovedasdeleted, deltatraversepermissiongaps, deltashowsharingchanges`
- C7: all four
- C8: `deltashowsharingchanges, deltashowremovedasdeleted`
- C9: `deltatraversepermissiongaps` alone → refused already at `token=latest` with 400 "Must also prefer deltashowremovedasdeleted when preferring deltatraversepermissiongaps"

| Action | C0 | C1 | C2 | C3 | C4 | C5 | C6 | C7 | C8 |
|---|---|---|---|---|---|---|---|---|---|
| E-E: grant on a unique FOLDER | — | **410** | — | — | ROOT | **410** | **410** | **410** | **410** |
| control: grant on a unique FILE | — | file +SC | — | — | ROOT | file +SC | file +SC | file +SC | file +SC |
| E-D: web-level grant | — | **410** | — | — | ROOT | **410** | **410** | **410** | **410** |
| E-D: web-level revoke | — | **410** | — | — | ROOT | **410** | **410** | **410** | **410** |
| E-D: library-level grant | — | **410** | — | — | ROOT | **410** | **410** | **410** | **410** |

"—" means an empty change set (nothing at all). ROOT means only the drive root row came back.

Findings:
- **E-E:** for Sites.Read.All a folder grant gives 410 with `deltashowsharingchanges` ALONE. No minimal Prefer avoids it. `[OBSERVED EDE]`
- **E-D:** a web-level or library-level grant gives 410 under every combination that contains `deltashowsharingchanges` (C1, C5-C8), and nothing under C0, C2, C3. `[OBSERVED EDE]`
- **New:** `deltashowsharingchanges` is what turns a Read.All "can't describe this" into a 410. Without it (C4: `deltashowremovedasdeleted, deltatraversepermissiongaps`) every permission change, at any level (file, folder, library, web), returns just the drive ROOT row: no 410, no item, no SC. A pure permission change can therefore be told from "no change" (empty), but it is not localised. `[OBSERVED EDE]` **Caveat (main-session review):** library-settings changes (rename, column, versioning, approval) also return the ROOT row alone (§2.7, E23), so a ROOT-only C4 response means "a permission OR library-settings change", not a permission change for sure.
- `hierarchicalsharing` alone (C2) and `deltashowremovedasdeleted` alone (C3) show nothing for permission changes. `[OBSERVED EDE]`

### 10.5 Summary (for the FullControl.All vs Read.All decision)
1. 410-free permission tracking needs the full-control ROLE: Sites.FullControl.All, or Sites.Selected with site role `fullcontrol` per site. Read.All, ReadWrite.All and Selected-`read` all get 410 for folder-, library- and web-level changes. `[EA, E31]`
2. With Read.All there is no cheap escape from a 410: a timestamp token, a folder-scoped cursor on the parent, and every Prefer combination still give 410 (E-B, E-D/E-E).
3. With Read.All the 410 cost is: re-enumerate the drive (`$top=999` works with Prefer; ~11 ms per item measured on 54 items), then read `/permissions` only for the items with a `shared` facet. Those were exactly the unique-scope roots, 27/27, no mismatch (small lab library; re-check on a large one). `[EB]`
4. A middle path for Read.All: the C4 Prefer set gives a cheap "permissions (or library settings) changed somewhere in this drive" doorbell (ROOT row only) with no 410. `[EDE]`
5. The app-only SharePoint change log works with a SharePoint-API Sites.Read.All app (not with Graph-only apps): 401 for Graph apps, 200 for research-delta-sprest. It gives AssignmentAdd/ScopeAdd with the exact ItemId for folder changes where Read.All delta gives 410, but no principal or role. It accepts start tokens built from delta-token ticks (same scope object). `[EC]`
6. Read.All + C4 doorbell + app-only `getchanges` for the item ids + `/permissions` on those items = item-level permission tracking WITHOUT full control and without full re-enumerations. Caveat: web-level and SP-group-at-web changes still mean "everything under the web may have changed". `[EC, EDE]`
7. Unchanged gaps whatever the permission: Entra membership changes still need `/groups/delta`; site-admin changes need the change log with a DELEGATED token, or app-only the synthetic `owner` entries in Graph R1, because the app-only log does not report them (§1.1, §2.2–§2.3, §11.1). That app-only read has no trigger: delta, webhooks and the app-only log emit nothing for an admin change, so it must be POLLED on a schedule (for example R1 on each library's root, diffing the synthetic `owner` entries), and an admin change is only seen at the next poll.

### 10.6 E-F App-only site groups and site admins (SharePoint-API Sites.Read.All app), 2026-10-02 13:14 UTC
Read-only; raw data `logs/EF-results.jsonl`.

| Call (app research-delta-sprest; control: sp-crawler) | sprest | crawler (Graph-only) |
|---|---|---|
| `GET /_api/web/sitegroups` | 200: all 6 groups, incl. "Limited Access System Group" entries | 401 |
| `GET /_api/web/sitegroups(<id>)/users`, default site groups (Owners/Members/Visitors) | 200: members incl. users (`i:0#.f|membership|…`, PrincipalType 1) and Entra groups as claims (`c:0t.c|tenant|<oid>`, PrincipalType 4) | — |
| same, custom SP group with `OnlyAllowMembersViewMembership = true` | **403** Access denied | — |
| `GET /_api/web/siteusers?$filter=IsSiteAdmin eq true` | 200 but **empty** | 401 |
| `siteusers` unfiltered / `getbyid(<admin>)` | 200, but the real site collection admin has **`IsSiteAdmin: false`** | — |
| `GET /_api/site/owner` | **403** | — |

Delegated (site admin) for comparison: the IsSiteAdmin filter returns the admin, and the custom group has `OnlyAllowMembersViewMembership = true`. `[OBSERVED EF]`

Findings:
- App-only SharePoint-API Sites.Read.All CAN read site groups and the membership of groups whose membership is visible to everyone (the default Owners/Members/Visitors). It CANNOT read a group set to "only members can view membership". `[OBSERVED EF]`
- App-only Sites.Read.All CANNOT see site collection admins: `IsSiteAdmin` is false for the real admin and `site/owner` is 403. `[OBSERVED EF]` Whether a SharePoint-API `Sites.FullControl.All` app sees them is `[UNKNOWN]` (not tested). The app-only alternative already observed: Graph `/permissions` lists site admins as synthetic `owner` entries on every item (§4.2), and the change log shows `Update(User)` when the admin flag changes (§2.3).

## 11. Addendum, round 3 (E-G): the SharePoint change log, read app-only, as the primary permission feed (2026-10-02 13:38-13:55 UTC)

All reads used research-delta-sprest (app-only, SharePoint-API Sites.Read.All); getchanges was called with odata=verbose so each row carries its object type. Raw data: logs/EG-complete.jsonl, EG-tokens.jsonl, EG-lag.jsonl, EG-volume.jsonl, EG-r2.jsonl, and EG.jsonl (every request with its response headers).

### 11.1 Completeness: what `POST _api/site/getchanges` returns app-only, one instance per class `[OBSERVED EG-complete]`
| Action class | Rows returned (object type, ChangeType) | Ids present |
|---|---|---|
| file break (copy) | ChangeItem AssignmentAdd + ScopeAdd | ItemId, UniqueId, ListId, WebId |
| file grant | ChangeItem AssignmentAdd | same |
| file role change (add Contribute, remove Read) | ChangeItem AssignmentAdd + AssignmentDelete | same |
| file revoke | ChangeItem AssignmentDelete | same |
| folder break / grant / reset | ChangeItem AssignmentAdd+ScopeAdd / AssignmentAdd / AssignmentDelete+ScopeDelete | ItemId = the FOLDER, UniqueId, ListId, WebId |
| library break / grant / reset / break with clearSubscopes=true | ChangeList AssignmentAdd+ScopeAdd / AssignmentAdd / AssignmentDelete+ScopeDelete / AssignmentAdd+ScopeAdd | ListId, WebId, no ItemId. The clearSubscopes break looks IDENTICAL to a normal break: nothing about the child scopes it erased |
| web grant / revoke | ChangeWeb AssignmentAdd / AssignmentDelete | WebId only |
| SP group add member (default Members group AND custom group) | 2 × ChangeItem **SystemUpdate** on the hidden User Information List (ListId <guid>, ItemId = the user's site-user id) | **no GroupId; no MemberAdd row** |
| SP group remove member (both kinds) | **nothing at all** | — |
| custom permission level edit | ChangeWeb RoleUpdate | WebId only, no RoleDefinitionId |
| site admin add / remove | ChangeItem SystemUpdate + Update on the User Information List (ItemId = user) | no ChangeUser row |
| org link / people link create | ChangeItem Add on the User Information List (the SharingLinks principal) + ChangeItem AssignmentAdd on the file (people link: 2 rows); org link also ChangeSite Update | ItemId of the file |
| link delete | ChangeItem AssignmentDelete on the file + DeleteObject on the User Information List | ItemId |
| move an inheriting file into a unique folder | ChangeItem Rename only (no assignment row) | ItemId |
| folder rename; folder move across scopes | ChangeItem Rename only | ItemId = the folder |

`SharedByUser` and `SharedWithUsers` were always null, and no row ever names the principal or the role.

**Cross-check: app-only and delegated give different results** (same change window, same query, both flags true) `[OBSERVED EG-complete "group-membership cross-check"]`:

| Action | App-only rows | Delegated rows (Global Admin) |
|---|---|---|
| custom group add | SystemUpdate rows only | ChangeUser Update (UserId 13) + SystemUpdate |
| custom group remove | nothing | ChangeGroup **MemberDelete (GroupId 20)** |

So the app-only SharePoint-API Sites.Read.All feed drops ChangeGroup and ChangeUser rows: SP group membership and site-admin changes cannot be seen app-only at this permission. A stronger app permission (Sites.Manage/FullControl on the SharePoint API) may fix it, but that is `[UNKNOWN]` (the test app for it was not created in this round). Main-session caveat: a SystemUpdate on the User Information List is not specific to group membership; profile sync can emit it too.

Key questions:
- **A library- or web-level change carries ListId (library) or WebId (web)**, so the scope to re-read is known. A web-level change still means "every inheriting item in the web".
- **A folder ScopeAdd/ScopeDelete/AssignmentAdd names the folder (ItemId + UniqueId).** Its descendants are NOT listed. To find them without listing the whole library, enumerate under that folder: folder-scoped Graph `/items/{id}/children` recursively, or folder delta (which has its own 410 issues).
- **Moves and renames carry no assignment row.** A move into a unique folder changes the item's ACL, but the log only says Rename, so every Rename/Move must be treated as "re-resolve the inherited ACL".

### 11.2 Tokens and paging `[OBSERVED EG-tokens]`
- **Start token from a Graph delta token:** decode the delta token (`4;#4;#1;3;<listId>;<ticks>;…`) and build a SITE token for the same site: `1;1;<siteId>;<ticks>;-1`. It worked (200), here with ticks minus 1 day. A list-scope token works against `web/lists(guid)/getchanges` (round 2).
- **Paging:** `FetchLimit` (sent as a STRING) sets the page size; with no FetchLimit a page is capped at 1000 rows.
  - The next page starts from the `ChangeToken.StringValue` of the last row returned; stop when a page has fewer rows than FetchLimit.
  - Seven pages of 200 (1,275 rows): no duplicates, ordered by ticks and change number.
  - `ChangeTokenEnd` is honoured (the last row's ticks ≤ end), but the 1000-row cap still applies within the window.
- **A start older than the log does not fail.** Asked for 30 or 365 days back, the first row was the site's first change (2026-10-01 16:07, the site's creation). That row's ticks are 29 / 364 days later than the requested start. A consumer CAN detect the case: if the first row's ticks are much later than the start ticks, either the window was quiet or the log was truncated. The two cannot be told apart from the response alone. `[UNKNOWN]` whether the change number (the 5th field, monotonic, shared by the content database) can prove a gap.
- **SPO retention:** still `[UNKNOWN]`. The research site is 1 day old; on the root site (created 2026-09-07) the oldest entry was 2026-09-29.

### 11.3 Lag `[OBSERVED EG-lag]`
Polled every 1 s, 3 trials each:

| Action | Lag after the write returned |
|---|---|
| file break | 0.15 s, 0.10 s, 0.09 s |
| folder grant | 0.09 s, 0.10 s, 0.10 s |
| web grant | 0.09 s, 0.09 s, 0.14 s |

Every row was present on the first read. The change log is synchronous, like delta.

### 11.4 Volume and filtering `[OBSERVED EG-volume]`
Burst: 100 content edits on 10 files, plus break+grant on a file and break on a folder.

| ChangeQuery flags | Rows |
|---|---|
| all flags | 105: 100 Update, 3 AssignmentAdd, 2 ScopeAdd |
| permission types (RoleAssignment*, RoleDefinition*, GroupMembership*, SecurityPolicy, Group, User, Web, List, Site), Item omitted or Item=false | **0**: item-level assignment rows need the `Item` object flag |
| the same + `Item=true` | **5**: exactly the 3 AssignmentAdd + 2 ScopeAdd, no content Updates |
| only `RoleAssignmentAdd, RoleAssignmentDelete, Item` | 5 item rows, but web and library assignment rows are then MISSING: they need the `Web` and `List` flags |
| permission types + `Item, List, Web` | item, list and web assignment rows only (checked with a web grant/revoke and a library grant) |

Rule: change-type flags AND object flags must both be set. `RoleAssignmentAdd/Delete + Item + List + Web` gives a permission-only feed with no content rows, but it does NOT include permission-level edits (`RoleUpdate`, a ChangeWeb row, §11.1). Add `RoleDefinitionAdd/Update/Delete` (with `Web`) to keep them. Whether a level edit actually comes through that extended filter was not exercised in this burst `[UNKNOWN]`; the level edit row itself was observed with all flags set.

### 11.5 R2 app-only, SharePoint-API Sites.Read.All `[OBSERVED EG-r2]`
| Call | Result |
|---|---|
| `web/roleassignments`, `lists(guid)/roleassignments`, `items(n)/roleassignments` | **403** UnauthorizedAccessException |
| `HasUniqueRoleAssignments` on web, list, item | 200 |
| `sitegroups` | 200; includes "Limited Access System Group For List/Web …" |
| `sitegroups(id)/users`, `AssociatedMemberGroup/users` | 200 (403 for a group with OnlyAllowMembersViewMembership, §10.6) |
| `roledefinitions` | 200, with BasePermissions; includes Limited Access, Web-Only Limited Access, System.LimitedView/Edit |
| `siteusers?$filter=IsSiteAdmin eq true` | 200 but EMPTY (the admins were not returned) |

The actual role assignments (and with them the SharingLinks groups) are NOT readable app-only at Read.All. Graph `/permissions` remains the only app-only ACL read at this level.

Also: resetting inheritance on a file removes its sharing links silently. The f20 org link from E30 was gone after the later reset. `[OBSERVED EG-r2, E30]`

### 11.6 Throttling
117 app-only SP REST calls (109 × 200, 8 × 403): no 429, and no Retry-After, RateLimit-* or x-ms-resource-unit headers. `[OBSERVED EG.jsonl]`

### 11.7 Not tested in this round
Decision 2026-10-02 (user): not tested; the design does not ask customers for SharePoint-API Sites.Manage.All / FullControl.All, so this stays `[UNKNOWN]`.
Creating `research-delta-spmanage` (SharePoint-API Sites.Manage.All) to find the minimal permission for app-only roleassignments and ChangeGroup/ChangeUser rows was blocked by the research tooling's safety check ("Permission Grant"); nothing was created.

### 11.8 Summary
1. App-only getchanges (SharePoint-API Sites.Read.All) is a complete, synchronous (~0.1 s), 410-free feed of ROLE-ASSIGNMENT and SCOPE changes: item (ItemId+UniqueId), folder (names the folder), library (ListId), web (WebId), link create/delete, level edits (RoleUpdate on the web).
2. It never names the principal or role; you re-read `/permissions` on the named item, or the whole library/web for ListId/WebId rows.
3. It does NOT show SP group membership changes (removals leave nothing; additions only leave anonymous User-Info-List SystemUpdates) or site-admin changes as such. Delegated sees MemberAdd/MemberDelete/User rows, app-only does not.
4. Moves and renames give only Rename rows: inherited-ACL changes from moves must be inferred.
5. clearSubscopes=true is indistinguishable from a plain break.
6. Filters work: RoleAssignmentAdd/Delete + Item + List + Web returns permission rows only (5 of 105 in a 100-edit burst). Add RoleDefinitionAdd/Update/Delete to also keep permission-level edits (RoleUpdate); that extended filter is untested.
7. Paging: FetchLimit (string) + last-row ChangeToken. A too-old start silently begins at the oldest entry; detectable as a tick gap, not provable.
8. R2 role assignments are 403 at this permission; HasUniqueRoleAssignments, site groups, members and role definitions are readable.
9. Verdict: getchanges can be the primary feed for item, folder, library and web ACL changes with plain Graph delta and no full control, PLUS /groups/delta for Entra and an SP-group membership poll (sitegroups/users diff), because the app-only log is blind to SP group membership. Main-session caveat: that poll cannot read groups set to "only members can view membership" (403, §10.6), and site admins are invisible app-only at this permission (§10.6).

## 12. Addendum, round 4 (E-H..E-O, 2026-10-12/13): Sites.Selected for document-level access; E-H: SharePoint-API Sites.Selected, app-only, 2026-10-12 07:3x-07:43 UTC

Question (#3787, SharePoint document-level access): is app-only SharePoint REST with the SharePoint-API
`Sites.Selected` permission and a per-site grant enough to read what document-level access needs?
App `research-delta-spsel` has ONE application permission, Sites.Selected on Office 365 SharePoint
Online (00000003-0000-0ff1-ce00-000000000000), admin-consented, certificate credential. Site grants on
`research-delta-comm` were created and changed through Graph `POST/PATCH /sites/{id}/permissions` by
research-delta-lab, and removed at the end of each run. Re-run: `deltalab probe selected_sp_roles` in keboola/agnes-sharepoint-corpus. `[OBSERVED EH]`

| Call (research-delta-comm) | no grant | read | write | manage | fullcontrol |
|---|---|---|---|---|---|
| `_api/web` | 403 | 200 | 200 | 200 | 200 |
| `_api/web/sitegroups` | 403 | 200 | 200 | 200 | 200 |
| `sitegroups(id)/users`, membership visible (Owners/Members/Visitors) | — | 200 | 200 | 200 | 200 |
| `sitegroups(id)/users`, `OnlyAllowMembersViewMembership = true` | — | 403 | 403 | 403 | 200 |
| `_api/web/roledefinitions` | 403 | 200 | 200 | 200 | 200 |
| `_api/web/siteusers?$filter=IsSiteAdmin eq true` | 403 | 200, **empty** | 200, **empty** | 200, **empty** | 200, 1 admin |
| `_api/web/roleassignments?$expand=Member,RoleDefinitionBindings` | 403 | 403 | 403 | 403 | 200 (20) |
| item `ListItemAllFields?$select=HasUniqueRoleAssignments` | 403 | 200 | 200 | 200 | 200 |
| item `ListItemAllFields/roleassignments?$expand=…` | 403 | 403 | 403 | 403 | 200 (6) |
| `_api/site?$select=RestrictedAccessControl,RestrictedAccessControlGroups` | 403 | 200 `{}` | 200 `{}` | 200 `{}` | 200 `{}` |

Control: `/sites/agnes-test` with no grant answers 403 on every call. Group members returned by any
role carry `AadObjectId.NameId` (all of them: 2/2, 1/1). The restricted-access select returns an empty
object for every role, so this call says nothing about restricted site access; reading it app-only was
not established.

- SharePoint-API Sites.Selected works for SharePoint REST once the site is granted; with no grant
  every call is 403. `[OBSERVED EH]`
- `read`, `write` and `manage` are NOT enough for document-level access: role assignments (web and
  item) are 403, the members of a group with hidden membership are 403, and site collection admins come
  back as an EMPTY list with 200, a silent failure like Sites.Read.All in E-F (§10.6). `[OBSERVED EH]`
- `fullcontrol` is the minimum site role that reads all of it. `[OBSERVED EH]`
- Caveat: the manage run was a fresh grant 23 s after the fullcontrol grant was deleted; its results
  match read/write, so no cached fullcontrol was in effect. `[INFERRED]`

### 12.1 E-I: Graph R1 with Graph Sites.Selected at site role `read`, 2026-10-12 07:47 UTC

Read-only. `research-delta-lab-sel` (Graph Sites.Selected, site role `read` on research-delta-comm since
E-A) read R1 of `pl/brk` (unique) and `pl/inh`; `research-delta-lab` (Sites.FullControl.All) was the
control. Both apps got 200 and the SAME entries: 6 on pl/brk (application read, three site groups
owner/read/write as `siteGroup`+`sharePointGroup`, users with `user`+`siteUser` owner/write) and 5 on
pl/inh. Re-run: `deltalab probe selected_read_r1`. `[OBSERVED EI]`

Wider check, 2026-10-12 09:58 UTC, read only: every unique-permission item in research-delta-comm whose R1 (as `research-delta-lab`) holds an Entra group grant or a sharing link, 8 items. `research-delta-lab-sel` at Selected-`read` got the identical entries on all 8, covering the kinds application, Entra group (`group`+`siteUser`), sharing link, SharePoint group and user. `[OBSERVED EI2]`

So document-level access does not need `fullcontrol` for reading ACLs: Graph R1 at Selected-`read`
gives the item ACL (users with Entra ids, Entra groups, site groups, links, and site collection admins
as `owner`, §4.2), and SharePoint REST `sitegroups(id)/users` at Selected-`read` (E-H) gives the members
of site groups with visible membership. What `read` still cannot do: members of a group set to "only
members can view membership" (403), the site-admin list over SharePoint REST (empty), and 410-free
delta for folder/library/web permission changes (E-A). Not tested: one app holding BOTH Graph and
SharePoint Sites.Selected with a single site grant (E-H suggests one grant serves both resources,
because a grant made through Graph opened SharePoint REST for an app with only the SharePoint
permission). `[INFERRED]`

### 12.2 E-J and E-K: one site grant for both Graph and SharePoint REST, 2026-10-12 07:51-08:29 UTC

Question (#3787): with Sites.Selected on BOTH Microsoft Graph and the SharePoint API, does ONE site grant
made through Graph `POST /sites/{id}/permissions` serve both APIs? This is the client's target setup:
they have a Graph Sites.Selected app with a per-site read grant and would add SharePoint Sites.Selected.

**E-K, existing app (the client's case).** `research-delta-lab-sel` had Graph Sites.Selected (+ the three
SelectedOperations permissions) and a site grant `read` on research-delta-comm; Graph R1 worked (E-I).
At 08:15:28 UTC the SharePoint-API Sites.Selected was added with admin consent, no new grant. Polled every
minute with fresh tokens (roles: Graph [Sites.Selected, 3x SelectedOperations], SharePoint
[Sites.Selected]). From the first poll 30 s later: Graph R1 on pl/brk 200, Graph delta 200, SharePoint
`sitegroups` 200, `sitegroups(id)/users` 200. Re-run: `deltalab probe selected_add_sp`. `[OBSERVED EK]`

**E-J, new app.** `research-delta-spboth`, created 07:51 UTC with Sites.Selected on both resources at once,
admin-consented; tokens carried roles=[Sites.Selected] for both audiences. Three runs (07:51, 08:02,
08:16), each: no grant, one grant `read` through Graph, control site, PATCH to `fullcontrol`, grant deleted.
Re-run: `deltalab probe selected_both`.

| Call | no grant | read | fullcontrol | grant deleted |
|---|---|---|---|---|
| SP REST `sitegroups` | 403 | 200 | 200 | 403 (within 30 s) |
| SP REST group users, visible membership | – | 200, AadObjectId.NameId on all | 200 | – |
| SP REST group users, hidden membership | – | 403 | 200 | – |
| SP REST `roledefinitions` | 403 | 200 | 200 | – |
| Graph `/sites/{id}`, drive delta, R1 | 401 | 401 | 401 | 401 |
| control site (no grant), both APIs | Graph 401, SP 403 | | | |

Graph answered 401 `generalException` / innerError `spException` on `/sites/{id}`, drives and items for the
whole 37 minutes, with and without a grant, while `/sites/{host}:{path}` already answered 403 at 08:16.
SharePoint REST honoured the grant at once. At 08:29:10 (38 min after the app was created) Graph answered
403 instead of 401 with no grant and the fourth run was clean:

| Call (run 4, 08:29-08:31) | no grant | read | fullcontrol | grant deleted |
|---|---|---|---|---|
| Graph `/sites/{id}`, drive delta, item | 403 | 200 | 200 | – |
| Graph R1 on pl/brk | 403 | 200 | 200 | 403 |
| Graph file download | – | 200 | 200 | – |
| Graph old deltaLink (taken at read) | – | – | – | 403 |
| SP REST `sitegroups`, `roledefinitions` | 403 | 200 | 200 | 403 |
| SP REST group users, visible / hidden membership | – | 200 / 403 | 200 / 200 | – |
| control site, both APIs | 403 | | | |

So the 401 was slow first-time propagation of a new app on the Graph-to-SharePoint path (about 38 min),
not a property of an app that has both permissions. `[OBSERVED EJ]`

- One site grant made through Graph covers both APIs for an existing Graph Sites.Selected app that gets
  SharePoint Sites.Selected added; it takes effect within 30 s and Graph keeps working. `[OBSERVED EK]`
- A brand-new app with one grant also covers both APIs, but only after Graph has caught up: Graph
  answered 401 `spException` for about 38 minutes after the app was created, while SharePoint REST worked
  at once. Plan onboarding with that delay and test Graph explicitly. `[OBSERVED EJ]`
- Documentation check (2026-10-12, learn.microsoft.com): one grant for both APIs is
  confirmed only by implication; the new-app delay is undocumented; Graph R1 returning the full ACL to a
  `read` app goes AGAINST the Graph docs ("only the owner sees all sharing permissions"), so it may change
  without notice; the fullcontrol requirement for role assignments matches the documented base permission
  (Enumerate Permissions is only in Full Control and Manage Hierarchy).

### 12.3 E-L: Graph application permissions for membership-snapshot reads, 2026-10-12 08:57-08:59 UTC

Question (#3787): which Graph APPLICATION permission does each membership read strictly need? Read-only
calls against user `e2e-p-full` (member of `e2e-G-proj`, owns nothing) and group `e2e-G-proj`
(2 members). Permissions were added with admin consent at 08:57 (TENANT_CHANGES.md); the roles below are
read from each token. Re-run: `deltalab probe membership_perms` in keboola/agnes-sharepoint-corpus.

| Call | GroupMember.Read.All only (spsel) | User.Read.All (+Sites.Selected) (spboth) | both (spboth, phase 2) | reference: lab (Group.Read.All, GroupMember.Read.All, User.Read.All, …) |
|---|---|---|---|---|
| `/users/{oid}/transitiveMemberOf` | 403 | 200, 2 groups, ids match, **no displayName** | 200, 2, with names | 200, 2, with names |
| `/users/{oid}/transitiveMemberOf/microsoft.graph.group` | 403 | 200, same as above | 200, with names | 200, with names |
| `/users/{oid}/ownedObjects` | 403 | 200, 0 | 200, 0 | 200, 0 |
| `/users/{oid}?$select=accountEnabled` | 403 | 200 | 200 | 200 |
| `/groups/{id}/transitiveMembers` | 200, 2 users, ids match, **no displayName** | 403 | 200, 2, with names | 200, 2, with names |

- The two permissions cover different directions: User.Read.All reads a user's memberships and
  `accountEnabled`; GroupMember.Read.All reads a group's members. Neither alone reads both. `[OBSERVED EL]`
- With one permission alone the objects on the OTHER side come back with ids only (no displayName): the
  ids are complete and correct, the properties are silently trimmed. `[OBSERVED EL]`
- `ownedObjects` was empty for this user, so its completeness is not tested. `[OBSERVED EL]`
- A newly added consent reached the token within about 1 minute for an existing app. `[OBSERVED EL]`

### 12.4 E-M: is User.Read.All alone enough for a user-side membership snapshot? 2026-10-12 09:00 UTC

Read-only comparison of `research-delta-spboth` (token roles exactly Graph `Sites.Selected` +
`User.Read.All`) with `research-delta-lab` (reference: Group.Read.All, GroupMember.Read.All,
User.Read.All, …). `research-delta-u3` owns the M365 group research-delta-m365 and, for this test, the
security group research-delta-sec3; `research-delta-u1` is in sec1, and sec1 is in sec-outer. Re-run:
`deltalab probe user_side_snapshot` in keboola/agnes-sharepoint-corpus.

| User / call | reference | User.Read.All only |
|---|---|---|
| u3 `ownedObjects` (+ `/microsoft.graph.group`) | 200, 2: research-delta-m365 (M365), research-delta-sec3 (security) | 200, 2, same ids, no displayName |
| u3 `transitiveMemberOf` (+ cast) | 200, 2 (both M365) | 200, 2, same ids, no displayName |
| u1 `ownedObjects` | 200, 0 | 200, 0 |
| u1 `transitiveMemberOf` (+ cast) | 200, 5: two M365, dynamic, sec1, sec-outer (nested) | 200, 5, same ids, no displayName |
| `accountEnabled` (u1, u3) | 200 | 200 |

- With User.Read.All alone, `ownedObjects` lists owned M365 and security groups and `transitiveMemberOf`
  lists M365, dynamic, direct and NESTED security groups, all with the same ids as the reference; only the
  group properties (displayName) are trimmed. `[OBSERVED EM]`
- So User.Read.All alone is enough for a user-side snapshot that needs ids only. `[OBSERVED EM]`
- Side effect: a group's last owner cannot be removed (CLI and Graph 400), so u3 stays owner of sec3
  until the research cleanup deletes the group. `[OBSERVED EM]`

### 12.5 E-N: the O2 app on mirror-a, and a hidden-membership site group, 2026-10-12 13:53-14:10 UTC

Setup for the #4178 slice 2 end-to-end check. App research-delta-spboth (Graph Sites.Selected + User.Read.All, SharePoint
Sites.Selected; token roles checked) got site role `read` on /sites/mirror-a. On fixture `C/c-notes.docx` inheritance was
broken with entries copied, and a new site group `e2e-hidden-members` (id 418, only members can view membership, member
e2e-p-none) got Read. e2e-p-disabled was disabled.

| call (as) | state | result |
|---|---|---|
| Graph item `/permissions`, drive `delta` on mirror-a (spboth) | grant `read` | 200, 200 [OBSERVED E-N] |
| SharePoint REST `sitegroups` on mirror-a (spboth) | grant `read` | 200 [OBSERVED E-N] |
| SharePoint REST `sitegroups(418)/users`, hidden group (spboth; also sprest with Sites.Read.All) | grant `read` | 403, 403 [OBSERVED E-N] |
| Graph `/permissions` of c-notes.docx (lab) | — | ordinary `siteGroup` entry for e2e-hidden-members, roles `read` [OBSERVED E-N] |
| p-none opens c-notes.docx (delegated) | member of hidden group | 200 [OBSERVED E-N] |
| Graph `GET /sites/{path}` and `/sites/{id}` (with or without `$select`) on sites with NO grant (spboth, app ~6 h old, holding a grant on mirror-a) | no grant | 200 with site metadata [OBSERVED E-N] |
| Graph `/sites/{id}/drives`, `/sites/{id}/lists` on a site with NO grant (spboth) | no grant | 200 with an EMPTY `value` [OBSERVED E-N] |
| Graph `/drive/root/children`, SharePoint REST `/_api/web` on sites with NO grant (spboth) | no grant | 403, 403 [OBSERVED E-N] |

Conclusion: the O2 app reads mirror-a through both APIs with one `read` grant. It cannot read the members of an
"only members can view membership" group, so that group stays an unresolvable principal. Graph Sites.Selected without a
grant returns the site's own metadata (200) and empty drive and list collections (200, `value: []`), but no content
(403). So neither a 200 on the site lookup nor a 200 on `/drives` proves a grant: check for a non-empty drive list or a
content read. In E-J (08:29 UTC, app ~40 min old, no grant anywhere) the exact same `/sites/{id}?$select=id,displayName`
call returned 403; at 14:12 it returned 200. Two things changed in between, and E-N cannot tell which one caused it: the
app's age, and the app now holding a grant on another site (mirror-a).

### 12.6 E-O: SharePoint REST change log with Sites.Selected + site role `read`, on mirror-a, 2026-10-13 10:49-11:28 UTC

App research-delta-spboth, token roles Graph [Sites.Selected, User.Read.All], SharePoint [Sites.Selected]; its `read`
grant on /sites/mirror-a from E-N (unchanged). Writes were delegated (m365 CLI, Global Admin) on an own folder
`zz-acl-analysis-2026-10-10/zz-changelog-2026-10-13/` (list item 1973644) in a quiet window agreed with the slice 5 run.
Start tokens per action: Graph `GET /drives/{d}/root/delta?token=latest` as spboth, decoded (`4;#4;#1;3;<listId>;<ticks>;…`,
list-scoped), then `1;1;<siteGuid>;<ticks>;-1` for `POST /_api/site/getchanges` and `1;3;<listId>;<ticks>;-1` for
`POST /_api/web/lists(guid'<listId>')/getchanges` (§10.3 rule). Body: `{"query": {"__metadata": {"type": "SP.ChangeQuery"},
<flags>: true, "ChangeTokenStart": {"__metadata": {"type": "SP.ChangeToken"}, "StringValue": "<token>"}, "FetchLimit": "1000"}}`
with odata=verbose; flags = all object and change types incl. Group, User, GroupMembershipAdd/Delete. Polled every 1 s.
The experiment script stays in the research notes; it needs delegated writes in an agreed quiet window.

| action | app-only rows (site / list scope) | latency site / list | delegated |
|---|---|---|---|
| getchanges, no change (10:49) | 200 / 200 | – | – |
| folder break (copy) | ChangeItem AssignmentAdd + ScopeAdd, ItemId 1973644 | 0.22 s / 0.34 s | – |
| grant u5 Read on folder | ChangeItem AssignmentAdd, ItemId | 0.20 s / 0.31 s | – |
| revoke u5 Read | ChangeItem AssignmentDelete, ItemId | 0.18 s / 0.30 s | – |
| add u5 to Mirror A Visitors | 2 × ChangeItem SystemUpdate on the User Information List (ItemId 419 = u5's site user); NO MemberAdd, no GroupId (60 s) | – | MemberAdd GroupId 4, ChangeUser Update UserId 419 |
| remove u5 from Visitors | NOTHING (60 s) | – | MemberDelete GroupId 4 |
`[OBSERVED E-O]`

- Same result as E-G (Sites.Read.All, §11.1): the app-only log carries item/folder ACL changes but not SharePoint
  group membership. Sites.Selected `read` does not change that.
- A start token built from the delta token's ticks is inclusive at tick precision: the window after the grant also
  returned the break's AssignmentAdd (same tick as the token). Dedupe by ChangeToken. `[OBSERVED E-O]`
- Leak check: every app-only row carried only ChangeType, ItemId, UniqueId, ListId, WebId, SiteId, Time and the token;
  no principal, role, user name, URL or title. The user id in a SystemUpdate row (419) is resolvable with
  `getuserbyid(419)`, which the same app can read anyway (200), as `siteuserinfolist/items` and `sitegroups` (200).
  So nothing beyond what site role `read` already exposes. `[OBSERVED E-O]`
- Read-only, the last 30 min of mirror-a also showed slice 5's ScopeDelete/ScopeAdd/AssignmentAdd/AssignmentDelete
  rows on fixture B/ (item 1973631). `[OBSERVED E-O]`

## Appendix: independent validation (main session)

- Part 1/2 #11 (R/RW 410 vs FC SC on folder role change): CONFIRMED in logs/E31-results.jsonl steps 2,4,6,7 (incl. empty folder).
- Part 1 #14 (410 Location == request URL): CONFIRMED in logs/E08.jsonl.
- Part 1 #16 (inheritedFrom {}): CONFIRMED, 56 occurrences of `"inheritedFrom": {}` in E05 logs.
- Part 4 P29: was OVERGENERALISED; re-tested as E34 (n=3: f9, f19, folder site; inheriting child not re-sent; crawler 410) — CONFIRMED in logs/E34-results.jsonl, text replaced. Original note: — the level was assigned on one item only (f9); evidence shows f9+SC, nothing about multiple items. Downgrade to "the item(s) carrying the level" (n=1) unless re-tested with ≥2 items.
- Part 4 P49 (move inheriting file into unique folder: no SC): CONFIRMED in perm-summary.txt (no +SC on any cursor).
- Part 5 P15 (nested: only INNER group reported in /groups/delta): CONFIRMED — perm-results P15 lG@10s has only research-delta-sec1 members@delta [u4]; outer group absent; later polls empty. Note: u4 effective perms on f4 stayed "0" (same anomaly as #36), so nested access for a NEWLY added member is unproven; P14's "nested expansion works" rests on pre-existing members.
- Part 5 P26/P27 (site collection admin invisible in delta): CONFIRMED — perm-summary shows only spc Update(UserId), no delta cursor rows.
- Part 8 P14 (SharePoint expands nested Entra groups): CONFIRMED for PRE-EXISTING members only — sec-outer = {sec1, u2}, sec1 = {u1} since creation (TENANT_CHANGES row 16); after the grant u1 (via inner) and u2 got Read 138612833. A member ADDED later (u4 in P15) stayed 0 — same anomaly as #36.
- Part 9 webhooks: CONFIRMED by joining logs/E30-actions.jsonl with logs/webhook.jsonl — content edit A hits all 5 subs (+32 s); B,C,E,G,H,I,J,K,L,M hit only w2+w3 (security, both FC and R) at +32..35 s; D (revoke) and F/N (Entra group add/remove) got no notification on any sub.
- Part 6 E25 "403" explained as NoAccess lock window (P46) — plausible, not re-checked.
- Part 11 E35 guest shape: CONFIRMED in logs/E35-results.jsonl — pre: grantedToV2 {siteUser only}, legacy grantedTo.user.id = "30" (SP site-user id); post: grantedToV2 {user (id `<guid>` Entra oid), siteUser}.
- Part 12 E-A: CONFIRMED in logs/EA-results.jsonl (labsel fullcontrol: P08/P10 folder+SC; crawler 410; after PATCH to read, labsel 410 on P08).
- Part 12 E-B: CONFIRMED in logs/EB-results.jsonl (T0 token 410; parent folder cursor 410; 1 page/54 rows/588 ms; shared 27 == unique 27). CAVEAT: the drive is a small lab drive where half the items have unique scopes — the 27/27 match is n=54 and should be re-checked on a large realistic library before relying on it for sizing. "Inheriting items need no read (ACL = nearest shared ancestor)" is an INFERENCE, not observed.
- Part 12 E-C: CONFIRMED in logs/EC-results.jsonl (Graph-only apps 401 on _api; sprest 200; ChangeType 11 with ItemId 55, SharedWithUsers/SharedByUser null).
- Part 12 E-D/E-E: CONFIRMED in logs/EDE-results.jsonl (C1/C5-C8 410 for folder, web grant/revoke, library grant; C4 ROOT only; C0/C2/C3 empty; file grant +SC under sharingchanges combos). Main-session caveat added: ROOT-only is also what library-settings changes return (E23), so the C4 doorbell is not permission-specific.
