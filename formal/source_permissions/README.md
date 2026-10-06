# Source-native permissions (TLA+)

The authorization core for honouring source permissions (BigQuery, Snowflake,
Unity Catalog, SharePoint, …) at cell grain. Map and decisions:
`docs/superpowers/maps/source-permissions/map.md` (ticket 06). Operator and
user reference for what is built: [`docs/source-permissions.md`](../../docs/source-permissions.md).

Phase 1 implements BigQuery **passthrough**: every read runs under the
person's own Google credential, so the source verdict is BigQuery's own
(IAM, policy tags, masking, row access policies) and Agnes's grants and
policies can only narrow it. Mirror mode, derived-artifact labels and
service-account `runAs` remain requirements for later phases.

## Concurrency and time (`SourceAccess.tla`, TLA+)

Models the data-access gateway as decided in the map (ticket 07). Run with the
shared runner:

    formal/run_tlc.sh formal/source_permissions

The clean `SourceAccess.cfg` (passthrough, `SharedConn = FALSE`,
`AllowFallback = FALSE`) is the configuration BigQuery passthrough implements.
Action to code:

| Action | Code |
|---|---|
| `slot[u]` with `SharedConn = FALSE` | a per-request `UserBqAccess` client; `src/db.py::_reattach_remote_extensions` withholds the service ATTACH on read connections, and `tests/source_access/test_no_service_bq_transport_guard.py` fails a new service-identity BigQuery transport |
| `Arm(u)` | `connectors/bigquery/delegated.py::user_bq_access` (person resolved by `src/source_access/principal.py::resolve_passthrough_human`) |
| `Execute(u)` | `app/api/query.py::run_catalog_query` → `_passthrough_bq_or_none` → `_run_passthrough_select` → `connectors/bigquery/delegated.py::run_user_query_to_arrow` (`jobs.query`) |
| `Expire(u)` | `src/source_access/credentials.py::get_valid_access_token` (`invalid_grant` marks the credential expired and refuses `credential_expired`; no retry under the service identity, which is what `AllowFallback = FALSE` pins) |
| `Revoke(u)` | BigQuery itself: IAM, policy tags and row access policies are evaluated on every `jobs.query` |
| `Tick` / `Sync`, `Build` / `ReadArtifact`, `SessionUpload` / `ReadCorpus` | not built (mirror mode, derived-artifact labels; the session-upload limit is accepted) |

The live check of `NoCrossUser` on real BigQuery is
`tests/e2e/source_permissions/test_bigquery_passthrough_e2e.py` (60 mixed
requests from five personas on eight threads; runs only when
`AGNES_E2E_BQ_SANDBOX_PROJECT` names the provisioned sandbox project).

| Config | Verdict | What it pins |
|---|---|---|
| `SourceAccess.cfg` | clean | passthrough design: `NoCrossUser`, `BoundedStaleness` (live verdict only), `NoServiceFallback`, `LabelsCheckedAtRead`, `NoCorpusLeak` |
| `SourceAccess__mirror.cfg` | clean | mirror design: a revoked user is served at most `Limit` ticks after revocation (generalised `must_not`) |
| `SourceAccess__shared_conn.cfg` | `EXPECT: violation NoCrossUser` | rejected: one credential slot shared by concurrent requests — trace `Arm(a)`, `Arm(h)`, `Execute(a)`, the leak measured on the BigQuery sandbox (ticket 11) |
| `SourceAccess__fallback.cfg` | `EXPECT: violation NoServiceFallback` | rejected: falling back to the service identity when a user's token expired (ticket 15) |
| `SourceAccess__frozen_labels.cfg` | `EXPECT: violation LabelsCheckedAtRead` | rejected: trusting a derived artifact's build-time label (ticket 13) |
| `SourceAccess__session_upload.cfg` | `EXPECT: violation NoCorpusLeak` | **accepted limit**: uploaded Claude Code transcripts (ticket 12 §4) |

Mutation sanity (2026-09-30): removing the mirror staleness check, or letting
passthrough ignore the live verdict, both make the clean configs fail with
`BoundedStaleness`. The first draft had `BoundedStaleness` vacuous in
passthrough mode; the mutation run caught it.

## Delegated credential lifecycle (`CredentialLifecycle.tla`)

One person's Google credential across connect, disconnect, refresh, a token
that lapses mid-query and BigQuery's 401. The model notes below map each action to the
code.

