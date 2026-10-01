# SharePoint document-level access and index freshness — design

Status: draft v4, 2026-09-30. Revised after two rounds of adversarial review (OpenAI gpt-6-astra, §11); all product decisions recorded in §0.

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
| D2 | **The Agnes `Admin` role grants no read access to SharePoint content.** An admin manages connections and sees operational data only. |
| D3 | The customer grants the consent needed to read permissions. |
| D4 | Change detection relies on **Graph webhooks**; a **safety reconcile runs every 3 h**. |
| D5 | Content whose permission data is **older than 3 h is hidden** (fail closed). |
| D6 | Group membership refreshes **every 3 h**. |
| D7 | Distributing SharePoint content to laptops (`agnes pull`) is **configurable** per instance. |
| D8 | The knowledge graph shows only what is derived from documents the caller can read. |
| D9 | Answers already given in past chats **stay** after a permission change. |
| D10 | A test SharePoint tenant with real, granular permissions exists. |
| D11 | Content reachable only through an organization or anyone link stays hidden in Agnes (as in SharePoint search). |
| D12 | The customer's instance has a public HTTPS URL, so the webhook fast path applies. An instance without one runs on the 3 h reconcile, and that is accepted. |
| D13 | A user who cannot read any document in a collection or folder does not learn it exists: no name, no count. |
| D14 | Digests and agent memories are served only to a caller who can read every source document. |
| D15 | Conditional Access is not modelled; that is a documented residual. A site-level access restriction is modelled as an extra condition, not by hiding the site (§3.4). |
| D16 | A run with no human identity reads no SharePoint content. A run authenticated with a user's PAT, scheduled or not, acts as that user. An agent PAT acts as the user who issued it, narrowed by the agent's scope. |
| D17 | An author may copy SharePoint content into a published artifact; the author is accountable. |
| D18 | SharePoint content is hidden during the cut-over backfill, announced in advance. |
| D19 | When a user continues an old chat after losing access, the earlier SharePoint-derived turns stay on screen but are not fed to the model again. |
| D20 | Consent is full-control `Sites.Selected` on the connected sites, if the test tenant proves it sufficient (§9); `Sites.FullControl.All` otherwise. |

## 1. Where the code is today (verified at `19d7b33d4`)

### Access

- **The access unit is the collection.** A mirrored scope is one collection. A broken-inheritance folder becomes a
  "zone" collection (`connectors/sharepoint/acl_sync.py`).
- **Admins see everything.** `accessible_collection_ids` returns `None` for an admin (`app/auth/access.py:900-929`).
- **Mirroring is opt-in.** Scope `access_mode` defaults to `manual`. Mirrored grants are unioned with manual ones.
- **Permission reading is app-only and partial:**
  - `/permissions` is read on scope and zone roots only, plus `/groups/{id}/transitiveMembers`.
  - Users are matched by email.
  - SharePoint site groups, sharing links, guests and users without an email are dropped.
- **Unique-permission files leak until the sweep.** They are excluded in mirrored scopes, but the crawler never
  checks permissions, so a file ingested before the daily 07:00 sweep sits in the parent collection until then.
- **ACL sync runs every 4 h**, and the interval is read once at scheduler start.
- **Several paths fail open:**
  - The switch is off or the scheduler is down.
  - A failed membership read keeps old members and counts as success.
- **Microsoft sign-in stores no Entra identity.** It resolves an email and provisions or matches the Agnes user by it
  (`app/auth/providers/microsoft.py:292-330`). No `tid`/`oid` is persisted.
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

### Freshness

- **Both automatic triggers are off by default:**
  - The scheduled crawl (`extraction.schedule: ""`).
  - The webhook receiver (`app/api/sharepoint_webhooks.py`). It exists and enqueues `corpus-extraction` with a 60 s
    debounce, but needs a manually minted secret and a public HTTPS URL.
- **The subscription does not signal permission changes.** It is `changeType: updated` on `/drives/{id}/root`
  without `includesecuritywebhooks`.
