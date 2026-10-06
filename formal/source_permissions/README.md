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
that lapses mid-query and BigQuery's 401. The header maps each action to the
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
the child's answer lands in the parent. The header maps each action to the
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
| `Pull` | server: `app/api/sync.py::_bigquery_passthrough_marks` and `_bigquery_stored_marks` mark `source_passthrough` only for a table whose copy holds passthrough data, a withheld one `stored_withheld`; an unreadable mode (`EnforcementUnresolvable`) or a failed table section answers 503 and the client reconciles nothing. Client: `cli/lib/pull.py::_remove_passthrough_local_copies` deletes the marked copies (a flat parquet by its manifest key, a snapshot by its source id, classified and acted on under one `snapshot_lock`), moves unattributed snapshots aside on the first pull that sees a passthrough table, and latches `bigquery_passthrough_seen`; `cli/lib/pull_sync.py::_server_table_skip` neither fetches nor prunes a `stored_withheld` typed copy |
| `CreateX` | the analyst makes a `--from-query` snapshot of another source (Snowflake, Databricks, Keboola), never BigQuery |

The fixed code is `ClearBeforeRun`, `FailClosedManifest`, `DeleteOnWithheld`
= `FALSE` and `RecordBeforePublish`, `SeenLatch` = `TRUE`; the `EXPECT`
configurations set the pre-fix opposite of each. `UserSeesPassthrough` is the
analyst's view, not a code switch.

| Invariant | Meaning |
|---|---|
| `StoredSafe` | the table is never served while its base reads as passthrough |
| `HealthyServed` | once the table has had a lineage record, a built table over a service-only base is always served; before the first record (the first run after deploy, or one whose narrowing write failed) it is withheld |
| `HealthyServedAlways` | the unconditional form, which the code does not give (the first-run window) |
| `NoSpuriousLocalDelete` | a pull never deletes the local copy of a table holding no passthrough data |
| `NoPurgeWithoutPassthrough` | unattributed snapshots are purged only when the analyst really sees passthrough |
| `NoRepeatPurge` | the one-off purge of unattributed snapshots happens at most once |

| Config | Verdict | What it pins |
|---|---|---|
| `StoredResultsPull.cfg` | clean | the code, for an analyst who sees no passthrough table: lineage written before publish, a typed failure instead of passthrough, a latched first-pull flag, withheld is not deleted (`StoredSafe`, `HealthyServed`, `NoSpuriousLocalDelete`, `NoPurgeWithoutPassthrough`, `NoRepeatPurge`). `HealthyServed` holds once the table has had a lineage record: with no earlier record the pre-publish write leaves none, as the code does |
| `StoredResultsPull__fixed_sees_pt.cfg` | clean | the same, for an analyst who sees a passthrough table |
| `StoredResultsPull__first_run.cfg` | `EXPECT: violation HealthyServedAlways` | the code: a table with no lineage record yet (its first run after deploy, or a run whose narrowing write failed) is withheld from its publish until the record is written or the next good run |
| `StoredResultsPull__healthy.cfg` | `EXPECT: violation HealthyServed` | pre-fix: the record was cleared before each run, so a service-only table was withheld while it ran and after a failure |
| `StoredResultsPull__spurious_delete.cfg` | `EXPECT: violation NoSpuriousLocalDelete` | pre-fix: an unreadable mode or a withheld stored result deleted a laptop copy holding no passthrough data |
| `StoredResultsPull__purge_no_pt.cfg` | `EXPECT: violation NoPurgeWithoutPassthrough` | pre-fix: an analyst who sees no passthrough table lost unattributed snapshots of other sources |
| `StoredResultsPull__repeat_purge.cfg` | `EXPECT: violation NoRepeatPurge` | pre-fix: the first-pull flag re-armed, so unattributed snapshots were purged again |