| Config | Verdict | What it pins |
|---|---|---|
| `CredentialLifecycle.cfg` | clean | the code: a sequence-backed generation, and a 401 only forces the next refresh (`ReconnectSurvives`, `NoStaleToken`, `NoInheritedCooldown`, `HealthyNeverExpired`) |
| `CredentialLifecycle__gen_resets.cfg` | `EXPECT: violation ReconnectSurvives` | pre-fix: the generation restarted at 1 after disconnect + reconnect |
| `CredentialLifecycle__cooldown.cfg` | `EXPECT: violation NoInheritedCooldown` | pre-fix: the cooldown of the old credential refused the new one |
| `CredentialLifecycle__revoke_fails.cfg` | `EXPECT: violation NoStaleToken` | pre-fix, with a failed revoke: an in-flight refresh wrote the old grant's token over the new row |
| `CredentialLifecycle__lapse.cfg` | `EXPECT: violation HealthyNeverExpired` | pre-fix: a token that lapsed mid-query expired a healthy credential |

## Where a passthrough result goes (`SessionFlow.tla`)

A chat session in which the starter's delegated credential reads rows, and
the people who could drive or read that session: a co-drive participant, an
invitee, the shared agent's owner and its agent PAT, plus one `@delegate`
child: the child's agent owner reads the child while it is not private, and
the child's answer lands in the parent. The model notes below map each action to the
code.

| Config | Verdict | What it pins |
|---|---|---|
| `SessionFlow.cfg` | clean | the code: a session is claimed private before its first delegated read, a private session is the starter's alone, it delegates only to the starter's own agent into a private child, and a child reads only under a parent private to the same starter (`NoForeignRequester`, `NoResultLeak`) |
| `SessionFlow__codrive.cfg` | `EXPECT: violation NoForeignRequester` | pre-fix: a web co-drive participant's turn read under the starter's credential |
| `SessionFlow__owner_reads.cfg` | `EXPECT: violation NoResultLeak` | pre-fix: the agent owner or its agent PAT read a grantee's transcript |
| `SessionFlow__join_after_read.cfg` | `EXPECT: violation NoResultLeak` | pre-fix: someone invited after the read saw the rows in the shared transcript |
| `SessionFlow__delegation.cfg` | `EXPECT: violation NoResultLeak` | pre-fix: a private session delegated its rows to another person's agent, or a child on the starter's own agent read rows into a parent on someone else's agent |
| `SessionFlow__memory.cfg` | `EXPECT: violation NoResultLeak` | accepted limit: an agent memory note carries rows to the agent's next caller, private session or not |

## Stored results and local copies (`StoredResultsPull.tla`)

A materialized table built under the service account from one BigQuery base
table, the read-time stored-result gate, the manifest and `agnes pull` on one
laptop that also holds a snapshot of another source.

| Action | Code |
|---|---|
| `MatStart` | `app/api/sync.py::_run_materialized_pass` (no record is cleared any more), then `connectors/bigquery/extractor.py::materialize_query`: `assert_service_statement` refuses when the base reads as passthrough; a refused or failed run keeps the record |
| `MatPublish` | `extractor.py`: `lineage.before_publish` writes old ∪ new (`src/source_access/stored_results.py::MaterializedLineage`; a failed write aborts), then `atomic_publish_finalize`, both under the table's materialize lock. With no earlier record the union is no record (`_record_union(None, new) is None`): the old parquet's lineage is unknown, so it stays withheld until `MatRecord` |
| `MatRecord` | `lineage.after_publish` narrows the record to new (a failed write keeps old ∪ new: over-withholds) |
| `MatFail` | a BigQuery error, a timeout, an in-flight skip |
| `Served` | `stored_results.materialized_verdict`: gate inactive → serve; else serve iff the record names no passthrough base |
| `Pull` | server: `app/api/sync.py::_bigquery_passthrough_marks` and `_bigquery_stored_marks` mark `source_passthrough` only for a table whose copy holds passthrough data, a withheld one `stored_withheld`; an unreadable mode (`EnforcementUnresolvable`) or a failed table section answers 503 and the client reconciles nothing. Client: `cli/lib/pull.py::_remove_passthrough_local_copies` deletes the marked copies (a flat parquet by its manifest key, a snapshot by its source id, classified and acted on under one `snapshot_lock`), moves unattributed snapshots fetched since the previous move aside on a pull that sees a passthrough table after one that saw none (`bigquery_passthrough_seen` is re-armed by a pull that sees none; `bigquery_passthrough_swept_at` bounds the move) or whose passthrough set grew (not modelled); `cli/lib/pull_sync.py::_server_table_skip` neither fetches nor prunes a `stored_withheld` typed copy |
| `CreateX` | the analyst makes a `--from-query` snapshot of another source (Snowflake, Databricks, Keboola), never BigQuery |
| `RestoreX` | the analyst moves a quarantined snapshot back into `user/snapshots/`; it is older than the move, so it is not fresh |
| `CreateB` | the analyst makes an unattributed BigQuery snapshot while they see no passthrough table (service mode); refused while they do |