- **Changes are lost during a running crawl:**
  - The job idempotency key dedups against a `queued` **or `running`** job (`jobs_pg.py:185-186`). A notification
    that arrives mid-run folds into a run that may already be past that drive's delta.
  - A sharded site refuses a new trigger outright while its shards drain.
- **One EXTRACTION slot serves everything.** By default a single slot handles all connections and fact extraction,
  and fact extraction is chained inside the crawl job.
- **After ingest there is no delay.** A chunk is searchable at commit, with no index rebuild.

## 2. Principles

1. **SharePoint decides; Agnes can narrow, never widen.**
   - A SharePoint document is readable only when its SharePoint permissions admit the caller AND every Agnes-side
     restriction admits the caller (the collection grant if set, audience classes).
   - No Agnes role, grant, correction, digest, package or shared agent adds a reader.
2. **Unknown is hidden.** A document is hidden when any of these holds:
   - its binding to an ACL is unverified or older than 3 h;
   - its ACL set is partial or older than 3 h;
   - a principal kind is unmapped;
   - the caller's membership snapshot is older than 3 h;
   - the caller has no verified Entra identity.
3. **One predicate, applied before every cap.** Every surface that returns SharePoint-derived bytes, names, counts
   or embeddings filters through the same SQL predicate, and does so **before** any candidate limit, count or
   ranking step.
4. **Provenance is by document, forever.** SharePoint origin is recorded on the file and never inferred from the
   collection it sits in.
5. **Webhooks are the fast path; the reconcile is the guarantee.** A lost notification costs at most one reconcile
   interval.

## 3. Permission model

### 3.1 Identity

- **Persist the identity at Microsoft sign-in.** The callback stores the ID token's `tid` and `oid` in
  `user_external_identities (user_id, provider, tenant_id, object_id, verified_at)`, a Postgres-only new table.
  - A guest is keyed by their identity **in the resource tenant**, not their home tenant.
  - `(provider, tenant_id, object_id)` is unique: one Entra identity maps to exactly one Agnes user.
  - A sign-in whose `oid` differs from the one already bound to the matched email is refused. Such a case is an
    email reused or reassigned in Entra.
  - Relinking is an audited admin action, and it drops the user's snapshots.
  - Email-based account merging never carries a binding across.
  - Email stays the login key. It is not an authorization key for SharePoint.
- **Users without a verified identity see no SharePoint content.** That covers a user who never signed in with
  Microsoft, and a PAT whose owner has no binding.
- **Delegation carries the human caller.** A delegated agent call, PAT or session evaluates SharePoint access as the
  **original human caller**. Agent scope is an extra restriction.
- **Unattended runs (D16).** SharePoint access follows the credential, not whether the run is scheduled:
  - A run authenticated with a user's PAT, scheduled or not, acts as **that user**. Their identity, snapshots and
    the predicate apply exactly as for an interactive call. When the PAT is revoked or expires, so does the access.
  - An agent PAT counts as a credential of the user who issued it. It acts as that user, further narrowed by the
    agent's scope (`AgentPrincipal`).
  - An interactive call to a shared agent still acts as the **caller**, never the agent's owner.
  - A run with no human credential sees **no SharePoint content**. That covers a system job, or an agent triggered
    without a user's PAT. Its owner's identity is never borrowed.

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

- **Sharing links are not grants.**
  - An organization link or an anyone link is a capability: it works only for whoever holds and redeems the URL.
    SharePoint search does not surface a document to a user just because such a link exists.
  - So these links grant **nobody** in Agnes (D11).
  - A specific-people link grants the people it names. Graph reports them as `grantedToIdentitiesV2`, and they become
    `entra_user` principals.
- **Limited Access grants nothing.** It is a traversal right, not read.
- **Only roles that allow opening the content count as read.** Read, write, owner and custom levels that include
  Open Items all qualify.
