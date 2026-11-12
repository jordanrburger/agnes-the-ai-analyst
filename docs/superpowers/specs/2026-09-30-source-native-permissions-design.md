# Source-native permissions — design

Status: draft for review · 2026-09-30
Decisions: [`docs/superpowers/maps/source-permissions/map.md`](../maps/source-permissions/map.md) (21 resolved tickets — this spec links them, it does not restate their reasoning)
Formal core: [`formal/source_permissions/`](../../../formal/source_permissions/README.md) (Lean: 16 theorems; TLA+: 6 configs)
Implementation: phase 1 (BigQuery) in PR #3150, which also carries the formal core and the BigQuery sandbox matrix; the mode rework of `../plans/2026-10-02-source-permissions-per-connection-and-table-mode.md` supersedes this spec on how the enforcement mode is chosen
Origin: TEAG-114 (a customer needs HR/audit users gated by BigQuery table- and row-level security)

## 1. Goal

For a source where the admin switches it on, Agnes gives every user **exactly what
the source would give that user** — at the source's finest grain (object, row,
column, masked value, document item) — on **every** Agnes surface and in **every**
artifact derived from source data. Agnes never widens access; it may only narrow it
(data packages, table access policies). When unsure, it denies and says why.

Protected party: users from each other ([05](../maps/source-permissions/issues/05-threat-model.md)).
Admins read source data with their own source rights ([20](../maps/source-permissions/issues/20-admin-semantics.md)).

Non-goals: authoring or writing back source permissions; recalling data already on
a user's disk; protecting content the author deliberately sends out of Agnes.

## 2. Enforcement modes

Chosen per connection at creation, no default ([04](../maps/source-permissions/issues/04-enforcement-mode-per-connection.md)):

| Mode | Who reads the source | Who decides | Offered when |
|---|---|---|---|
| `passthrough` | the end user's own delegated credential | the source | always |
| `mirror` | the connection's service identity | Agnes, from a mirrored ACL | the customer trusts the service identity for that source ([05 §5](../maps/source-permissions/issues/05-threat-model.md)) |
| `service` | the connection's service identity | Agnes RBAC only (today) | always; protected objects are flagged |

- In `mirror`, every object carrying row/column rules (BQ RLS / policy tags / data
  policies; Snowflake `POLICY_REFERENCES`; UC row filters / column masks / ABAC) is
  **served in passthrough automatically** — those rules cannot be mirrored
  faithfully and the service identity reads them silently filtered
  ([14](../maps/source-permissions/issues/14-mirror-fidelity.md)).
- In `service`, detected protection is shown permanently in admin and catalog
  ("protected in the source; Agnes serves it to everyone with access in Agnes") and
  audited. Detection runs at registration and on every rebuild.

Per-source support ([01](../maps/source-permissions/issues/01-permission-primitives-per-source.md), [10](../maps/source-permissions/issues/10-delegated-credential-flows.md)):

| Source | passthrough credential | mirror covers | finest grain |
|---|---|---|---|
| BigQuery | Google OAuth, `cloud-platform.read-only` only (least privilege); reads use `jobs.query` (`api_method="QUERY"`) — `jobs.insert` and byte-counting dry runs are unavailable under that scope, so the cost cap is enforced server-side with `maximumBytesBilled`; user needs `jobUser` on the billing project; results download over REST because the Storage Read API (`CreateReadSession`) refuses the read-only scope with `ACCESS_TOKEN_SCOPE_INSUFFICIENT` | dataset/table/view IAM, authorized views | cell + masked value |
| Snowflake | External OAuth (Entra/Okta) or Snowflake OAuth, role-scoped | object grants (default role only — under-share) | cell + masked value |
| Databricks UC | OAuth U2M (`sql` / `all-apis offline_access`) | privileges + account groups | cell + masked value |
| SharePoint / OneDrive | Graph delegated (`Sites.Read.All` / `Files.Read.All` / `Sites.Selected`) | item/folder/site permissions incl. broken inheritance; org/anyone links ignored (under-share); encrypted labels skipped | item |
| Keboola | none — admin assigns limited Storage tokens to Agnes groups/people ([09 §3](../maps/source-permissions/issues/09-identity-bridge-model.md)) | bucket permissions | bucket |
| MCP | per-user OAuth (exists today) | — | server-defined |

## 3. Architecture

Six units, each with one job. Everything new in app-state is Postgres-only (A3).

### 3.1 Data-access gateway ([16](../maps/source-permissions/issues/16-decision-point-interface.md))

The only code allowed to open a source connection, hold a source secret or token,
or read protected data. Surfaces ask it; they never receive a connection.

```
gateway.read(principal, request) -> Result(rows | None, masks, reasons[])
  principal := user | service_account (via admin grant) | composite (agent, viewer, delegation)
  request   := statement / object read / document fetch, plus the surface asking
```