The fixed code is `ClearBeforeRun`, `FailClosedManifest`, `DeleteOnWithheld`
= `FALSE` and `RecordBeforePublish`, `Rearm`, `SweepFreshOnly` = `TRUE`; the
`EXPECT` configurations set the pre-fix opposite of each (`Rearm = FALSE` is
the earlier latch that never re-armed, `SweepFreshOnly = FALSE` a re-armed
move of every unattributed snapshot). `UserSeesPassthrough` is the
analyst's view, not a code switch.

| Invariant | Meaning |
|---|---|
| `StoredSafe` | the table is never served while its base reads as passthrough |
| `HealthyServed` | once the table has had a lineage record, a built table over a service-only base is always served; before the first record (the first run after deploy, or one whose narrowing write failed) it is withheld |
| `HealthyServedAlways` | the unconditional form, which the code does not give (the first-run window) |
| `NoSpuriousLocalDelete` | a pull never deletes the local copy of a table holding no passthrough data |
| `NoPurgeWithoutPassthrough` | unattributed snapshots are purged only when the analyst really sees passthrough |
| `NoRepeatPurge` | a snapshot moved back by hand is never moved again |
| `NoServiceSnapshotKept` | an unattributed BigQuery snapshot made in service mode does not survive the first pull that sees passthrough after one that saw none |
| `NoServiceSnapshotKeptAlways` | the unconditional form, which the code does not give: service mode on and off again between two pulls leaves the workspace nothing to see |

| Config | Verdict | What it pins |
|---|---|---|
| `StoredResultsPull.cfg` | clean | the code, for an analyst who sees no passthrough table: lineage written before publish, a typed failure instead of passthrough, a move re-armed by a pull without passthrough and bounded to snapshots fetched since the previous move, withheld is not deleted (`StoredSafe`, `HealthyServed`, `NoSpuriousLocalDelete`, `NoPurgeWithoutPassthrough`, `NoRepeatPurge`, `NoServiceSnapshotKept`). `HealthyServed` holds once the table has had a lineage record: with no earlier record the pre-publish write leaves none, as the code does |
| `StoredResultsPull__fixed_sees_pt.cfg` | clean | the same, for an analyst who sees a passthrough table |
| `StoredResultsPull__first_run.cfg` | `EXPECT: violation HealthyServedAlways` | the code: a table with no lineage record yet (its first run after deploy, or a run whose narrowing write failed) is withheld from its publish until the record is written or the next good run |
| `StoredResultsPull__healthy.cfg` | `EXPECT: violation HealthyServed` | pre-fix: the record was cleared before each run, so a service-only table was withheld while it ran and after a failure |
| `StoredResultsPull__spurious_delete.cfg` | `EXPECT: violation NoSpuriousLocalDelete` | pre-fix: an unreadable mode or a withheld stored result deleted a laptop copy holding no passthrough data |
| `StoredResultsPull__purge_no_pt.cfg` | `EXPECT: violation NoPurgeWithoutPassthrough` | pre-fix: an analyst who sees no passthrough table lost unattributed snapshots of other sources |
| `StoredResultsPull__repeat_purge.cfg` | `EXPECT: violation NoRepeatPurge` | pre-fix: the first-pull flag re-armed and moved every unattributed snapshot, so one moved back by hand was moved again |
| `StoredResultsPull__latched.cfg` | `EXPECT: violation NoServiceSnapshotKept` | pre-fix: the first-pull flag never re-armed, so a BigQuery snapshot made after a pull in service mode survived passthrough's return |
| `StoredResultsPull__toggle_between_pulls.cfg` | `EXPECT: violation NoServiceSnapshotKeptAlways` | accepted limit: service mode on and off again with no pull in between |