- **Unmapped means partial.** A principal we cannot map, or a role we cannot interpret, marks the ACL set `partial`,
  and a partial set is hidden (§2.2).

### 3.3 ACL sets and bindings

Most documents inherit their permissions, so each document points at its **ACL root**: the nearest ancestor-or-self
with unique role assignments.

New Postgres-only tables:

- **`corpus_files.sp_origin`** — `non_sharepoint | sharepoint_pending | sharepoint_bound`.
  - This is the immutable source classification (principle §2.4). It is set at ingest from the source, never from
    the collection.
  - Both SharePoint states always go through the SharePoint gate, so a pending, unbound or binding-deleted file is
    **hidden**, never downgraded to the collection rule.
  - Classification of existing files, including files moved out of their source collection and ambiguous legacy
    rows, completes **before** SharePoint reads are enabled (§7). An ambiguous row is classified
    `sharepoint_pending`.
- **`sp_drives`** — PK `(connection_id, drive_id)`. Columns:
  - `delta_cursor`, `delta_synced_at`, `delta_status`;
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
2. its drive's `delta_status = ok` and `delta_synced_at` is within 3 h;
3. its site policy row is `ok`, fresh, and not restricted (§3.4).

`delta_synced_at` is renewed **only** by a delta walk that:

- reached the end of the change feed with every page's effects committed;
- ran with all three sharing preferences.

An interrupted walk, a `410 Gone` resync still in progress, or a walk that left any subtree `unverified` does not
renew it.

**Fencing:**

- Every `sp-delta` or `sp-acl-refresh` run takes `lease_epoch += 1` on its drive when it acquires the lease.
- Every write it publishes (bindings, ACL set versions, the cursor, `delta_synced_at`) is conditioned on
  `lease_epoch = <its epoch>` and on the `binding_version` it read. A worker whose lease expired, or whose view is
  outdated, fails its writes and exits.
- An ACL refresh that races a move therefore cannot re-verify a subtree the move invalidated.

**Invalidation:**

- A delta page reporting `sharedChanged`, a move, or an inheritance change sets the affected subtree's bindings to
  `unverified` and bumps `binding_version`, in the same transaction as the page's other effects.
- The subtree is enumerated by `delta` on that folder, or by `children` paging, and re-bound.
- A `410 Gone` marks the whole drive stale: it is hidden once 3 h have passed since the last successful walk, and a
  full re-enumeration runs.

**Ingest:** a file's chunks and its binding are written in one transaction, conditioned on the drive's
`binding_version`. A mismatch leaves the file `unverified`.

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
- If the policy state cannot be read or is stale, the site's files are hidden. That is the fail-closed fallback,
  not the normal case.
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

- **Built from complete enumerations only.** A paginated read that fails midway keeps the previous snapshot and marks
  it `failed`. Membership is replaced **atomically** and never merged. That is how revocations are applied.
- **Kinds:**
  - A per-user Entra snapshot: `/users/{oid}/transitiveMemberOf`, `/users/{oid}/ownedObjects`, and `accountEnabled`.
  - A per-site SharePoint group snapshot.
- **An empty result is a valid snapshot.** Snapshots are stored as `(subject, generation, status, completed_at)` plus
  their members.
- **Derived freshness is the minimum of its inputs.** A site-group membership resolved through an Entra group is as
  fresh as the older of the two snapshots.
- **Disabled means nothing.** An account with `accountEnabled = false` has no principals.
- **A stale snapshot means no SharePoint content.** A caller whose effective snapshot is older than 3 h sees nothing,
  with no direct-grant fallback. This is D5 applied consistently.

### 3.6 The read predicate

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
  - any input snapshot is `failed`;
  - any input snapshot is older than `:max_age`.
- **`:max_age` is clamped to ≤ 3 h (D5).**
- `can_read_file(user, file)` is defined by `sp_origin`:
  - **`sharepoint_bound` or `sharepoint_pending`:** the file is in `readable_sp_files` AND the collection-grant rule
    (only if an admin restricted the collection) AND the audience class.
  - **`non_sharepoint`:** today's rule, unchanged.