Per call: (1) resolve the effective principal and its identity per source; (2)
authorize = source verdict ∩ Agnes grant ∩ Agnes policy (the Lean `authorize`);
(3) execute with the right identity and executor (§3.4); (4) apply mirror filters /
masks when the mode is `mirror`; (5) record provenance and audit; (6) return rows
plus structured reasons for anything withheld ([17 §3](../maps/source-permissions/issues/17-failure-and-freshness.md)).

A static CI guard (pattern of `tests/test_backend_split_guard.py`) fails any import
of a source client, `get_metadata_token`, `_reattach_remote_extensions`, the BQ
session pool, or a source secret outside the gateway package.

### 3.2 Identity bridge ([09](../maps/source-permissions/issues/09-identity-bridge-model.md), [08](../maps/source-permissions/issues/08-identity-bridge-research.md))

`principal_identities(user_id, system, tenant, immutable_id, display_key, verified_at, source)`
generalises `user_external_identities`. The principal comes from the source's own
token in passthrough (Google `sub`, Entra `(tid, oid)`, Snowflake `NAME`, Databricks
account id), or from the immutable Agnes sign-in id in mirror mode — never from
e-mail matching. `display_key` is what the source's ACLs and logs use (e-mail for
BigQuery, `NAME` for Snowflake); a divergence from the immutable id is alerted.

Mirror decisions use **transitive** directory groups (Entra `transitiveMemberOf`,
Google Cloud Identity transitive search) with no prefix filter, refreshed
periodically, stored separately from the login group sync that feeds Agnes RBAC.

### 3.3 Delegated credential store ([10](../maps/source-permissions/issues/10-delegated-credential-flows.md), [02](../maps/source-permissions/issues/02-existing-building-blocks.md))

Generalises `mcp_user_oauth_tokens` + `connectors/mcp/oauth_client.py`:
`source_user_credentials(user_id, connection_id, access_token_enc, refresh_token_enc,
scopes, expires_at, generation, status)`, Fernet-encrypted with `AGNES_VAULT_KEY`,
refresh under the existing lock + lease + cooldown pattern. Connect flow per source
(for Google, each flow names the scopes it needs; no incremental consent). A missing or dead credential means **deny + prompt
to reconnect** — never the service identity
([15 §2](../maps/source-permissions/issues/15-non-interactive-principals.md)).
Customer prerequisite documented per source (e.g. Google: mark the Agnes client
*Trusted* so session control does not kill scheduled runs).

### 3.4 Executors ([11](../maps/source-permissions/issues/11-execution-isolation.md))

- **Default: the source's own API under the principal's credential** — BigQuery jobs
  API, Snowflake SQL API, Databricks Statement Execution API, Graph. Isolated by
  construction; measured fastest (BQ p50 1.2 s). Per-user client cache keyed by
  (user, connection, credential generation).
- **When DuckDB processing is needed** (joins with server-local data, DuckDB dialect):
  a fresh `:memory:` DuckDB per request with the credential as its only secret,
  closed after the request.
- **Forbidden:** any user credential on the shared analytics connection, the DuckLake
  reader, the BQ session pool or the process-wide token cache — measured to leak
  another user's rows (8 of 8 HR rows returned to an analyst; 1/60 under load). The
  existing shared paths remain only for `service`-mode connections.

### 3.5 Mirror engine ([14](../maps/source-permissions/issues/14-mirror-fidelity.md), [17](../maps/source-permissions/issues/17-failure-and-freshness.md))

Generalises `connectors/sharepoint/acl_sync.py`: per connection, a scheduled job
reads object/item ACLs and expands principals transitively into
`mirrored_acl(connection_id, object_ref, principal_ref, level, synced_at)`.
Evaluated per request against the reader's identity and groups — not translated
into collections/grants (removes the collection explosion of #2355). Every sync
verifies the service identity's completeness (unfiltered vs extracted counts, or
proof of exemption) and refuses to mirror an object it cannot read fully.
Staleness: last known ACL with a warning up to a limit (default 24 h), then deny
until a sync succeeds (generalised `must_not`).

### 3.6 Provenance and derived artifacts ([13](../maps/source-permissions/issues/13-derived-artifact-labels.md))

Every artifact the gateway's results feed — chunks, embeddings, facts, digests,
summaries, chat messages, agent memory notes, session facets, query result caches —
stores `provenance = [(connection, object, columns?, row_identity?)]` (object always;
rows/columns where computable, else whole object — under-share only). Every read
re-checks the reader's **current** rights to all inputs; build-time labels are never
trusted (Lean `build_time_label_unsound`, TLA+ `SourceAccess__frozen_labels`).
Multi-source digests are shown only to readers of every input; others get an answer
assembled live from what they can see. Shared chats and reused agent memory show only
the parts the viewer may see. On switch-on, automatically derived content is
regenerated; hand-written content (corporate memory notes, uploads) is authored input.