## Model notes

The `.tla` files and their `.cfg` configurations carry no comments; what each
model maps to in the code, and why each counterexample configuration exists, is
kept here. A configuration whose first line is `\* EXPECT: violation <Invariant>`
is checked by `formal/run_tlc.sh` to fail with exactly that invariant.

### `SessionFlow.tla`

```text
Where a passthrough result goes after the read. Person s starts a chat
session and BigQuery lets s read the rows; person p (a co-drive
participant, an invitee, or the owner of the shared agent) is denied
them.

Action -> code (files under app/ and src/)
  Drive(u)    a turn submitted by u. API drive by a non-starter:
              api/agent_sessions.py require_driving_session_principal
              marks the origin foreign_driver; a web co-drive turn
              (api/chat.py ws_join) does too: CoDriveEscalates. Once
              the session is private, require_session_principal answers
              404 to anyone but the starter: Private. The foreign_driver
              escalation is itself conditional on private_since IS NULL
              (chat_sessions_pg escalate_origin, unless_private), so a
              drive racing the first delegated read is refused
              session_private: Drive's guard is one atomic step.
  Join(u)     api/chat_copresence.py invite / join-ticket / ws_join.
              invite runs session_audience.mark_shared (origin shared,
              WHERE private_since IS NULL), refused on a private one.
  StartRead   connectors/bigquery/delegated.py user_bq_access ->
              session_audience.claim_private: one UPDATE ... RETURNING
              that needs an allowed origin and no other participant,
              and sets private_since once the token is in hand, before
              any job starts.
  FinishRead  run_user_query_to_arrow: the rows land in the transcript
              (after the claim is asserted again).
  ReadTranscript(v)  GET /api/v1/sessions/{id}, /artifacts, run-history
              summaries, the conversation corpus: OwnerReadsTranscript.
              A private session is the starter's alone.
  Remember / NextRun(v)  agent memory notebook, put into every later
              run of the agent: MemoryCarries. Not covered by Private;
              an accepted limit.

  Delegate(o) app/chat/manager.py handle_delegation: the turn hands a
              message written from the transcript to agent o's child
              session (delegated_from = this session). Under
              DelegationGuard a private session delegates only to the
              starter's own agent (session_audience.
              delegation_child_private) and the child is created
              private.
  ChildRead   a delegated read in the child: the claim also needs the
              parent private to the same starter, claiming an eligible
              parent in the same transaction (chat_sessions_pg
              claim_private).
  Answer      handle_delegation returns the child's answer to the
              parent, re-checked by delegated_answer_may_return.
  ReadChild(v) the child's transcript: its starter, or the agent owner
              o while the child is not private.
  ReadForeignParent  p owns the agent of a parent on someone else's
              agent (parentForeign) and reads it while it is not
              private: such a parent can never become private.

Private = FALSE, CoDriveEscalates = FALSE is the pre-fix code;
DelegationGuard = FALSE is the code before the delegation fix.
```

### `CredentialLifecycle.tla`

```text
Review model for PR #3150: the per-person delegated Google credential.

One person, one connection key. Each Connect yields a fresh Google
grant (a new refresh token). Requests read the row, then either use the
access token against BigQuery or refresh it at Google; both paths can
end in a compare-and-set on the generation they read.

Action -> code (post-fix; files under src/ unless noted)
  Connect      app/api/source_credentials.py store_source_credential ->
               repositories/source_user_credentials_pg.py upsert: a
               generation from source_user_credentials_generation_seq
               on INSERT and on CONFLICT (migration 0202).
  Disconnect   app/api/source_credentials.py
               disconnect_source_credential: get, delete, then revoke
               at Google, best effort (may fail).
  Read(r)      source_access/credentials.py get_valid_access_token:
               row, status, the per-process cooldown keyed (key, gen);
               a token is handed out only with handout_lifetime_s left.
  UseToken(r)  connectors/bigquery/delegated.py run_user_query_to_arrow;
               a 401 that survives renewal -> map_user_bigquery_error ->
               credentials.invalidate_access_token: expires_at = now
               WHERE generation = g AND status = 'active'.
  Refresh(r)   credentials._refresh (also reached from the client's
               refresh_handler via refreshed_access_token): google
               refresh; invalid_grant -> cooldown + mark_expired WHERE
               generation = g; success -> update_tokens WHERE
               status = 'active' AND generation = g.

  Lapse(r)     the access token a request holds runs out while the
               query is still running; the client's refresh_handler
               (bigquery.py _renewing_credentials) renews it and
               google-auth retries the same call.

GenResets = TRUE is the pre-fix code (server default 1, DELETE + INSERT).
GenResets = FALSE is the code: a sequence-backed generation.
ExpireOn401 = TRUE is the pre-fix code (any 401 marked the row expired).
ExpireOn401 = FALSE is the code: a 401 only forces the next refresh;
only invalid_grant from Google's token endpoint expires the row.
```