- **The per-request cache TTL never exceeds the earliest expiry among its inputs.** Any change invalidates it through
  the coordination pub/sub, so every replica drops it.
- **Admins get no bypass for SharePoint-bound files (D2).** The `None` short-circuit applies to unbound content only.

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
| Knowledge search, REST and MCP (`src/ingest/retrieval.py`, `knowledge_search.py`) | The predicate is applied inside **both** the body and the filename candidate queries, and in every count and embedding fetch, before any cap. |
| Collection list, file list, preview, raw file (`collections.py`) | Per-file predicate, which also hides names and paths. Collections follow §3.7. |
| Chat document links (`app/chat/document_links.py`) | Per-file predicate. |
| Fact graph (`graph_pg.py`) | Claims are filtered by `corpus_file_id`. Everything shown is **projected from readable claims only**: node labels, attribute values, edge evidence and counts. One readable claim does not unlock a subject's other claims. |
| Aliases | `node_alias_sources` gains `corpus_file_id`. An alias is visible only through a readable file source. When a file is replaced or deleted, its rows are removed in the same transaction as its claims, and an alias left with no source is deleted. A legacy row whose collection-level source cannot be attributed to a file is hidden, even after the file moves. Legacy rows (collection-only) for SharePoint collections are hidden until re-extraction backfills them. |
| Graph corrections | A "revealed" correction never widens SharePoint-bound claims. |
| Maintained digests (`src/knowledge_digests.py`) | Each digest version keeps an immutable **dependency manifest** of `(corpus_file_id, content sha256)` for every file included. A version is served only to a caller who can read **every** dependency at use time; otherwise the route returns 404. Regeneration never feeds the previous output forward across a dependency that has been removed. When the source set shrinks, the digest is rebuilt from scratch. D7 applies for laptops (D14). |
| Agent memory notebooks | A memory stores the same kind of dependency manifest and enters a new turn only if the caller can read every dependency (D14). |
| Past chat transcripts | Kept and displayed, per D9. Continuing an old conversation re-feeds earlier turns into the model: turns whose tool results came from SharePoint-bound files are dropped from the model context when the caller can no longer read those files (D19). |
| Chat agent, shared agents, delegation (`src/agent_scope_intersection.py`) | The SharePoint predicate always uses the **human caller's** principals, never the agent owner's (§3.1). |
| `agnes pull` packages (`sync.py`, `knowledge_packaging.py`) | With `sharepoint.laptop_distribution=false` (the default): SharePoint-bound content, digests and embeddings are excluded, and every earlier package URL returns 403. With `true`: a per-user package carries a manifest of `(corpus_file_id, content sha256, binding_version, ACL set version)` plus the user's snapshot versions, the audience class and the collection grants. At **download time**, the manifest is re-checked against the predicate, and any mismatch rebuilds the package. The D7 residual is that an existing offline copy stays on disk until the next pull removes it, which the client test suite must prove. |
| Admin UI and APIs (`admin_sharepoint.py`, coverage, health, ingest runs) | Operational data only: counts, errors, ACL-set and drive status. No names, paths, text, claims or quotes the admin cannot read. |
| Logs, audit, telemetry | No document text or names beyond what the acting user can read. |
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
| Item permissions changed | the same subscription created with `Prefer: includesecuritywebhooks`; `delta` with `deltashowsharingchanges`, `deltashowremovedasdeleted` and `deltatraversepermissiongaps`, which marks items `@microsoft.graph.sharedChanged` | minutes |
| Entra membership or account status | 3 h snapshot; a group-members change notification triggers an early refresh where subscribed | ≤ 3 h |
| SharePoint group membership, site access policy | 3 h snapshot | ≤ 3 h |
| Anything missed | 3 h reconcile: delta catch-up per drive and a refresh of every ACL set | ≤ 3 h |