### 3.7 Service accounts ([05 §3](../maps/source-permissions/issues/05-threat-model.md), [06](../maps/source-permissions/issues/06-formal-core-authorize-lean.md), [15](../maps/source-permissions/issues/15-non-interactive-principals.md))

A service account is a principal with its own source identity, created by an admin
and made available to users/groups (`service_account_grants`, a new `ResourceType`).
A run under it sees exactly what it sees (deliberate, admin-granted widening; Lean
`runAs_*`). Its outputs are viewable by the producer and by anyone allowed to use
that service account — no other release path (Lean `declassification_only_via_grant`).
Data apps / live artifacts in `shared`/owner mode on protected sources read only
through a service account; `viewer` mode uses the viewer's credential.

## 4. Local copies and distribution ([12](../maps/source-permissions/issues/12-local-copies-guarantee.md))

Nothing from a protected source is persisted off the server: no `agnes pull`
parquet, snapshot, `knowledge.duckdb` chunk or local result cache. The user's own
query result may be shown by the client (`agnes query --remote`, MCP). On switch-on,
the CLI deletes existing local copies on the next `pull`/`update` and records it.

## 5. Guarantees and their stated limits

Guaranteed (and modelled): no read under another user's credential; passthrough
decides on the live verdict; mirror serves a revoked user at most the staleness limit
after revocation; no silent service-identity fallback; derived artifacts re-checked
at read; outputs never exceed their producer.

Stated limits (documented, and pinned as `EXPECT: violation` where modelled):
- Claude Code transcripts uploaded by `agnes push` keep today's handling even when
  they contain protected results ([12 §4](../maps/source-permissions/issues/12-local-copies-guarantee.md); `SourceAccess__session_upload`).
- Delivery out of Agnes (Slack, e-mail) of a protected output is the author's audited
  export ([15 §4](../maps/source-permissions/issues/15-non-interactive-principals.md)).
- Data already on a disk before the CLI next runs.
- `service`-mode connections: flagged, not protected.

## 6. Refusals and audit ([17](../maps/source-permissions/issues/17-failure-and-freshness.md), [21](../maps/source-permissions/issues/21-audit-and-compliance.md))

Every withheld piece returns a structured reason (`credential_missing`,
`credential_expired` → reconnect link; `protected_in_source` + object/column →
agent retries with `EXCEPT`; `source_unavailable`; `mirror_stale`), shared by REST,
CLI (`cli/query_hints.py`) and MCP. Content is never revealed; the missing object's
name is.

Audit per read (new cataloged action, `log_safe`): Agnes user, source principal,
connection, object, statement hash, mode, credential kind (delegated / service
account / connection identity), the source's job id (BQ `jobId`, Snowflake
`QUERY_ID`, Databricks `statement_id`), agent / on-behalf-of context. Consent grants,
revocations and refresh failures are audited too.

## 7. Surfaces and rollout ([16](../maps/source-permissions/issues/16-decision-point-interface.md), [03](../maps/source-permissions/issues/03-read-surfaces-and-derived-artifacts.md))

A connection can be switched to `passthrough`/`mirror` only when **every** surface
that reads it goes through the gateway. Migration order:

1. Remote query (`/api/query`, v2 scan/sample/schema), MCP data tools, chat sandbox — TEAG-114.
2. Catalog, manifest, `agnes pull` / snapshots (protected ⇒ remote/server-only).
3. Knowledge search, digests, collections, SharePoint mirror onto the mirror engine.
4. Data apps, live artifacts, scheduled agents, delegation.

Independent fixes the map surfaced (03): digests gated by their own grant, unified
search ignoring audience tiers, collection creators keeping reach beyond the source
ACL — each becomes a gateway rule in phase 3.

## 8. Verification

- **Lean** (`formal/source_permissions/lean`): the authorization core; once the Python
  gateway exists, differential tests (Hypothesis) compare its `authorize` with the
  Lean spec on generated worlds.
- **TLA+** (`formal/source_permissions/SourceAccess.tla`): gateway dynamics; each action
  mapped to `file:function` when implemented; checked in CI (`formal-models.yml`).
- **E2E** (`tests/e2e/source_permissions/`, gated by `AGNES_E2E_BQ_SANDBOX_PROJECT`):
  the persona matrix of [`sandbox/bigquery/expected-matrix.json`](../maps/source-permissions/sandbox/bigquery/expected-matrix.json)
  through the gateway, the ticket-11 concurrency control with zero cross-persona rows,
  `SELECT *` → reason → `EXCEPT`, expired token ⇒ deny ([19](../maps/source-permissions/issues/19-test-harness.md)).
- Per-source prerequisites before switch-on: Snowflake and SharePoint sandboxes.

## 9. Not yet specified

Carried from the map: UX of denied/masked answers and a "request access" path;
cross-source joins under different identities; conversation leakage across shared
chats beyond §3.6; metrics/semantic layer as an inference channel; migration of
instances running shared-identity mode today; per-user cache performance at fleet
scale.