`ReconnectSurvives`:

```text
A credential stored by a later Connect is never marked expired by a
request that read an earlier one.
```

`NoStaleToken`:

```text
The stored access token always comes from the grant connected last.
```

`NoInheritedCooldown`:

```text
A fresh credential is never refused because of an older one's cooldown.
```

`HealthyNeverExpired`:

```text
A credential whose Google grant is still valid is never marked expired
(marking it forces the person through the consent flow again).
```

### `SourceAccess.tla`

```text
Source-native permissions: the concurrency and time properties of the
data-access gateway (map: docs/superpowers/maps/source-permissions,
ticket 07). Passthrough is implemented for BigQuery (Phase 1); mirror
mode, derived-artifact labels and session uploads are still design.

One protected source object. Each user issues reads (one in flight at a
time). The source's CURRENT verdict for u is allowed[u].

Variable / action  ->  code (BigQuery passthrough, Phase 1)
  slot[u]      identity whose credential u's read executes with. Code
               is the SharedConn = FALSE branch: a per-request
               UserBqAccess client; nothing user-scoped reaches the
               analytics connection, DuckLake reader, BigQuery DuckDB
               pool or process token cache. src/db.py
               _reattach_remote_extensions withholds the service
               ATTACH; tests/source_access/
               test_no_service_bq_transport_guard.py fails a new
               service-identity transport.
  Arm(u)       connectors/bigquery/delegated.py user_bq_access: resolve
               the person (principal.py resolve_passthrough_human),
               fetch u's own token, build a fresh client
  Execute(u)   app/api/query.py run_catalog_query ->
               _passthrough_bq_or_none, _run_passthrough_select ->
               bigquery.py run_user_query_to_arrow (jobs.query); the
               source decides for slot[u]. Mirror: Phase 3, not built
  Expire(u)    src/source_access/credentials.py get_valid_access_token:
               invalid_grant marks the row expired and refuses
               credential_expired. AllowFallback models the forbidden
               "run as the service identity instead" (ticket 15
               section 2); no code path retries as the service
  Revoke(u)    the source revokes u (IAM, policy tags, row access
               policies; BigQuery evaluates them on every jobs.query)
  Tick / Sync  time passes / an ACL sync succeeds (mirror mode only;
               not built)
  Build / ReadArtifact(v)  a derived artifact (digest, fact, chunk) is
               built, later read by v; FrozenLabels = the label taken
               at build time is trusted (rejected, ticket 13)
  SessionUpload(u) / ReadCorpus(v)  `agnes push` of a transcript that
               holds u's protected result, later read by v -- the
               accepted limit of ticket 12 section 4

Pre-design counterexample, measured on the BigQuery sandbox (ticket 11):
  1. Arm(analyst)  -- shared secret := analyst token
  2. Arm(hr)       -- shared secret := hr token
  3. Execute(analyst) -- analyst gets HR's 8 rows instead of 1
SourceAccess__shared_conn.cfg pins exactly this (NoCrossUser).
```

`NoCrossUser`:

```text
A read never executes under another user's credential (ticket 11).
```

`BoundedStaleness`:

```text
Passthrough serves only on the live verdict; mirror mode serves a revoked
user at most Limit ticks after the revocation (tickets 17, 04).
```

`NoServiceFallback`:

```text
An expired/missing delegated token never silently becomes the service
identity (ticket 15 section 2).
```

`LabelsCheckedAtRead`:

```text
A derived artifact is shown only to a reader the source allows NOW
(ticket 13; Lean build_time_label_unsound).
```

`NoCorpusLeak`:

```text
Uploaded session transcripts carry nobody else's protected results --
NOT guaranteed: accepted limit, ticket 12 section 4.
```