`hierarchicalsharing` only marks which items carry their own sharing. It does not return the ACLs themselves, so
every marked root still needs its `/permissions` read.

### 5.2 Meeting a 3 h deadline without routinely hiding content

- **Refresh early.** Every drive, ACL set and snapshot has a deadline of `fetched_at + 3 h`. Refresh is scheduled at
  `fetched_at + 2 h`, with jitter. The hide threshold is therefore reached only when refresh has failed for about an
  hour.
- **Configuration is clamped.**
  - Max age ≤ 3 h (D5).
  - Refresh interval + maximum jitter < max age.
  - The server-config panel refuses anything else.
- **What the 3 h bound means.** It is a bound on **hiding**, not on processing: stale data is hidden by the
  deadline; a change is not necessarily processed within 3 h.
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

### 5.3 Job model (no lost notifications)

- **The generic job dedup is not changed.** Freshness is tracked per drive in `sp_drives`, and the job queue is only
  a wake-up mechanism:
  - A webhook, reconcile or manual trigger does `requested_gen += 1` and enqueues an `sp-delta` job for the drive.
    The existing queued/running dedup may fold it into a live job; that is fine, because the counter carries the
    request.
  - An `sp-delta` job takes the drive lease (`lease_epoch += 1`) and **loops**:
    1. Read `target = requested_gen`.
    2. Process delta to the end.
    3. Commit `completed_gen = target` together with the cursor, fenced on its epoch.
    4. Re-read `requested_gen`. While `requested_gen > completed_gen`, repeat. Otherwise release the lease and exit.

    A request that arrives mid-run is picked up by the same job. Nothing is enqueued behind a running job.
  - **Recovery dispatcher.** A light scheduler row runs **every 5 minutes** and enqueues `sp-delta` for every drive
    with `requested_gen > completed_gen` and no live lease. A crash, or a request raced against lease release, is
    recovered within minutes, not at the 3 h reconcile.
- **The cursor advances only after effects commit** (§3.3).
- **Separate job kinds:**
  - `sp-delta` per drive;
  - `sp-acl-refresh` per ACL set, in batches;
  - `sp-membership-refresh` per user batch and per site;
  - fact extraction as its own job, never chained in the crawl.
- **The webhook fast path** is `sp-delta` on that drive only:
  - no shard planner;
  - failed-item backlog replay moves to the reconcile run.
- **EXTRACTION lane slot count becomes a runtime setting.** The throughput cap is the per-tenant rate limiter, not
  the slot count.

### 5.4 Webhook preconditions and on-prem parity

- **Setup is part of connecting a source.** Minting the secret (vault: `sharepoint/<connection_id>/webhook_secret`)
  and creating the subscriptions with `includesecuritywebhooks` happen when the source is connected.
- **An instance Microsoft cannot reach** runs on the reconcile alone. Its freshness is then **≤ 3 h, not minutes**.
  This is accepted (D12), is shown on the connection page, and is recorded in
  `docs/on-prem-deployment.md` together with an Appendix A row for Microsoft Graph and SharePoint REST.

### 5.5 Revocation latency

| Change | Typical | Worst case, before hiding |
|---|---|---|
| Item permission removed | minutes | 3 h |
| Removed from an Entra group or SharePoint group; account disabled | ≤ 2 h | 3 h |
| Site access policy turned on | ≤ 2 h | 3 h |
| Graph unreachable, or consent revoked | — | hidden at 3 h |
| Offline laptop copy (distribution on) | next pull | never, for the file on disk |

## 6. Consent and authentication

- **Microsoft Graph, app-only:**
  - `Sites.FullControl.All`, which Microsoft's delta documentation names for processing permissions. Full-control
    `Sites.Selected` is an alternative, to be proven on the test tenant (§9).
  - `GroupMember.Read.All` and `User.Read.All`, for transitive membership, ownership and `accountEnabled`.
- **SharePoint REST, app-only**, for site-group membership and the site access policy:
  - A separate token audience (`https://<tenant>.sharepoint.com`).
  - Requires **certificate** authentication; the connector already supports certificate credentials.
  - Graph consent alone does not cover it.
- **Graph's `sharePointGroup` resource is not usable here.** It covers SharePoint Embedded containers, not
  classic-site groups.

## 7. Configuration and migration

### Runtime settings

All are keys in `instance.yaml`, edited in `/admin/server-config`, with no new environment variables:

| Key | Default | Rule |
|---|---|---|
| `sharepoint.acl_max_age_hours` | 3 | |
| `sharepoint.refresh_interval_hours` | 2 | must be less than max age |
| `sharepoint.reconcile_interval_hours` | 3 | |
| `sharepoint.laptop_distribution` | false | |
| `sharepoint.tenant_rate_limit_rps` | — | |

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
   - Bindings are keyed by `(drive_id, item_id)`, taken from `source_stable_id` and the scope's drive.
   - A file moved out of its source collection keeps its binding.
   - **Until a file is bound, it is hidden.** Admins are told content will disappear until the backfill completes
     (D18).
3. **Two-release rollout.** Old code cannot be told to refuse reads, so the cut-over is split into two releases:
   1. **Release A (deny gate).** It ships `corpus_files.sp_origin` and the classification backfill. It denies
      SharePoint-origin content on every read surface, to admins too, while a gate flag `sharepoint.read_gate` is
      `closed`. It is deployed to every replica and worker before anything else changes.
   2. **Release B (predicate).** It ships the tables, backfill and predicate. The gate opens only when the schema is
      at head, the classification backfill is complete, and every live process reports release ≥ B.

   Old per-collection packages and digest URLs are revoked when Release A deploys. A rollback below Release A is
   refused by a schema-level marker that older code checks at startup.
4. **Cleanup.**
   - Delete only group memberships and grants the SharePoint sync itself wrote (`source`-tagged).
   - Never delete `entra:<oid>` groups shared with sign-in group sync.
   - Zones are retired in phase 3.

## 8. Verification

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
  packages.
- **Timing and failure cases:**
  - grant and revoke;
  - a move across ACL roots;
  - inheritance broken and restored;
  - a webhook lost;
  - a worker crash mid-delta;
  - an expired snapshot;
  - consent revoked;
  - a `410 Gone` resync.
- **Scale benchmark** on a copy of the ~443k-file library:
  - R;
  - the initial load time;
  - daily call volume;
  - throttling;
  - retrieval latency with the predicate for users with high and low selectivity.
- `scripts/leak_matrix.py` is extended.

## 9. To verify before build

- Full-control `Sites.Selected` as a substitute for `Sites.FullControl.All` for delta sharing preferences,
  `/permissions` and security webhooks.
- `includesecuritywebhooks` firing for specific-people link grants and for role changes on a site group.
- The shape of `grantedToV2.siteGroup`, `siteUser`, Everyone, Everyone-except-external and owner-only claims in
  app-only `/permissions`.
- An app-only readable signal for restricted site access (on/off and its allowed groups) and restricted content
  discovery. If it is not readable, a site that uses either policy stays hidden (the D15 fallback), and the owner is
  told.
- The size of R, and the throttling behaviour, at 443k files.

## 10. Decisions

All product decisions are recorded in §0 (D1–D20). There are no open product questions. The remaining unknowns are
technical and are listed in §9. They are settled on the test tenant before the build plan is final, and if one
fails, the dependent decision (D15, D20) comes back to the product owner.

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
| H1 | **Where the verified identity (§3.1) is stored, and whether the `microsoft` provider binds too** | **Settled fact:** users sign in through the `sso` provider with their Entra account, not through the `microsoft` provider. So `sso` is the sign-in that must produce the verified identity, and §3.1's "at Microsoft sign-in" should read "at Entra sign-in (`sso`)". `user_external_identities` already exists (migration `0079_sso_login`, PK `user_id`). `sso` already writes `(tid, oid)` there and refuses a changed `oid` (`app/auth/providers/sso.py:309-420`). §3.1 proposes a new table under the same name with a different shape. The `microsoft` provider writes no identity. | (a) Reuse the existing table that `sso` already fills, and change §3.1 to match it; the `microsoft` provider doesn't bind, so its users see no SharePoint content. (b) As (a), and also extend the table and the `microsoft` provider so they bind, for instances that use that provider. (c) A new, renamed table per §3.1, with the `sso` rows migrated into it. | spec owner (product owner for (b)) |
| H2 | **SharePoint-derived answers in Slack channel threads (and linked Telegram groups)** | **Direction decided (product owner, 2026-10-01): the asker decides.** Posting into a channel is treated as if the asker wrote the message, with what they know, like D17 for artifacts. A channel @mention gets a public reply in the thread, on a session owned by the person who mentioned Agnes (`services/slack_bot/events.py:452-456`). The building blocks exist: an ephemeral message only the asker sees (`sender.send_ephemeral_to_user`), Block Kit buttons, and the `/agnes` "Share to channel" flow, which keeps the answer server-side under a token until the asker clicks Share (`blocks.share_to_channel_blocks`, `interactivity._on_share`). Proposed flow: when a turn used SharePoint-bound content, hold the answer and show the asker an ephemeral prompt: **Post as is** / **Post redacted (best effort)** / **Keep private** (delivered by DM). | Still open: (1) **Channels bound to an agent** run as the agent's **owner**, not the asker, and any member can continue such a thread (`events.py:569`, the service-thread branch). The asker would be publishing someone else's access, so either these turns run as the asker (§3.1 already says a shared agent acts as the caller), or they always take "Keep private". (2) **"Redacted (best effort)"** means an LLM rewrite without SharePoint-derived facts and quotes. It can't be guaranteed, so the button label must say so. Alternatively, offer only post or keep private. (3) **Detecting SharePoint content in a turn** relies on the turn's tool results carrying `sp_origin` for their files. ~ inferred: today's sources fence (`app/chat/sources.py`) carries document refs, but not origin. (4) **Streaming is lost:** a held answer is posted once, at the end. (5) Telegram groups need the same treatment. | product owner (1, 2); engineering (3–5) |
| H3 | **Corporate memory, including next-action mining** | Mined items are titled with SharePoint filenames (`app/worker/kinds_next_action_mining.py:195-212`). An approved item with a NULL audience reaches everyone (`src/repositories/knowledge_pg.py:343`). Session-verified memories carry no document provenance. D14 covers digests and agent memories, not corporate memory. | (a) Extend D14: a dependency manifest, served only to a reader of every source. (b) Exclude SharePoint-derived sources from corporate memory. (c) Rely on the admin approval step as the control. | product owner |
| H4 | **How far D2 reaches into admin views** | **Decided (product owner, 2026-10-01): best effort.** An admin may *see* SharePoint content incidentally, in transcripts, session facets and debug views (`app/api/admin_chat.py:298`, `admin_sessions.py:546`, `admin_user_sessions.py:217`, `src/session_analysis/prompt.py:72-102`, `admin_extraction.py:2657-2690`). That is a documented residual, with no redaction. An admin must not *actively receive* SharePoint content from the graph, search or retrieval: on those surfaces D2 holds in full (no admin bypass, §3.6). | Nothing left to decide. Engineering: state the residual in the admin docs, and drop the admin-view rows from §4. H5 (export) stays open, because an export actively sends content out. | — |
| H5 | **Conversation export and span content export** | When `observability.content_export` allows it, tool outputs and raw extraction prompts (document text) leave the instance (`src/conversation_export.py:217-227`, `src/observability/llm_tracing.py:263-271`, `connectors/sharepoint/facts_extraction.py:2779`). "Pseudonymized" scrubs PII, not access-controlled content. | (a) Never export SharePoint-bound content, whatever the setting. (b) Leave it to the admin's `content_export` choice as a documented residual. | product owner |
| H6 | **SharePoint spreadsheets that become catalog tables** | A tabular file becomes a `source_type='collection'` table (`src/ingest/tabular.py:161`). Data-package or stack membership can then expose it without collection access (`src/rbac.py:206-211`), through `/api/query` and `agnes pull`. | (a) The table is readable only by readers of the source file, whatever packages say; its parquet follows D7. (b) Don't turn SharePoint-bound spreadsheets into tables at all. | product owner |
| H7 | **Fix the live leaks now on the current model, or wait for this design** | **Decided (product owner, 2026-10-01): the leaks must be plugged as part of this design**, not left as residuals or follow-ups. Each one becomes a §4 row with its own leak test (§8): Library facet labels and typeahead over all aliases (`graph_pg.py:3950`, `:3982`, `:4139`); a shared agent's `auto` memory loaded into every later session (`app/chat/agent_profile.py:1122-1150`); `knowledge_search` and the `knowledge.duckdb` download ignoring audience tiers (`app/api/knowledge_search.py:292`, `:458`); spreadsheet tables via packages (H6). The fail-open paths of the current ACL sync are removed together with the sync itself, which the new model replaces: transport and DB errors skipping the staleness check (`graph_client.py:306-319`), sweep truncation overwriting exclusions (`acl_sync.py:1395`), and memberships it can't revoke (`user_group_members_pg.py:218-236`). | Engineering: add the missing §4 rows, and decide whether any leak ships ahead of the main release as its own PR. | — |
| H8 | **One identity, mirror and digest model across this spec and PR #3150 (`zs/source-permissions-map`)** | **State of #3150 (checked 2026-10-01):** it is a draft, "phase 1 of source-native permissions" (TEAG-114): 71 commits, about 16k lines, 209 files, last pushed 2026-10-01. All 12 tasks of its phase-1 plan have commits, and it is in whole-branch review. Two CI checks fail (Swift app build, frontend gates). **Its *implementation* is BigQuery-only:** the user's own Google credential, per-user credential storage, and `/api/query` / v2 / pull. **Its *design* is general:** `docs/superpowers/specs/2026-09-30-source-native-permissions-design.md` covers BigQuery, Snowflake, Databricks, **SharePoint**, Keboola and MCP, in three modes per connection: `passthrough`, `mirror`, `service`. It overlaps this spec directly: (1) **identity:** `principal_identities(user_id, system, tenant, immutable_id, display_key, verified_at, source)` *generalises* `user_external_identities`, never by email (compare H1); (2) **mirror engine:** it generalises `acl_sync.py` into `mirrored_acl(connection_id, object_ref, principal_ref, level, synced_at)`, evaluated per request (compare §3.3–3.6 here); (3) **derived content:** provenance on chunks, facts, digests, memories and facets, re-checked against the reader's current rights (compare D14); (4) **staleness:** 24 h default, then deny, against D5's 3 h here; (5) **rollout:** SharePoint moves onto its mirror engine in *its* phase 3. Two specs now define the same SharePoint mirror. | (a) This spec is the SharePoint instance of #3150's mirror mode: adopt its `principal_identities` and provenance model, and keep the SharePoint-specific parts here (ACL sets, bindings, freshness, D1–D20). (b) This spec ships first, with its own tables, and #3150's phase 3 migrates them later. (c) A joint section, owned by both authors, that fixes identity, the mirror store and the staleness rule before either builds further. | the two spec owners (Petr, Zdeněk); product owner on the staleness conflict |

**To check on the customer instance, to know which leaks are live today** (read-only, by someone with access):

- whether any shared agent runs with `auto` memory;
- whether there are Slack channel bindings, approved next-action memory items, or digests over SharePoint collections;
- whether any `source_type='collection'` tables exist, and which packages expose them;
- whether `content_export` is enabled;
- whether `entra:*` groups hold `microsoft_sync`- or admin-written memberships.
