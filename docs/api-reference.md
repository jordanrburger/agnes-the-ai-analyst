# API Reference

> Maintained alongside the code — CI checks that every public endpoint is listed here
> (`tests/test_api_docs_coverage.py`). For the always-current interactive reference, see
> Swagger UI at `/docs` and ReDoc at `/redoc` on your instance (login required).

> **Three surfaces, one source.** This guide is reachable from
> `/documentation/api` (web), `agnes docs api` (CLI), and the
> `documentation_api` MCP tool (agent / Claude Desktop). All three render the same
> `docs/api-reference.md` so a public endpoint is documented in lockstep across
> the surfaces an analyst or agent might reach for.

---

## Contents

1. Authentication
2. Environments
3. Tables — `/api/admin/registry`
4. Data Packages — `/api/admin/data-packages`
5. Server config — `/api/admin/server-config`
6. Gotchas
7. End-to-end recipes
8. OpenAPI / Swagger
9. Endpoint inventory

---

## 1. Authentication

All admin endpoints require a Personal Access Token (PAT) sent as a Bearer header.
PATs are **per-instance** — a token issued on one deployment returns `HTTP 401 "User not found"`
on any other instance.

```bash
PAT=<your-personal-access-token>
```

Example using curl:

```bash
curl -s -X GET "https://{your-instance}/api/admin/registry" \
  -H "Authorization: Bearer $PAT"
```

---

## 2. Environments

Agnes is typically deployed as two instances: a development instance and a production
instance. Both expose the **same API surface**. Schema migrations may roll to dev first.

| Environment | Base URL | Notes |
|---|---|---|
| Dev | `https://dev.{your-instance}` | Schema migrations land here first |
| Prod | `https://{your-instance}` | Stable; catalog state may be wiped on redeploy (see Gotcha #16) |

Tokens are per-instance and are not interchangeable across dev and prod.

---

## 3. Tables — `/api/admin/registry`

A **table** is a single physical (BigQuery, Keboola, local parquet, etc.) or virtual
asset that the server knows how to query. Tables are the unit of data access; packages
are the unit of curation and user-facing discovery.

### 3.1 Endpoints

| Method | Path | Body | Purpose |
|---|---|---|---|
| `GET` | `/api/admin/registry` | — | List all registered tables (includes extended-doc + column fields) |
| `GET` | `/api/admin/tables/overview` | — | Everything the admin page `/admin/tables` adds to the registry list: per-table packages, reach and last sync, source project names, connected source types, pending semantic drafts and the switches the page branches on |
| `GET` | `/api/admin/data-sources/overview` | — | Every source card on the admin page `/admin/data-sources`: connections and derived sources with their pipeline strip (tables, sync, semantic layer, who it feeds) and next step |
| `GET` | `/api/v2/catalog` | — | Public-facing catalog (same data, no admin fields) |
| `POST` | `/api/admin/register-table` | see §3.3 | Register a new table |
| `POST` | `/api/admin/register-table/precheck` | see §3.3 | Validate a registration payload without committing |
| `POST` | `/api/admin/registry/rebuild` | — | Rebuild the extract + master views once (companion to `register-table` `defer_rebuild` for bulk onboarding) |
| `PUT` | `/api/admin/registry/{table_id}` | see §3.2 | Update **operational** fields (idempotent partial) |
| `PATCH` | `/api/admin/registry/{table_id}/docs` | see §3.5 | Update **extended LLM-facing docs** (grain, gotchas, …) |
| `DELETE` | `/api/admin/registry/{table_id}` | — | Unregister (a table ingested from a collection file is refused with `409 collection_owned_table`; delete the file instead) |
| `POST` | `/api/admin/registry/{table_id}/policy/preview` | see §3.7 | Preview a stored or candidate access policy as a chosen persona |
| `POST` | `/api/admin/registry/{table_id}/policy/preview-groups` | see §3.7 | Preview a stored or candidate access policy across every real group in one call |
| `POST` | `/api/admin/registry/{table_id}/policy/preview-matrix` | see §3.7 | Preview a stored or candidate access policy across a persona matrix (union coverage, pairwise overlap) |
| `GET` | `/api/admin/registry/{table_id}/policy/columns` | — | No-SQL policy builder: real column schema + sample values (see §3.8) |
| `POST` | `/api/admin/registry/{table_id}/policy/compile` | see §3.8 | No-SQL policy builder: structured spec → validated SQL (never persisted) |
| `GET` | `/api/admin/registry/{table_id}/policy/revisions` | — | Saved states of a table's access policy, newest first (see §3.9) |
| `GET` | `/api/admin/metadata/{table_id}` | — | Get per-column metadata (see §3.6) |
| `POST` | `/api/admin/metadata/{table_id}` | see §3.6 | Save per-column metadata |
| `POST` | `/api/admin/metadata/{table_id}/push` | — | Push saved column metadata downstream (no body) |
| `POST` | `/api/admin/run-bq-metadata-refresh` | — | Refresh column metadata from BigQuery (no body) |

### 3.2 Editable fields (PUT)

| Field | Type | Notes |
|---|---|---|
| `name` | string | Display name. **Editable in-place via PUT — does NOT change the registry `id`** (the id is fixed at register-time; see §3.4 and Gotcha #11). Use this to normalize casing or rename the display name without re-registering. |
| `description` | string | Free-form blurb; LLM-facing |
| `bucket` | string | **Display-only** for BigQuery `query_mode=remote` tables. Renaming does NOT affect SQL path resolution. |
| `source_table` | string | **BARE physical table name** (e.g. `orders_daily`) — see the standard below |
| `query_mode` | enum | `remote`, `local`, `materialized` |
| `sync_strategy` | string | For local/materialized tables |
| `primary_key` | string or string[] | Accepts a bare string (coerced to `[string]`) or a list for composite keys |
| `sync_schedule` | string | Refresh behaviour for a synced (local/materialized) table. Three shapes: `on_change` — check the source for changes on every sync cycle, download only when the table actually changed upstream (Keboola only today); `manual` — never on the automatic sweep, only an explicit `Sync now` / `POST /api/sync/trigger` / (Keboola) a flow trigger; or a schedule expression (`every 6h`, `daily 03:00`, `cron 0 */4 * * *`) — downloaded whenever due, whether or not it changed. Empty/omitted is the legacy default: extracted on every sweep. See `GET /api/admin/registry`'s `refresh_mode` below for how a given value classifies. |
| `profile_after_sync` | bool | |
| `enforcement_mode` | string | BigQuery only: `inherit` (clears the override), `service` or `passthrough`; omitted keeps the stored override. Also accepted by `POST /api/admin/register-table` and its `/precheck`. Postgres app-state only: on DuckDB any value but `inherit` answers `501 requires_postgres_backend`. `422` on a non-BigQuery row or an unknown value; `409 passthrough_blocked_by_materialized` / `passthrough_blocked_by_ducklake_file_catalog` when the row would become passthrough, `409 local_copy_forbidden` for a `materialized` row that would. Any write that would register a row of another source type under a BigQuery table's id answers `409 table_id_taken` (`detail.table_id`) and changes nothing. See [`source-permissions.md`](source-permissions.md#where-the-mode-is-set). |
| `confirm_widen` | bool | Apply an edit that moves any BigQuery table (this one, or another reading the same physical table) from passthrough to service. Without it such an edit answers `409 enforcement_mode_would_widen` with the `tables` and writes nothing. `DELETE /api/admin/registry/{table_id}` takes it as `?confirm_widen=true`. See [`source-permissions.md`](source-permissions.md#changing-a-mode). |

> **BigQuery enforcement (read-only, `GET /api/admin/registry`, and the register / `PUT` responses).**
> BigQuery rows carry `enforcement_mode` (the table's own override, or `null` for inherit),
> `inherited_enforcement_mode` (what inherit resolves to: the pinned connection's mode, else the
> default BigQuery connection's, else `service`) and `effective_enforcement_mode` (the mode reads
> use). Non-BigQuery rows carry `null` for all three. When a BigQuery row's mode cannot be worked
> out, `effective_enforcement_mode` is `null` and `enforcement_error` names why
> (`registry_unreadable`, `connections_unreadable`, `invalid_stored_mode`, `connection_not_bigquery`,
> `project_unresolvable`); a BigQuery source connection with an unreadable mode lists
> `enforcement_mode: null` and the same `enforcement_error`. BigQuery rows also carry
> `enforcement_shared_with`: the names of the rows that read the same physical table as passthrough,
> which make this row read as passthrough whatever its own setting.

> **`refresh_mode` (read-only, `GET /api/admin/registry` / `GET /api/catalog/tables` / `GET /api/v2/catalog`).**
> The classification of a row's `sync_schedule`: `on_change`, `manual`, `scheduled` (a schedule
> expression), or `always` (empty — every sweep, legacy default). For a Keboola table, three more
> read-only fields ride alongside it: `downloaded_at` (when the parquet on disk was last pulled,
> from the extract's `_meta.extracted_at`), `upstream_changed_at` and `last_checked_at` (what the
> change-detection sidecar last saw in Keboola Storage and when it last looked), and
> `last_check_outcome` (`"skipped"` / `"extracted"` / `null`). All four are `null` for a non-Keboola
> row, or for a Keboola row nothing has synced or checked yet. The admin dashboard (`/admin/sync`)
> renders them as the Refresh / Upstream changed / Downloaded / Last checked columns.

> **`source_table` standard: BARE table name, `bucket` = dataset.**
> The server resolves the physical path as `{server-config default project}.{bucket}.{source_table}`,
> so `source_table` carries ONLY the table name (e.g. `orders_daily`) and `bucket` carries
> the dataset (e.g. `analytics`). Do NOT write the full `project.dataset.table` path —
> the full-path form is non-standard and may not resolve correctly on all builds.

> **PUT handles operational fields only.** The extended LLM-facing doc fields
> (`grain`, `things_to_know`, `gotchas`, `pairs_well_with`, `sample_questions`,
> `platforms`, `partition_col`, `history`) are returned by `GET /api/admin/registry`
> but are **not** in the `UpdateTableRequest` schema — `PUT` silently ignores them.
> Write them via `PATCH /api/admin/registry/{table_id}/docs` instead (see §3.5).
> Per-column descriptions are a separate layer (see §3.6).

### 3.3 Example — update description + bucket

```bash
curl -s -X PUT \
  "https://{your-instance}/api/admin/registry/orders_daily" \
  -H "Authorization: Bearer $PAT" \
  -H "Content-Type: application/json" \
  -d '{
    "description": "One row per order, partitioned by order date.",
    "bucket": "analytics"
  }'
# {"id":"orders_daily","updated":["description","bucket"]}
```

> **Renaming a table's display name in place (no re-register).** A `PUT` carrying just
> `{"name": "…"}` updates the `name` field **without changing the `id`, the docs, or package
> membership** — the id is fixed at register-time and is decoupled from later name edits.
> The id-derivation in Gotcha #11 fires at register (POST) ONLY, not on subsequent PUTs.

### 3.4 Example — register a new BigQuery table

```bash
curl -s -X POST \
  "https://{your-instance}/api/admin/register-table" \
  -H "Authorization: Bearer $PAT" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "sales_orders",
    "source_type": "bigquery",
    "source_table": "sales_orders",
    "bucket": "analytics",
    "query_mode": "remote",
    "description": "Short, LLM-facing blurb (1–3 sentences)."
  }'
# response: {"id": "sales_orders", ...}
```

**Four registration rules:**

1. **The registry `id` is DERIVED from `name`** (lower-cased). A passed `id` field is **ignored**.
   To get id `sales_orders`, set `name: "sales_orders"`.
2. **`name` must be a DuckDB-safe identifier** — `^[a-zA-Z_][a-zA-Z0-9_]{0,63}$`. **No hyphens
   or special characters** → **HTTP 422** (generic check, fires first). For BigQuery remote tables,
   a space in `name` is not coerced — the BQ raw-name check rejects it with **HTTP 400**.
   Put friendly text in `description`.
3. **BigQuery remote tables require `bucket`** (the BigQuery dataset) — omitting it → `bigquery: 'bucket' is required`.
4. **`source_table` is the BARE table name** (§3.2 standard) — the dataset goes in
   `bucket`, the project comes from server config. Not the full `project.dataset.table` path.

To validate a payload without committing, POST the same body to
`/api/admin/register-table/precheck` first.

### 3.5 Extended table docs — `PATCH /api/admin/registry/{table_id}/docs`

The single `description` field is the short blurb. **Rich, LLM-facing table
documentation** lives behind a dedicated `PATCH` endpoint with the
`TableDocsRequest` schema. These are the fields returned by `GET /api/admin/registry`
that are not writable via `PUT` (see the note under §3.2).

| Field | Type | Notes |
|---|---|---|
| `grain` | string | One-line grain statement, e.g. `"1 row per order"` |
| `things_to_know` | string | Extended free-text writeup — quality filters, conventions, caveats |
| `gotchas` | object[] | Array of `{"body": "...", "key": false}` — `body` (string) required, `key` (bool) optional. **Plain strings are rejected** with `model_attributes_type`. Max 8 entries. |
| `pairs_well_with` | string[] | Related table **IDs** for cross-table analysis hints |
| `sample_questions` | string[] | Prompt seeds (table-level equivalent of a package's `example_questions`) |
| `platforms` | string[] | Applicable platforms, e.g. `["web","app"]`. Max 8 entries. |
| `partition_col` | string | Partition column name, e.g. `"event_date"` |
| `history` | string | Retention / history note |

```bash
curl -s -X PATCH \
  "https://{your-instance}/api/admin/registry/sales_orders/docs" \
  -H "Authorization: Bearer $PAT" \
  -H "Content-Type: application/json" \
  -d '{
    "grain": "1 row per order",
    "things_to_know": "Standard quality filters apply. Join on order_id across all order-grain tables.",
    "gotchas": [
      {"body": "Use DATE(order_created_at) for revenue-period filters, not event_date"},
      {"body": "Refund rows share the same order_id — deduplicate on event_type when counting orders"}
    ],
    "pairs_well_with": ["order_items", "customer_segments"],
    "sample_questions": ["How many orders were placed last week?"],
    "platforms": ["web", "app"],
    "partition_col": "event_date"
  }'
```

Notes:

- Verb is **`PATCH`** (not `PUT`) and the path carries a `/docs` suffix.
- Partial update — only the keys you send are changed; omit a field to leave it untouched.
- **`gotchas` items are objects, not strings** — `{"body": "...", "key": false}`. Sending plain
  strings returns HTTP 422 `model_attributes_type`. `pairs_well_with`, `sample_questions`,
  and `platforms` ARE plain string arrays.

### 3.6 Per-column metadata — `/api/admin/metadata/{table_id}`

A separate layer holds **per-column descriptions** (the `ColumnMetadataSave` /
`ColumnMetadataItem` schema). Distinct from the table-level docs in §3.5.

| Endpoint | Purpose |
|---|---|
| `GET /api/admin/metadata/{table_id}` | Returns `{"table_id": "...", "columns": [...]}` |
| `POST /api/admin/metadata/{table_id}` | Save the `columns` array (replaces existing) |
| `POST /api/admin/metadata/{table_id}/push` | Publish saved metadata downstream (no body) |
| `POST /api/admin/run-bq-metadata-refresh` | Re-pull column metadata from BigQuery (no body) |

Each column item:

| Field | Type | Notes |
|---|---|---|
| `column_name` | string | required |
| `basetype` | string | data type (nullable) |
| `description` | string | LLM-facing column description (nullable) |
| `confidence` | string | provenance/quality marker for the description |

```bash
curl -s -X POST \
  "https://{your-instance}/api/admin/metadata/sales_orders" \
  -H "Authorization: Bearer $PAT" \
  -H "Content-Type: application/json" \
  -d '{
    "columns": [
      {"column_name": "order_id",     "basetype": "STRING", "description": "Unique order identifier; primary join key.", "confidence": "high"},
      {"column_name": "event_date",   "basetype": "DATE",   "description": "Partition column — always filter on this.", "confidence": "high"},
      {"column_name": "order_status", "basetype": "STRING", "description": "Current status of the order lifecycle.", "confidence": "high"}
    ]
  }'
```

### 3.7 Access-policy preview — `POST /api/admin/registry/{table_id}/policy/preview`

Runs a table's stored access policy — or a **candidate** policy, checked before it is
ever saved — as a chosen persona, and reports what that persona would see. A policy is
attached/replaced/cleared via `PUT /api/admin/registry/{table_id}` (`access_policy_sql`
+ mandatory `access_policy_note`, `policy_mapping`); this endpoint never writes anything.
Setting or changing a policy returns `data_app_share_warnings` (slug, `kind`, group ids, package ids) plus a
`hint` when a shared hosted data app in `owner` data identity (`kind: "hosted"`), or a shared linked app
(`kind: "linked"`, which Agnes does not run, so its data identity is not Agnes's to switch), declares a package containing the table;
each one is audited as `data_app.broad_share_risk_on_policy`. Nothing is changed automatically.
Every call is recorded to the audit log (`access_policy.preview`) — it shows one admin
another person's data slice.

These five policy-content routes (`.../policy/preview`, `.../policy/preview-groups`,
`.../policy/preview-matrix`, `.../policy/columns`, `.../policy/revisions`) need an
admin credential whose data-read
**surface** is `all` — a browser session, a regular PAT, or `agnes init --as-admin`.
A `surface='stack'` PAT (the `agnes init` default, filtered like an analyst everywhere
else) gets `403` with a detail naming the fix: they return real table content with no
per-table grant check and no policy rewrite behind them, so the admin gate is the only
thing standing between the caller and unpolicied data. `.../policy/compile` is
deliberately not narrowed — it persists nothing and returns only generated SQL.

| Field | Type | Notes |
|---|---|---|
| `sql` | string, optional | A candidate policy body to preview before saving. Omit to preview the table's **currently stored** `access_policy_sql`. Validated the same way a `PUT` would validate it. |
| `as_user` | string, optional | Preview as an existing user's real identity (id or email) — binds their **live** group membership. |
| `as_groups` | string[], optional | Preview as an ad-hoc, hypothetical group set with no real user behind it. |

Exactly one of `as_user` / `as_groups` is required — a request naming both, or neither, returns `422`.

```bash
curl -s -X POST \
  "https://{your-instance}/api/admin/registry/orders_daily/policy/preview" \
  -H "Authorization: Bearer $PAT" \
  -H "Content-Type: application/json" \
  -d '{"as_groups": ["Finance"]}'
# {"columns": [{"name": "id", "hidden": false}, {"name": "secret", "hidden": true}, ...],
#  "sample_rows": [...], "rows_visible": 42, "rows_total": 4200}
```

`columns` marks every base column `hidden: true` if the policy's `EXCLUDE`/rewrite drops
it for that persona; `rows_visible` is the count through the policy, `rows_total` the
unfiltered count (admin bypass).

`base_sample_rows` is the same bounded window of RAW rows, for a before/after view, and
`base_sample_comparable` says whether the two samples are guaranteed to cover the same
source rows. It is `false` when the policy's reads of its own table could not be bounded
to the raw sample's window (e.g. it names the table with a schema qualifier) and the raw
sample is not provably the whole table — in that case the two lists must **not** be
diffed row-by-row, only read on their own.

`native_execution` (`null` unless the preview ran on the warehouse) reports where the
preview executed: for a `query_mode='remote'` BigQuery table with the
`access_policy_native_preview` switch on, all three preview routes run the transpiled
policy on BigQuery itself and return `{"dialect": "bigquery", "estimated_bytes",
"bytes_billed", "job_ids", "sample_method": "tablesample" | "limit", "sample_percent"}`.
Each call is dry-run first and refused before any job runs with
`422 policy_preview_too_expensive` (summed estimate above
`access_policies.native_preview_max_bytes`) or `422 policy_preview_too_many_personas`
(more personas than `access_policies.native_preview_max_personas`); the detail names the
cap and carries numbers only, never engine text. See
[`table-access-policies.md`](table-access-policies.md#previewing-before-you-trust-it) →
*Native previews on BigQuery*.

Both `.../policy/preview` and `.../policy/preview-groups` below carry a `mapping_warning`
field (`null` unless a referenced `policy_mapping` table is empty or has never synced),
mirroring the `mapping_empty` reason `GET /api/me/effective-access` already reports for
the same condition — a suspiciously-low `rows_visible` in the preview explains itself
instead of reading as "you legitimately have no data."

#### `POST /api/admin/registry/{table_id}/policy/preview-groups`

Runs the same preview once per **real** `user_groups` row and reports `rows_visible`/
`rows_total` for each in a single call — a `CASE`-on-`$user_groups` policy with a missing
or wrong `ELSE` branch shows up as an unexpected group seeing the whole table, without
manually re-running `.../policy/preview` once per group.

| Field | Type | Notes |
|---|---|---|
| `sql` | string, optional | Same meaning as `.../policy/preview` — omit to preview the stored policy. |

```bash
curl -s -X POST \
  "https://{your-instance}/api/admin/registry/orders_daily/policy/preview-groups" \
  -H "Authorization: Bearer $PAT" \
  -H "Content-Type: application/json" \
  -d '{}'
# {"rows_total": 4200,
#  "groups": [{"group": "Finance", "rows_visible": 1200, "error": null},
#             {"group": "Everyone", "rows_visible": 0, "error": null}],
#  "mapping_warning": null}
```

#### `POST /api/admin/registry/{table_id}/policy/preview-matrix`

The persona **matrix** (design doc §13.1 "The preview is a matrix, not a run";
issue #2147) — runs the SAME single-persona primitive `.../policy/preview` uses
once per enumerated persona, instead of once for a single admin-chosen one, and
derives two numbers a single-persona run cannot show: whether the policy is a
no-op, and whether two personas meant to partition the table actually overlap.

| Field | Type | Notes |
|---|---|---|
| `sql` | string, optional | Same meaning as `.../policy/preview` — omit to preview the stored policy. |
| `personas` | string, optional | `"group_sets"` \| `"policy_groups"` \| `"both"` (default). `group_sets` enumerates the distinct sets of live group names held by real users who can reach the table; `policy_groups` enumerates every group literal the policy body itself compares `$user_groups` against, plus the empty group set. An admin persona never appears. |
| `limit` | integer, optional | Bounds how many distinct `group_sets` personas are enumerated — `1..50`; `422 policy_preview_matrix_limit_out_of_range` outside that range. |

```bash
curl -s -X POST \
  "https://{your-instance}/api/admin/registry/orders_daily/policy/preview-matrix" \
  -H "Authorization: Bearer $PAT" \
  -H "Content-Type: application/json" \
  -d '{"personas": "group_sets"}'
# {"rows_total": 4200,
#  "personas": [
#    {"kind": "group_set", "label": "Finance", "groups": ["Finance"],
#     "rows_visible": 1200, "rows_total": 4200,
#     "hidden_columns": ["secret"], "masked_columns": []},
#    {"kind": "group_set", "label": "Ops", "groups": ["Ops"],
#     "rows_visible": 900, "rows_total": 4200,
#     "hidden_columns": ["secret"], "masked_columns": []}
#  ],
#  "union_coverage": 0.7, "no_op": false,
#  "pairwise_overlap": [{"persona_a": "Finance", "persona_b": "Ops",
#                        "overlap_rows": 0, "overlap_fraction": 0.0}],
#  "identity_columns": ["id"], "truncated": false,
#  "transpiled": null, "mapping_warning": null, "native_execution": null}
```

`union_coverage` is the fraction of the SAME bounded sample `.../policy/preview`
uses that is visible to at least one persona — `1.0` together with every
persona individually at `1.0` sets `no_op: true`. `pairwise_overlap` reports,
for every pair of personas, how many of their visible sampled rows coincide —
a non-zero overlap between two personas a partitioning policy should keep
disjoint is the permissive `CASE`-with-a-missing-branch bug, rendered
directly. Row identity across personas (`identity_columns`) is best-effort:
the columns that survive from base to policied output unchanged (never
hidden, never masked). With no stored policy at all and no candidate `sql`
given, this 422s the same way `.../policy/preview` does
(`policy_preview_no_policy`).

### 3.8 No-SQL policy builder — `GET .../policy/columns`, `POST .../policy/compile`

Lets an admin author a policy by picking columns and masks instead of writing SQL by
hand. `GET /api/admin/registry/{table_id}/policy/columns` returns the table's real
schema plus sample values (from the stored profile, if one exists) so the builder UI
never has to know the table's structure up front:

```bash
curl -s "https://{your-instance}/api/admin/registry/orders_daily/policy/columns" \
  -H "Authorization: Bearer $PAT"
# {"columns": [{"name": "email", "type": "VARCHAR", "samples": ["a@x.com"], "distinct": 42, "pii": true}, ...],
#  "mapping_tables": ["cost_centers"], "eligible": true,
#  "schema_available": true, "columns_error": null}
```

The schema comes from the same lookup `GET /api/v2/schema/{table_id}` (`agnes schema`)
uses — BigQuery's own INFORMATION_SCHEMA for a remote BQ row, Unity Catalog for a remote
Databricks row, the table's own parquet otherwise — so a `query_mode='remote'` table that
has never synced locally still lists its columns. When the lookup itself fails,
`columns` is empty, `schema_available` is `false` and `columns_error` carries a
caller-facing reason, so "this table has never synced" is distinguishable from "this
table has no columns". `.../policy/compile` shares the same source and refuses with
`422 policy_builder_schema_unavailable` rather than compile against an empty column list.

`eligible` mirrors the distribution interlock (§3.7's PUT gate): a policy can only be
attached to a `query_mode='remote'` or `server_only=true` table — the builder shows
this so the UI can nudge toward `server_only` first rather than fail silently later.

`POST /api/admin/registry/{table_id}/policy/compile` turns a structured spec into the
same canonical SQL the resolver runs — the anti-leak invariant (every output column is
named explicitly; masked columns are emitted once and new source columns added after the
policy is saved are omitted) is enforced in `src/access_policy_compile.py`, not
duplicated here:

| Field | Type | Notes |
|---|---|---|
| `row_rules` | array, optional | `[{"column", "op", "value"}]` — `op` is one of `in_caller_groups`, `eq_caller_email`, `eq_caller_id`, `eq`, `in` |
| `row_combine` | string, optional | `"and"` (default) or `"or"` |
| `column_masks` | object, optional | `{column: "show"\|"hide"\|"nullify"\|"hash"\|"unmask"\|"last4"\|"email_partial"\|"pseudonymize_keyed"}` — any of them may be written as `{"choice": <mask>, "groups": ["..."]}`, which reveals the column verbatim to those groups and applies the mask to everyone else (`"unmask"` is that shape with the built-in `'*****'`/`NULL` fallback; single-group `"group"` is still accepted). `{"choice": "tiered", "tiers": [{"groups": ["..."], "reveal": "show"\|<mask>}, ...], "default": <mask>}` is the ordered form |

A `groups` list is a modifier, not a mask of its own: an empty or missing list falls back
to the plain mask, never to "everyone sees it". `hide` cannot take one (a column cannot be
conditionally absent from a fixed projection, so the output schema would depend on the
caller) and neither can `show`; both are refused with `422 policy_compile_invalid_spec`.

`tiered` compiles the tiers into **one ordered `CASE` chain** — evaluated top-down, first
matching tier wins, `default` for everyone else — so what a caller in several groups sees
is decided by the admin's order. At least one tier is required, every tier needs at least
one group, `reveal` is `show` or any non-`hide` mask, and `default` must be a mask that
actually masks (`show` would make the chain a no-op; `hide` cannot be conditional). Each
of those is a refusal, not a silent normalization.

`pseudonymize_keyed` compiles to `agnes_hmac(col) AS col` — a hex HMAC-SHA256 of the value
under this instance's own anonymization key, so the pseudonym still joins across tables here
but cannot be reversed by dictionary the way `hash`'s unsalted md5 can. Text-only, and
DuckDB-only: attaching a policy that calls it to a `query_mode='remote'` table is rejected
with `422 policy_function_duckdb_only`. See
[`table-access-policies.md`](table-access-policies.md#column-masking) — key rotation is
deliberately not supported.

`last4` (`****6789`) and `email_partial` (`j*****@example.com`) are **text-only** partial
masks: same output column name, same `VARCHAR` type, a fixed-width asterisk run (one that
tracked the value's length would publish that length). Both fail closed at the edges — a
value of four characters or fewer, or an address with no `@`, is redacted whole rather
than half-revealed, and `NULL` stays `NULL`. On a non-text column the compile is refused
(`422 policy_compile_invalid_spec`) rather than silently casting the output to text; use
`nullify`, `hash` or `hide` there.

```bash
curl -s -X POST \
  "https://{your-instance}/api/admin/registry/orders_daily/policy/compile" \
  -H "Authorization: Bearer $PAT" \
  -H "Content-Type: application/json" \
  -d '{
    "row_rules": [{"column": "cost_center", "op": "in_caller_groups"}],
    "column_masks": {"email": "hash", "national_id": "hide"}
  }'
# {"sql": "SELECT md5(\"email\") AS \"email\", \"cost_center\" FROM \"orders_daily\" WHERE list_contains($user_groups, \"cost_center\")",
#  "warnings": []}
```

`warnings` carries what the compiler had to say about the spec — a **mask** on a column it
did not recognize and dropped, or a spec that filters and masks nothing at all. A spec it
cannot understand (an unknown `op` or mask) returns `422 policy_compile_invalid_spec`, and
so does a **row rule** on an unrecognized column: dropping that one is fail-open (the
policy would lose its `WHERE` clause, or quietly widen beside a surviving rule) where
dropping a mask is not, so it is refused with the column and operator named.

This endpoint never persists anything — it only returns SQL text. Save it the same way
as any hand-written policy: `PUT /api/admin/registry/{table_id}` with the returned `sql`
as `access_policy_sql` (plus the mandatory `access_policy_note`).

Both builder routes are admin-only and, like `.../policy/preview`, available regardless
of `access_policies.enabled`: they neither read nor write a stored policy. That flag
gates attaching one (`PUT` with a non-null `access_policy_sql`) and applying one on a
read. `.../policy/columns` returns real profiler sample values, so it additionally
requires the full (`all`) credential surface described in §3.7; `.../policy/compile`
does not.

### 3.10 Finish the everyone-scope conversion — `POST /api/admin/grants/reconcile-everyone-scope`

Admin-only. Converts the grants on the seeded `Everyone` group to
`scope='everyone'` — the conversion migration `0098_everyone_becomes_a_scope`
performs, and **declines** whenever doing so would change who can see what.

`0098`'s step 3 is guarded in two directions:

| guard | condition | why it refuses |
|---|---|---|
| widening | a person is not a member of `Everyone` | converting hands them everything the group holds |
| narrowing | a non-person (service account, seeded system identity) *is* a member | the scope reaches people only, so converting takes access away |

When either fires, the migration leaves the rows as ordinary group grants and
logs that a later release will convert them. This endpoint is that release: it
applies the same two guards and can be re-run whenever the membership the
guard named has been tidied. Without it the instance stays half-converted
indefinitely — new grants use the column, the pre-`0098` rows do not — because
a stamped revision never runs again.

Query parameters:

| name | default | meaning |
|---|---|---|
| `dry_run` | `false` | report what would convert and write nothing |

Response (`200`):

```json
{
  "status": "blocked",
  "converted": 0,
  "would_convert": 0,
  "blocked_by": "people_outside_group",
  "people_outside_group": 3,
  "non_people_inside_group": 0,
  "withheld_types": [
    "decision_domain", "memory_domain", "memory_domain_curation",
    "memory_item", "slack_channel", "table"
  ],
  "dry_run": false
}
```

`status` is `converted`, `nothing_to_do`, or `blocked`. Both guard counts are
always reported, so an operator who fixes one arm is not surprised by the
other on the next run. A blocked run writes nothing — calling this on a
still-inconsistent instance is safe and merely reports.

`withheld_types` are the resource types for which "everyone" is not a coherent
audience and which are never converted (same four `0098` withholds).

Audited on every call, including blocked and no-op ones
(`resource_grant.everyone_scope_reconciled`): *"an admin asked whether the
conversion could complete and it could not"* is the trail an operator works
from.

**Postgres only.** The frozen DuckDB app-state ladder has no `scope` column —
an everyone-grant there is an ordinary grant on the carrier group — so there
is no half-converted state to close, and the endpoint answers `501`
(`requires_postgres_backend`) rather than a misleading "nothing to do".

CLI: `agnes admin grant reconcile-everyone [--dry-run] [--json]`. Deliberately
no MCP tool — see `tests/test_documentation_api_triple_surface.py`'s exemption
reason: a tool that flips grant scopes would hand an agent a lever on access
control whose whole design is that a human decides.

### 3.9 Access-policy history — `GET /api/admin/registry/{table_id}/policy/revisions`

Every policy write through `PUT /api/admin/registry/{table_id}` (attach, edit, clear)
appends a revision. This lists them newest first — who saved what, when, and the full
SQL body — which is what the policy editor's history panel renders and what its
**Restore** button prefills the editor from.

The audit trail cannot answer this question: `audit_log.params` redacts
`access_policy_sql` (content never enters the trail), so an audit row records *that* a
policy changed and by whom, never what it was.

Because every listed revision carries a full historical policy body, this route requires
the full (`all`) credential surface described in §3.7.

```bash
curl -s "https://{your-instance}/api/admin/registry/orders_daily/policy/revisions?limit=10" \
  -H "Authorization: Bearer $PAT"
# {"table_id": "orders_daily", "count": 12, "limit": 10, "revisions": [
#   {"id": "apr_1a2b...", "saved_at": "2026-09-01T09:12:03+00:00", "saved_by": "admin@example.com",
#    "policy_sql": "SELECT ...", "policy_note": "regional scoping", "policy_mapping": false,
#    "cleared": false}, ...]}
```

`limit` is 1–50 (default 10); `count` is the untruncated total, so a truncated list can
say so. `cleared: true` marks the revision that REMOVED the policy — `policy_sql` is
`null` there, and the revision before it is the body a restore would put back.

**There is no restore endpoint, by design.** Restoring means re-submitting a revision's
`policy_sql` + `policy_note` through the ordinary `PUT /api/admin/registry/{table_id}`,
so it is re-validated exactly like a fresh save (distribution interlock, mandatory note,
static validation, live probe) and can be refused — e.g. a policy saved while the table
was `server_only=true` will not reattach itself to a table that has since become
distributable.

Requires the Postgres app-state backend (`access_policy_revisions` is a Postgres-only
table); a DuckDB-backed instance answers `501 requires_postgres_backend` and the editor
falls back to a read-only history derived from the audit trail.

---

## 4. Data Packages — `/api/admin/data-packages`

A **data package** is a thematic bundle of tables exposed to end users and LLMs as
a single browsable entity, with rich metadata — short description, long description,
guardrail bullets, example questions, icon, color, and a cover image.

### 4.1 Endpoints

| Method | Path | Body | Purpose |
|---|---|---|---|
| `GET` | `/api/admin/data-packages` | — | List all packages (flat array). Accepts `?include_table_ids=true` to embed table id arrays. |
| `POST` | `/api/admin/data-packages` | see §4.3 | Create — `name` + `slug` required |
| `GET` | `/api/admin/data-packages/{pkg_id}` | — | Get one — includes `tables` array (`{id, name, display_name}`, sorted by `display_name`) and `related_tools` |
| `GET` | `/api/admin/data-packages/overview` | — | Everything the admin index at `/admin/data-packages` shows in one payload: every package and memory domain with its counts, drilldown link and sharing grants, plus the distributable tables no package carries. Sorted by name |
| `GET` | `/api/admin/data-packages/{pkg_id}/overview` | — | Everything the package detail page shows in one payload: header, tables with sync freshness, sharing grants with their reach, at-a-glance facts. Accepts `?from=access&group=<id>` or `?from=simulate&user=<id>` for the back link. 404 for an unknown package |
| `PUT` | `/api/admin/data-packages/{pkg_id}` | see §4.3 | Update (idempotent partial) |
| `DELETE` | `/api/admin/data-packages/{pkg_id}` | — | Soft-delete (reversible via /restore) |
| `POST` | `/api/admin/data-packages/{pkg_id}/restore` | — | Undo a soft-delete |
| `POST` | `/api/admin/data-packages/{pkg_id}/tables` | `{"table_id": "..."}` | Attach table to package |
| `DELETE` | `/api/admin/data-packages/{pkg_id}/tables/{table_id}` | — | Detach table |
| `POST` | `/api/admin/data-packages/{pkg_id}/tools` | `{"tool_id": "..."}` | Attach MCP tool to package |
| `DELETE` | `/api/admin/data-packages/{pkg_id}/tools/{tool_id}` | — | Detach MCP tool |
| `GET` | `/api/data-packages/{slug}` | — | Public-facing view (no admin) |
| `POST` | `/api/admin/uploads/cover-image` | multipart `file` | Upload a cover image → `{"url": "/uploads/covers/<sha256>.<ext>", "content_type": "...", "size": <bytes>}`. Extension mirrors the uploaded file type (not always `.png`). Storage is content-addressed — identical bytes always produce the same path. Set the returned `url` on a package's `cover_image_url`. |

### 4.2 Editable fields

| Field | Type | Required | Notes |
|---|---|---|---|
| `name` | string | yes (on create) | Human-readable name |
| `slug` | string | yes (on create) | URL-safe slug; immutable after create (see Gotcha #9) |
| `description` | string | — | Short blurb; ~210 chars / two sentences works well |
| `long_description` | string | — | Extended writeup; max 4000 chars |
| `icon` | string | — | Single emoji glyph (e.g. `💰`, `🔍`) |
| `color` | string | — | 6-digit hex value (e.g. `#10b981`) — other formats return 422 |
| `cover_image_url` | string | — | URL or **data URI**. Send `""` (empty string) to clear the cover image. |
| `status` | string | — | One of `prod`, `poc`, `coming-soon`, `draft`. `draft` hides the package from non-admin users; `coming-soon` stays visible in the Library but is never delivered (no local copy, not in the pull manifest); `poc` is a label with no behaviour. |
| `category` | string | — | Free-text category label. Send `""` to clear. |
| `owner_name` | string | — | |
| `owner_team` | string | — | |
| `tags` | string[] | — | Max 8 entries, 30 chars each |
| `when_to_use` | string[] | — | Guardrail bullets shown to LLM users; max 8, 200 chars each |
| `when_not_to_use` | string[] | — | Guardrail bullets; max 8, 200 chars each |
| `example_questions` | string[] | — | Rendered in the UI as example questions; max 12, 200 chars each |

### 4.3 Example — create a package

```bash
curl -s -X POST \
  "https://{your-instance}/api/admin/data-packages" \
  -H "Authorization: Bearer $PAT" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Core Analytics",
    "slug": "core-analytics",
    "description": "Order and revenue data for the entire platform.",
    "icon": "💰",
    "color": "#10b981"
  }'
```

### 4.4 Example — update a package

```bash
curl -s -X PUT \
  "https://{your-instance}/api/admin/data-packages/pkg_xxxxxxxxxxxxxxxx" \
  -H "Authorization: Bearer $PAT" \
  -H "Content-Type: application/json" \
  -d '{
    "description": "Every order the platform has ever processed.",
    "icon": "💰",
    "color": "#0284c7",
    "when_to_use": [
      "Revenue, margin, refund, or order-volume questions",
      "Anything that requires audit-grade per-order numbers"
    ],
    "when_not_to_use": [
      "Session-level traffic analysis — use the Traffic package instead"
    ],
    "example_questions": [
      "What was total revenue last month?",
      "How many orders were placed in Q1?"
    ]
  }'
```

The full updated package object is returned.

### 4.5 Example — attach a table to a package

```bash
curl -s -X POST \
  "https://{your-instance}/api/admin/data-packages/pkg_xxxxxxxxxxxxxxxx/tables" \
  -H "Authorization: Bearer $PAT" \
  -H "Content-Type: application/json" \
  -d '{"table_id": "sales_orders"}'
```

The table must already be registered via `/api/admin/registry`.
Response: `{"added": true}` (idempotent — `{"added": false}` if already attached).

### 4.6 Generating an SVG cover image (data URI)

The `cover_image_url` field accepts data URIs, allowing self-contained inline covers
with no external hosting requirement.

```python
import urllib.parse

def build_cover(name: str, color_dark: str, color_light: str) -> str:
    # IMPORTANT: XML-escape `&`, `<`, `>` in the visible name (see Gotcha #1)
    safe = (name.replace("&", "&amp;")
                .replace("<", "&lt;")
                .replace(">", "&gt;"))
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="274" height="120" viewBox="0 0 274 120">'
        '<defs>'
        f'<linearGradient id="g" x1="0" y1="0" x2="274" y2="120" gradientUnits="userSpaceOnUse">'
        f'<stop offset="0" stop-color="{color_dark}"/>'
        f'<stop offset="1" stop-color="{color_light}"/>'
        '</linearGradient>'
        '</defs>'
        '<rect width="274" height="120" fill="url(#g)"/>'
        f'<text x="14" y="70" font-family="Inter, sans-serif" font-size="24" '
        f'font-weight="700" fill="#ffffff">{safe}</text>'
        '</svg>'
    )
    return "data:image/svg+xml;utf8," + urllib.parse.quote(svg, safe="")
```

Then PUT it as a string field:

```python
import json, subprocess
cover = build_cover("Core Analytics", "#064e3b", "#10b981")
subprocess.run([
    "curl", "-s", "-X", "PUT",
    f"https://{{your-instance}}/api/admin/data-packages/{{pkg_id}}",
    "-H", f"Authorization: Bearer {PAT}",
    "-H", "Content-Type: application/json",
    "-d", json.dumps({"cover_image_url": cover}),
])
```

---

## 5. Server config — `/api/admin/server-config`

Platform-wide settings live here, including the data source connection configuration.

### 5.1 Endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/admin/server-config` | Return current config + `known_fields` self-documentation |
| `POST` | `/api/admin/server-config` | **Partial-patch** (preferred) — only the sections you send are changed |
| `GET` | `/api/admin/server-config/overlay` | Raw, editable-section-only instance.yaml overlay (unresolved, secrets stripped) — the `agnes admin config export`/`apply` round-trip projection |
| `GET` | `/api/admin/server-config/overview` | Home view of the redesigned page: items needing attention, one status per area, setup progress, restart state and settings still waiting for a restart (all from real checks and the audit log) |
| `GET` | `/api/admin/server-config/history` | Plain-language list of recent configuration changes (`area`, `limit` query params), newest first, read from the audit log; secrets only as "updated" |
| `GET` | `/api/admin/server-config/connection-tests` | Latest recorded test result of each connection card on the redesigned page (`ok`, plain result, when, by whom), read from the audit log |
| `POST` | `/api/admin/server-config/connection-tests` | Record a connection test the page just ran (`connection`, `ok`, plain `text`); audited as `connection.test`, never a key |
| `GET` | `/api/admin/server-config/settings` | Typed flat list of every setting on the redesigned page: label, area, group, kind, value in force, source, env lock, effect, danger flag (secrets never returned) |
| `POST` | `/api/admin/configure` | Full wizard-style setup; missing fields get nulled. Prefer the partial-patch above. |

`POST /api/admin/server-config` accepts a `sections` object keyed by section name
(`instance`, `data_source`, `email`, `telegram`, `theme`, `server`, `auth`,
`ai`, `materialize`, `marketplace`, `connectors`,
`extraction`, `query`, plus the config section of every editable feature switch —
`access_policies`, `acl_sync`, `chat`, `facts`, `features`, `guardrails`,
`library`, `mcp`, `session_analysis`, `sharepoint`, `studio`; the exact set is
`_EDITABLE_SECTIONS` in `app/api/admin.py`). Sections outside this allowlist are
rejected with 400.
A section that belongs to a locked switch (`data_apps`, `agent_profiles`, `kai`,
`agents.inbound_triggers`, `access`) is refused with 422 `switch_locked`, naming the field
and the switch's `lock_reason`. A key retired from the product (today
`data_source.keboola.skip_unchanged` and `data_source.bigquery.enforcement_mode`)
is refused with 422 `retired_key`, and `GET` leaves a leftover value out of the
sections; sending `null` for it removes the value. A `null` leaf in a patch is "unset": the
key is removed from the overlay (and a parent left empty with it), so the source
default applies again; it is never stored as a null.

With super admin mode on, the writes (`POST /api/admin/server-config`,
`POST /api/admin/server-config/connection-tests` and `POST /api/admin/configure`)
need a super admin (`403 super_admin_required`); with it off they are admin-only
as before. The `GET` routes stay with admins and keep secrets masked. The
`access` section (`access.super_admins`, `access.super_admin_enabled`) belongs to
the operator and is never writable through this API.

`extraction.image_transcription.enabled` is an editable live switch, default
`true`. Set it to `false` through `POST /api/admin/server-config` to stop
sending uploaded collection images to the model provider. Images stay pending
with a disabled reason; already indexed text remains searchable. Turning it
back on allows a reprocess to index them. Image transcription uses the scan-OCR
provider ladder (`extraction.scan_ocr.provider`, then `extraction.facts.provider`,
then the instance AI provider), so a stale static key does not override Vertex.
The existing `AGNES_VISION_MODEL` override is read at each image transcription.

A save that changes the effective BigQuery data project while no default
BigQuery connection exists (setting `data_source.bigquery.project`, or removing
it or the `bigquery` block so the static value applies) moves every BigQuery
table without a `bq_fqn`; when that would move any table from passthrough to
service the save answers `409 enforcement_mode_would_widen` with the `tables`,
writing nothing, until it is resent with `confirm_widen: true`.
`POST /api/admin/configure` with `bigquery_project` applies the same check and
takes the same `confirm_widen`. While another BigQuery enforcement change is
being saved, a save that changes the data project answers
`409 enforcement_change_in_progress`; retry it. See
[`source-permissions.md`](source-permissions.md#changing-a-mode).

Sections `auth` and `server` are "danger zones" — mutating them requires sending
`confirm_danger: true` in the request body, since incorrect values can lock
administrators out of the instance. So does changing one of the `instance` leaves
that are raw markup by design — `logo_svg`, `logo_mark_svg`, `support`, `overview`
(HTML) and `custom_scripts` (HTML/JS) — because whatever they hold is rendered
unescaped for everyone, the pre-auth login page included. Only an actual change to
a non-empty value counts: resending the stored value, resending a blank default or
clearing the field needs no confirmation. `GET /api/admin/server-config` lists these
as `danger_fields`, and the POST response's `danger_fields` lists the ones that save
treated as changed. The comparison is exact, line breaks included: in a script a
newline ends a `//` comment, so moving one is an edit (the editor's text inputs cannot
carry line breaks, so the page sends a multi-line value it did not touch back exactly
as it was stored). The confirmation belongs to this endpoint: other admin endpoints
that write rendered content (the welcome template, the prompt endpoints) are separate
and not gated by it.

Four leaves that are not markup but reach a page in a way HTML escaping cannot fix are
validated instead of confirmed, and only when the save CHANGES them (a stored value
that predates the check never blocks an unrelated save), each answering 422:
`instance.privacy_policy_url` (a link on the login page and in every footer, and the
target `/privacy` redirects to) must be an `http(s)` URL or a relative link, so
`javascript:`, `data:` and `mailto:` are refused; `instance.workspace_dir` (printed
unquoted inside shell commands, where a space splits it and a parenthesis lets zsh run
code) may only hold ASCII letters, digits, `.`, `_` and `-`; a `theme.*` colour, font
or radius value (written into a `<style>` declaration) may not contain `;`, quotes,
`&`, braces, `<`, `>`, `@`, a backslash, a comment, `url(` or `expression(`;
`instance.favicon` (the `<link rel="icon">` of every page), when it is a `data:` URI,
must be an `image/` type of at most 50 KB once decoded. The retired `theme.font_url`
reaches no declaration and is not checked.

`instance.logo_mark_svg`, one of the markup leaves above, is also validated when a
save changes it: it must start with `<` and hold an `<svg` or `<img` tag (an XML
declaration, a comment or a doctype may come first), so a web address or plain text
answers 422 before any confirmation is asked for. The Instance settings page stores an
uploaded SVG or PNG file as an `<img>` tag with an embedded image, so scripts in an uploaded
file never run.

An env-var reference (`${VAR}`) is accepted only in a credential field (a key
such as `api_key`, `client_secret` or `password`) outside `connectors`, and only
for an env var bound to that exact field: `ai.api_key` → `ANTHROPIC_API_KEY`,
`LLM_API_KEY` or `OPENROUTER_API_KEY`, `ai.anthropic_api_key` →
`ANTHROPIC_API_KEY`, `auth.keboola.client_secret` →
`KEBOOLA_OAUTH_CLIENT_SECRET`, unless the operator replaces these bindings with
`AGNES_CONFIG_OVERLAY_ENV_REFS` (`<dotted.key.path>=<ENV_VAR>` entries). Any
other reference is rejected with 422 naming its path. The config loader applies
the same rule to the overlay file itself, so a reference it would reject is
served as literal text, never as the variable's value.

### 5.2 Export/apply the overlay as reviewable YAML

`GET /api/admin/server-config/overlay` returns the raw on-disk overlay
(`${STATE_DIR}/instance.yaml`) filtered to the editable sections — not the
merged, env-resolved config `GET /api/admin/server-config` serves. An
unresolved `${VAR}` reference or an env-var NAME field (`token_env`) passes
through unchanged; a literal never leaves the server in two cases: (a) the
`connectors` section is free-form and admin-typed (per-connector keys with
no static schema, e.g. a Slack webhook URL) so every literal there is
omitted regardless of key name, and (b) a value that is unambiguously
credential-shaped (a JWT, a PEM block, a URL carrying userinfo or a long
opaque token segment) is omitted everywhere else too. The response's
`omitted_keys` lists every dropped path — nothing is silently discarded.
`agnes admin config export`/`apply` wrap this endpoint and the partial-patch
POST above into a round-trip: export the overlay to a file (the CLI prints
a comment header + stderr note listing anything `omitted_keys` reported),
review/edit it, commit it, and `apply` it to a new or existing instance
through the exact same validated path an admin's form save would use. This
is the "onboard a new client via a reviewed PR" building block — REST+CLI
only, never MCP-exposed (same reasoning as the sections above: it is a
one-call dump of the instance's editable config surface).

### 5.3 BigQuery config shape

```json
{
  "sections": {
    "data_source": {
      "type": "bigquery",
      "bigquery": {
        "project":                   "your-gcp-data-project",
        "billing_project":           "your-gcp-billing-project",
        "location":                  "us-central1",
        "bq_max_scan_bytes":         5368709120,
        "max_bytes_per_materialize": 10737418240,
        "query_timeout_ms":          600000
      }
    }
  }
}
```

`billing_project` is a separate explicit field. When the service account can read from
the data project but must bill against a different project, set both. Mismatched
project/billing pair → `USER_PROJECT_DENIED` on every BigQuery call.

---

## 6. Gotchas

| # | Gotcha | Fix |
|---|---|---|
| 1 | `&`, `<`, `>` in SVG cover names break the XML parser — text truncates silently | XML-escape before URL-encoding: `&` → `&amp;`, `<` → `&lt;`, `>` → `&gt;` |
| 2 | `PUT` with `"cover_image_url": null` does NOT clear the field | Treated as no-change. Send `""` (empty string) to clear. |
| 3 | PATs are per-instance | Using a token from one instance against another → `HTTP 401 "User not found"` |
| 4 | `bucket` on a BigQuery `remote` table is display-only | Renaming `bucket` does not affect SQL path resolution; safe to rebrand freely |
| 5 | `restart_required` in the server-config response is **per-save, not constant** — it used to be a hardcoded `true` | The same response carries `sections_effect`, a `{section: "live" / "restart" / "deploy"}` map: `restart_required` is `true` iff some patched section is not `live`. Read `sections_effect` to see which one forced it. Sections resolved per request (`instance`, `theme`, `ai`, `mcp`, …) report `live` and need no bounce; sections built once at boot (`auth`, `chat`, `server`, `email`) or read by a separate process (`telegram`, `data_source` — the scheduler and workers keep the pre-save coordinates) report `restart`. `restart_targets` lists the processes those `restart` sections need bounced (`scheduler`, `worker`, `api`, `gateway` — the targets of `POST /api/admin/processes/restart`), empty when none of them can be restarted from here (`telegram`). Registry PUTs (description/bucket) are a different endpoint and always take effect immediately. |
| 6 | OpenAPI spec lives at `/openapi.json`, NOT `/api/openapi.json` | The latter returns 404 |
| 7 | **Package IDs are per-instance** (server-generated `pkg_*`). The same slug may have different IDs on dev vs prod. | Always look up the destination package by **slug**, never reuse a source-instance ID. Table IDs ARE stable across instances. |
| 8 | `POST /api/admin/data-packages` create response may omit fields that were persisted (`icon`, `color`, `cover_image_url` returned as `null` even though saved). | Don't trust the POST echo — `GET /api/admin/data-packages/{pkg_id}` to verify. |
| 9 | `slug` is immutable after create — sending it on PUT is at best a no-op, at worst rejected. | Drop `slug` from PUT payloads. Only include it on POST create. |
| 10 | **Registry GET exposes more fields than PUT accepts.** `grain`, `things_to_know`, `gotchas`, `pairs_well_with`, `sample_questions`, `platforms`, `partition_col`, `history` come back in `GET /api/admin/registry` but are NOT in `UpdateTableRequest` — a `PUT` carrying them silently drops them. | Write extended docs via `PATCH /api/admin/registry/{id}/docs` (§3.5); write per-column docs via `POST /api/admin/metadata/{id}` (§3.6). |
| 11 | **`register-table` derives the registry `id` from `name`** (lower-cased) — a passed `id` is ignored. This derivation fires at register (POST) ONLY. A later `PUT {"name":…}` renames the display name **in place without re-keying the id**. | Set `name` to the identifier you want as the id (e.g. `name: "Sales_Orders"` → id `sales_orders`). To fix casing afterward, `PUT` a lowercase `name` — id stays put. |
| 12 | **`name` must be a DuckDB-safe identifier** `^[a-zA-Z_][a-zA-Z0-9_]{0,63}$`. Hyphens or special characters → **HTTP 422** (generic check, fires first). For BigQuery remote tables, a space in `name` is not coerced — the BQ raw-name check rejects it with **HTTP 400**. BigQuery remote tables also require `bucket` (the dataset) — omitting it → HTTP 422. | Use an underscore identifier for `name`; pass `bucket` = BQ dataset on register. |
| 13 | **`DELETE /api/admin/registry/{id}` can return HTTP 500** for a table whose package was deleted out from under it (dangling membership). | Detach from packages first, or remove via the admin UI. |
| 14 | **Some builds echo list-type doc fields as JSON-encoded strings.** After a `PATCH .../docs`, `GET` may return `platforms` as `'["web"]'` (a string) instead of `["web"]` (a list). | Parse the field with `json.loads` when it comes back as a string before comparing. |
| 15 | **Transient 5xx (502/503/504) are routine**, especially under concurrent publishes. A single failed call is NOT a signal that the content is wrong. | Retry with exponential backoff (e.g. 4 attempts at 1/2/4s). |
| 16 | **Prod redeploys may wipe all admin catalog state** — packages, extended docs, covers, memberships are re-seeded from the bundled default. Dev deploys typically persist state; prod deploys on some configurations don't. | All content should live in a version-controlled presentation layer and be re-applied via a publish pipeline after each deploy. Anything published only by hand is lost on the next prod redeploy. |
| 17 | **`status` has four allowed values**, not two. | `status` accepts four values: `prod`, `poc`, `coming-soon`, `draft`. |

---

## 7. End-to-end recipes

### 7.1 Onboard a new BigQuery table into an existing package

```bash
PAT=<your-personal-access-token>
BASE="https://{your-instance}"

# 1. Register the physical table
curl -s -X POST "$BASE/api/admin/register-table" \
  -H "Authorization: Bearer $PAT" -H "Content-Type: application/json" \
  -d '{
    "name": "new_table",
    "source_type": "bigquery",
    "source_table": "new_table",
    "bucket": "analytics",
    "query_mode": "remote",
    "description": "What it is + when to use it."
  }'
# id derives from `name`; source_table is BARE + bucket=dataset (§3.2/§3.4 rules)

# 2. Attach it to a package (look up pkg_id by slug first — see Gotcha #7)
curl -s -X POST "$BASE/api/admin/data-packages/pkg_xxxxxxxxxxxxxxxx/tables" \
  -H "Authorization: Bearer $PAT" -H "Content-Type: application/json" \
  -d '{"table_id": "new_table"}'
```

### 7.2 Mirror packages between instances (slug-keyed, idempotent upsert)

Because package IDs are per-instance (see Gotcha #7), you cannot copy
`pkg_*` IDs across environments. The reliable pattern is:

1. Read the source list and the destination list.
2. Index the destination by `slug`.
3. For each source package: if its slug exists on the destination → `PUT` (update),
   otherwise → `POST` (create).
4. Mirror table memberships separately by calling
   `POST /api/admin/data-packages/{dest_pkg_id}/tables` with the same `table_id`s
   (table IDs ARE stable across instances).

Direction-agnostic recipe:

```python
import json, subprocess

PAT_SRC  = "<source-instance-token>"
PAT_DST  = "<destination-instance-token>"
SRC_BASE = "https://dev.{your-instance}"
DST_BASE = "https://{your-instance}"

COPY_FIELDS = [
    "name", "description", "long_description", "icon", "color",
    "cover_image_url", "status", "category", "owner_name", "owner_team",
    "tags", "when_to_use", "when_not_to_use", "example_questions",
]   # NOTE: `slug` deliberately excluded — it's set on create only (Gotcha #9)

def call(method, url, pat, body=None):
    cmd = ["curl", "-s", "-X", method, url,
           "-H", f"Authorization: Bearer {pat}"]
    if body is not None:
        cmd += ["-H", "Content-Type: application/json", "-d", json.dumps(body)]
    return json.loads(subprocess.check_output(cmd, text=True))

src_pkgs = call("GET", f"{SRC_BASE}/api/admin/data-packages", PAT_SRC)
dst_pkgs = call("GET", f"{DST_BASE}/api/admin/data-packages", PAT_DST)
dst_by_slug = {p["slug"]: p["id"] for p in dst_pkgs}

for src_pkg in src_pkgs:
    slug = src_pkg["slug"]
    # Always GET the full source object — list endpoint may omit some fields
    full = call("GET", f"{SRC_BASE}/api/admin/data-packages/{src_pkg['id']}", PAT_SRC)

    if slug in dst_by_slug:
        dst_id = dst_by_slug[slug]
        payload = {f: full.get(f) for f in COPY_FIELDS}
        call("PUT", f"{DST_BASE}/api/admin/data-packages/{dst_id}", PAT_DST, payload)
    else:
        payload = {f: full.get(f) for f in COPY_FIELDS}
        payload["slug"] = slug
        resp = call("POST", f"{DST_BASE}/api/admin/data-packages", PAT_DST, payload)
        dst_id = resp["id"]
        # Gotcha #8: POST echo may be incomplete — GET to verify if needed.

    # Mirror table membership (table IDs are stable cross-instance)
    src_tables = [t["id"] for t in full.get("tables", [])]
    dst_after  = call("GET", f"{DST_BASE}/api/admin/data-packages/{dst_id}", PAT_DST)
    already    = {t["id"] for t in dst_after.get("tables", [])}
    for tid in src_tables:
        if tid in already:
            continue
        call("POST", f"{DST_BASE}/api/admin/data-packages/{dst_id}/tables",
             PAT_DST, {"table_id": tid})
```

### 7.2.1 Mirror table registry (descriptions + buckets)

Table IDs are the same across instances, so this is simpler — no slug indirection:

```python
for t in call("GET", f"{SRC_BASE}/api/admin/registry", PAT_SRC)["tables"]:
    if t.get("source_type") != "bigquery":
        continue
    call("PUT", f"{DST_BASE}/api/admin/registry/{t['id']}", PAT_DST, {
        "description": t.get("description") or "",
        "bucket":      t.get("bucket"),
    })
```

---

## 8. OpenAPI / Swagger

| Path | Returns |
|---|---|
| `/openapi.json` | Full OpenAPI 3 spec |
| `/docs` | Swagger UI (HTML) |
| `/redoc` | ReDoc (HTML) |
| `/api/openapi.json` | **404 — common mistake** |

Grep the OpenAPI spec for new endpoints:

```bash
curl -s "https://{your-instance}/openapi.json" \
  -H "Authorization: Bearer $PAT" | \
  python3 -c "
import json, sys
spec = json.load(sys.stdin)
for path, methods in spec['paths'].items():
    for m in methods:
        if m in ('get','post','put','delete','patch'):
            print(f'{m.upper():6s} {path}')"
```

---

## 9. Endpoint inventory

Generated from `app.openapi()['paths']` at build time. Every `/api/*` path in the
running application appears here exactly once. This is the list `tests/test_api_docs_coverage.py`
checks against.

### `/api/admin/registry` — Table registry

- /api/admin/registry
- /api/admin/registry/rebuild
- /api/admin/registry/{table_id}
- /api/admin/registry/{table_id}/docs
- /api/admin/registry/{table_id}/policy/preview
- /api/admin/registry/{table_id}/policy/preview-groups
- /api/admin/registry/{table_id}/policy/preview-matrix
- /api/admin/registry/{table_id}/policy/columns
- /api/admin/registry/{table_id}/policy/compile
- /api/admin/registry/{table_id}/policy/revisions

### `/api/admin/register-table` — Table registration

- /api/admin/register-table
- /api/admin/register-table/precheck

### `/api/admin/metadata` — Per-column metadata

- /api/admin/metadata/{table_id}
- /api/admin/metadata/{table_id}/push

### `/api/admin/data-packages` — Data packages

`POST /api/admin/data-packages/builder/turn` (admin) runs one turn of the
package drawer's conversation and returns `{reply, patch, suggestions}`. It
**writes nothing, and has no `apply` flag at all** — creating a package writes
grants, so a turn only ever proposes into the open drawer and the admin
presses Create having seen the access matrix they are about to write. Unlike
the two builder-turn endpoints under `/api/store` and `/api/agents`, the
candidate lists are fetched server-side rather than accepted from the caller:
the worst case here is a group, so the set of grantable groups is the
server's answer. Proposed table and group ids are validated against it, and a
fabricated one is dropped rather than corrected.

- /api/admin/data-packages
- /api/admin/data-packages/builder/turn
- /api/admin/data-packages/{pkg_id}
- /api/admin/data-packages/{pkg_id}/restore
- /api/admin/data-packages/{pkg_id}/tables
- /api/admin/data-packages/{pkg_id}/tables/{table_id}
- /api/admin/data-packages/{pkg_id}/tools
- /api/admin/data-packages/{pkg_id}/tools/{tool_id}

### `/api/admin/server-config` and `/api/admin/configure` — Instance configuration

- /api/admin/server-config
- /api/admin/server-config/overlay
- /api/admin/server-config/overview
- /api/admin/server-config/history
- /api/admin/server-config/connection-tests
- /api/admin/server-config/settings
- /api/admin/configure

### `/api/admin/processes` — Restart Agnes's own processes (spec 2026-09-29)

- /api/admin/processes/restart
- /api/admin/processes/restarts
- /api/admin/processes/restart-signal
- /api/admin/processes/restarts/{request_id}/ack

  `POST /api/admin/processes/restart` `{target, lane?}` asks every process
  serving `target` (`scheduler`, `worker`, `api`, `gateway`; `lane` =
  `heavy`/`light`/`extraction`/`agent`, only with `worker`) to restart itself. It only
  records the request and answers `202 {request, affects_serving_process}`;
  each addressed app process sees it within ~10 s, acks it in the row and
  shuts down the way `docker stop` does (graceful SIGTERM, worker drain, a
  hard exit 60 s later by default), and its container's restart policy
  starts it again. The scheduler polls `GET /api/admin/processes/restart-signal?target=scheduler&after=<id>`
  once per tick and acks through `POST /api/admin/processes/restarts/{request_id}/ack`.
  A process that is not its container's main process (PID 1) declines, and
  acks `skipped_unsupervised`. On a single-process instance `worker`, `api`
  and `gateway` all address the one app process. One request per
  `(target, lane)` per 120 s: `429 restart_cooldown` with `Retry-After`.
  `GET /api/admin/processes/restarts?limit=` returns recent requests with each
  process's ack and the answering process's roles. All four are admin-only,
  Postgres-only (typed `501` on the frozen DuckDB backend). CLI: `agnes admin
  process restart <target> [--lane] [--yes]`, `agnes admin process restarts`.
  Audit: `process.restart.request`, `process.restart.ack`. No MCP tool.

### `/api/admin/uploads` — File uploads

- /api/admin/uploads/cover-image

### `/api/admin/discover-tables` and `/api/admin/discover-and-register` — Table discovery

- /api/admin/discover-tables
- /api/admin/discover-and-register

### `/api/admin/service-accounts` — Service accounts (issue #1534)

Postgres-only (A3 ratchet — 501 on a DuckDB-backed instance). A service
account is a `users` row flagged `kind='service'`: a headless identity with
its own group grants and its own independently-revocable PATs, never an
interactive session and never Admin-group-eligible.

- `POST /api/admin/service-accounts` — create (`name`, `slug`); the row gets
  a synthetic `<slug>@service.local` address.
- `GET /api/admin/service-accounts` — list, with a per-account PAT summary
  (count, `last_used_at`, soonest `expires_at`).
- `POST /api/admin/service-accounts/{service_account_id}/tokens` — mint a
  PAT FOR the account. Session-token-only (a PAT-authenticated admin gets
  403), same boundary as `POST /auth/tokens`. `scope` is `general` (the
  default), `bootstrap-analyst` or `telemetry`; any other scope is `400`.
  With super admin mode on, a service account that holds Transcript access
  or Audit log access is a
  protected account: minting for it and the `PATCH` below need a super admin
  (`403 super_admin_required`).
- `PATCH /api/admin/service-accounts/{service_account_id}` — body
  `{"active": bool}`; the same `users.active` flip
  `POST /api/users/{user_id}/deactivate` uses (deactivating stops every PAT
  the account holds; re-activation clears `deactivated_at`/`deactivated_by`).
- Revoking one of its tokens reuses the existing
  `DELETE /auth/admin/tokens/{token_id}` (admin-on-behalf already works
  there — no new endpoint).
- `PUT`/`GET /api/admin/service-accounts/{service_account_id}/artifact-audience`
  — the groups this account may serve `shared`-mode artifact live data to
  (wave 2 Task 4, spec §2.1/§2.3). Body `{"group_ids": [...] | null}`; `null`
  clears the account's authority to back an artifact at all, `[]` is a real,
  narrower "may serve no group". Checked by `app.artifacts.access.audience_ok`
  on every artifact data request and by the sharing API's `409
  audience_exceeded` refusal.

See [`docs/RBAC.md`](RBAC.md#service-accounts) for the identity model and
the guards (no interactive session, no Admin group, PAT-only minting).

### `/api/admin/users` — User management

With super admin mode on: `…/activity` needs Audit log access; `…/sessions` and `…/sessions/{session_file}/download` need Transcript access, and `…/sessions/download-all` also needs admin; `…/revoke-sessions` needs a super admin when the target is a protected account.

- /api/admin/users/{user_id}/activity
- /api/admin/users/{user_id}/effective-access
- /api/admin/users/{user_id}/library-preview
- /api/admin/users/{user_id}/memberships
- /api/admin/users/{user_id}/memberships/{group_id}
- /api/admin/users/{user_id}/knowledge-repository
- /api/admin/users/{user_id}/memory
- /api/admin/users/{user_id}/memory/summary
- /api/admin/users/{user_id}/revoke-sessions
- /api/admin/users/{user_id}/shares
- /api/admin/users/{user_id}/sessions
- /api/admin/users/{user_id}/sessions/download-all
- /api/admin/users/{user_id}/sessions/{session_file}/download

### `/api/admin/groups` — User groups

With super admin mode on, adding or removing members of `Admin`, `Super Admin` and any group that holds Transcript access or Audit log access (`…/members`, `/api/admin/users/{user_id}/memberships`), and renaming or deleting such a group, need a super admin (`403 super_admin_required`). The group name "Super Admin" is reserved, in any letter case, in both states: creating or renaming a group to it is `409`.

- /api/admin/groups
- /api/admin/groups/reach
- /api/admin/groups/member-search
- /api/admin/groups/{group_id}
- /api/admin/groups/{group_id}/members
- /api/admin/groups/{group_id}/members/{user_id}

### `/api/admin/super-admins` — Super admins

Only with the `super_admin` switch on (`access.super_admin_enabled` plus at least one email in `access.super_admins`); otherwise adding and removing answer 403. CLI `agnes admin super-admin list|add|remove`; deliberately not an MCP tool.

- /api/admin/super-admins — `GET` lists super admins and where each comes from (listed in `access.super_admins`, or a member added by a super admin); `POST {email}` adds an existing person (super admin only; `409 already_super_admin`).
- /api/admin/super-admins/{user_id} — `DELETE` removes the account's membership of the `Super Admin` group (super admin only; `404 not_a_super_admin` when it has none). An address listed in `access.super_admins` stays a super admin after it, because only the operator removes it from the list.

Gates with the mode on, each a `403` with a typed `detail` and each today's admin gate with the mode off: `super_admin_required` (server configuration and sign-in settings, system secrets, group sources, membership of protected groups, grants of the two rights, protected accounts, code on the server), `transcript_access_required` (the transcript surfaces: sessions, session analysis, conversation export, chat tail and debug, agent run transcripts, memory signals, view-as) and `audit_log_access_required` (activity feed, observability views, a person's activity, session-analysis audit). The routes are listed in their own sections; [`RBAC.md`](RBAC.md#what-a-content-admin-keeps-and-loses) has the whole table.

### `/api/admin/grants` — Resource grants

- /api/admin/grants — `POST {group_id, resource_type, resource_id, requirement?, scope?}`; `resource_id` is the resource's id (a data package's `pkg_…` id, not its slug). A `table`, `data_package`, `memory_domain`, `memory_item` or `recipe` id that does not exist answers `404 resource_not_found` on the Postgres backend, and a grant that already exists `409`.
- /api/admin/grants/{grant_id}
- /api/admin/grants/reconcile-everyone-scope
- /api/admin/grants:batch — `POST {items: [{op: "create", group_id, resource_type, resource_id, requirement?, scope?} | {op: "delete", grant_id}]}` (1–500 items), admin only; creating, changing or deleting a grant of `transcript_access` or `audit_log_access` needs a super admin and, while super admin mode is off, is refused for everyone (`super_admin_required`, as an item error in a batch). All or nothing: every item is checked as `POST /api/admin/grants` and `DELETE /api/admin/grants/{grant_id}` check it, plus `409 grant_exists` for a grant that already exists and `409 duplicate_in_batch` for an item repeated in the batch. When any item fails, nothing is written and the response is `422 {error: "grant_batch_refused", message, items: [{index, status, error, message}]}`. An MCP source's last-group rule (`409 member_access_last_group`) is checked against the groups left after the whole batch, so one batch can replace a source's only group. Otherwise the rows are written in one transaction (on the Postgres backend; the frozen DuckDB backend undoes the rows already written instead) and the answer is `200 {created: [Grant], deleted: [grant_id], follow_up_failed: [grant_id]}`; each item writes the same audit row as its single route, plus one `resource_grant.batch_applied` row for the batch. `follow_up_failed` lists grants whose row was written but whose follow-up work (share-request closing, MCP tool grants, Required installs) failed and was logged. On the Postgres backend, a create naming a `table`, `data_package`, `memory_domain`, `memory_item` or `recipe` id that does not exist writes nothing, and the first such create is listed as a `404 resource_not_found` item of the `422` refusal. A write that loses a race to another change writes nothing and answers `409 grant_batch_conflict`. CLI `agnes admin grant batch FILE`.

### `/api/admin/access-overview` — Access overview

- /api/admin/access-overview — each group carries `display_name`, the name to show: a Google-synced group's email with the instance's group prefix and domain stripped and the first letter capitalised, any other group's `name`. With super admin mode on, the system groups `Admin` and `Super Admin` show `display_name` "Content admin" and "Super admin" (`name` stays the stored name), and `super_admin_only` is true on a group whose members only a super admin changes (`Admin`, `Super Admin` and any group holding Transcript access or Audit log access). The overview leaves out the `Super Admin` group and grants of the two rights for anyone who is not a super admin.

### `/api/admin/view-as` — Start a read-only view-as session (JSON)

- /api/admin/view-as — `POST {user_id, next?, return_to?}` with the web CSRF token in `X-CSRF-Token`, admin only (and, with super admin mode on, with Transcript access: `403 transcript_access_required`; a protected account can be viewed only by a super admin: `403 super_admin_required`), from an interactive browser session (a PAT or service token gets `403 view_as_requires_interactive_session`). Same checks, ticket cookie and `view_as.start` audit row as the `POST /admin/view-as` form; returns `{redirect}`, the internal page to open. `400 view_as_self` / `view_as_inactive_user`, `404` for an unknown user. No CLI command or MCP tool by design.

### `/api/admin/resource-types` — Resource type registry

Admin only. `transcript_access` and `audit_log_access` are listed only to a super admin, so with super admin mode off nobody sees them.

- /api/admin/resource-types

### `/api/admin/access/resources/{resource_type}/search` — Bounded grantable-resource search

- /api/admin/access/resources/{resource_type}/search

### `/api/admin/knowledge-digests` — Maintained digests CRUD (admin, K4)

- /api/admin/knowledge-digests
- /api/admin/knowledge-digests/{digest_id}

### `/api/jobs` — Job queue (wave-2B worker runtime)

- /api/jobs
- /api/jobs/{job_id}

Enqueue (`POST /api/jobs`), fetch (`GET /api/jobs/{job_id}`), and list
(`GET /api/jobs?status=&kind=&limit=`) jobs on the durable job queue
(`src/repositories/jobs.py`). `kind` must be registered in the server's
`JOB_KINDS` registry (`app/worker/registry.py`, populated by
`register_all_kinds()` at startup) — an unrecognized kind 400s with the
list of currently-registered kinds. Gated by `require_admin`, which also
accepts the scheduler's shared-secret bearer token
(`app/auth/scheduler_token.py`) since that token resolves to a synthetic
user in the `Admin` group. CLI: `agnes admin jobs enqueue|show|list`. MCP:
`admin_job_enqueue`, `admin_job_get`, `admin_jobs_list`. One kind,
`agent_response`, is registered CONDITIONALLY (only on a process with a
live chat manager) — background agent runs (`POST
/api/v1/agents/{slug}/responses`) therefore execute on gateway-colocated
workers, not on a worker-only replica in a role-split deployment.

### `/api/admin/analytics/migrate` — DuckLake analytics-backend migration (wave-2G)

- /api/admin/analytics/migrate

`POST` with `{"to": "ducklake"}` or `{"to": "legacy"}`. Validates
prerequisites (`to="ducklake"` only — the DuckLake extension is loadable
and the catalog is reachable, auto-repairing a missing catalog database
on an existing Postgres volume) and enqueues an `analytics-migrate` job
(`app/worker/kinds.py`, HEAVY lane) that rebuilds the named target
backend from the on-disk extracts tree, via
`SyncOrchestrator.migrate_to_backend`. Returns 202 with a `job_id` to
poll via `GET /api/jobs/{job_id}`; 400 with the full list of unmet
prerequisites; 409 if a migration is already in flight. Never flips
`analytics.backend` in config — see `docs/DEPLOYMENT.md`'s DuckLake
section for the full operator flow. CLI: `agnes admin analytics migrate
--to <target>`. MCP: `admin_analytics_migrate`.

### `/api/admin/mcp-catalog` — one-click MCP catalog (#2828)

- /api/admin/mcp-catalog

Read-only, admin-gated. The catalog of popular MCP servers (GitHub, Slack,
Linear, Keboola's own regional endpoints, …) that the MCP sources admin page
offers as one-click "Connect" cards, merged with which entries are already
connected (matched against registered `mcp_sources` rows by endpoint URL —
see `src/mcp_catalog.py`). Connecting itself still goes through the existing
`/api/admin/mcp-sources` create/secret/oauth endpoints below, just pre-filled.

### `/api/admin/mcp-sources` — MCP source management

`auth_secret_env` on an `http` or `sse` source must name an allowlisted variable (the data-source credentials such as `KBC_STORAGE_TOKEN`, `DATABRICKS_TOKEN`, `SHAREPOINT_*`, `SNOWFLAKE_*`, and names the operator adds with `AGNES_CONFIG_SECRET_ENVS`). Any other name is `422` on create, on `preview-introspect`, and on an update that repoints the `url` or changes the field, because the variable's value is sent to the host the source points at. This applies whether or not super admin mode is on, and to a super admin too; store the credential in the vault (`PUT …/{source_id}/secret`) instead. With super admin mode on, a `stdio` source (create, `preview-introspect`, switching a source to `stdio`, or changing what one launches) needs a super admin (`403 super_admin_required`); so does approving a stored `stdio` suggestion.

- /api/admin/mcp-sources
- /api/admin/mcp-sources/builder/turn
- /api/admin/mcp-sources/preview-introspect
- /api/admin/mcp-sources/{source_id}
- /api/admin/mcp-sources/{source_id}/classify
- /api/admin/mcp-sources/{source_id}/introspect
- /api/admin/mcp-sources/{source_id}/materialize
- /api/admin/mcp-sources/{source_id}/oauth/client
- /api/admin/mcp-sources/{source_id}/oauth/register
- /api/admin/mcp-sources/{source_id}/secret
- /api/admin/mcp-sources/{source_id}/test

### `/api/admin/mcp-tools` — MCP tool management

- /api/admin/mcp-tools
- /api/admin/mcp-tools/{tool_id}
- /api/admin/mcp-tools/{tool_id}/grants
- /api/admin/mcp-tools/{tool_id}/grants/{group_id}
- /api/admin/mcp-tools/{tool_id}/projection-map
- /api/admin/mcp-sources/{source_id}/grants
- /api/admin/mcp-sources/{source_id}/grants/{group_id}
- /api/admin/mcp-sources/{source_id}/member-access
- /api/admin/mcp-sources/{source_id}/instructions

`PUT …/mcp-tools/{tool_id}` is a partial update: only the fields in the body
change, so grants and the stored `input_schema` survive. `agnes admin mcp tool
update <tool_id>` is its CLI (`--mutating/--no-mutating`, `--enabled/--disabled`,
`--description` or `--description-file`, `--input-schema`). The `mcp_tool.update` audit row
records the changed field names (`changed_fields`) and the before/after of
`mutating`, never the description or schema text. The route has no MCP tool on
purpose: `mutating` gates approvals, so an agent must not be able to clear it.

`PUT …/mcp-tools/{tool_id}/projection-map` records which of a lister tool's
columns carry an app's id, URL and name; an empty body clears it and restores
the built-in guesses. It is separate from `PUT …/mcp-tools/{tool_id}` because
the choice is only makeable *after* a fetch has shown what the tool emits, and
because clearing has to be expressible. A named column is authoritative even
when its value is empty — falling back to a guess would make the mapping look
applied while a different column supplied the value. The Publish apps panel
(the MCP builder's apps section and `/admin/linked-apps`) offers the same
choice whenever a read skipped rows the guesses could not read, or while a
mapping is stored — one select per field over the columns the tool emitted,
`auto` keeping the guess — and reads the list again on save, so a hand-written
`PUT` is never required. It is an escape hatch, not a step: with no skipped
rows and no stored mapping there are no controls. A stored column the tool no
longer emits is shown as such rather than as `auto`. Moving the app id to
another column re-keys the apps: grants are keyed by slug and the slug is
derived from the id, so the old rows are hidden with their grants and the new
ones need granting again. The guesses themselves cover the Keboola MCP
server's own column names (`configuration_id`, then `data_app_id`, for the id;
`deployment_url` for the URL), and when a lister carries no name column the
Keboola adapter derives one from the app's hosted URL
(`https://<slug>-<data_app_id>.hub.<stack>`, the shape seen on live projects).
That name is lossy: lowercase, punctuation gone.

`GET …/mcp-sources` and `GET …/mcp-sources/{source_id}` carry `last_check`
(`available`, `checked_at`, `outcome` — `reachable`, `unreachable`,
`timeout`, `auth_rejected` or `endpoint_error` — `ok_at`, and `error` with
`at`, `phase`, `class`, `http_status` and a scrubbed `message` of at most 200
characters; the error is kept after a later success) and `created_by`
(`kind` `user`/`agent`/`system`, `id`, `display`, `label`, and `funded_by`
for a purchased source; `null` when unknown). Every real call to a source
records the outcome; a failure of a personal or agent credential, a refusal
before dialing, and a cancelled call do not. `available` is `false` on the
DuckDB app-state backend, never a 501. `POST …/mcp-sources/{source_id}/test`
returns `checked`, `blocked_reason` (`url_policy`, `disabled`,
`missing_credential`, `credential_unreadable`) and the fresh `last_check`.
When the calling admin's own credential for a per-user source cannot be read,
the test is not run (`credential_unreadable`), and introspect and classify
answer `403` instead of probing under the source's shared credential.

`POST …/mcp-sources/{source_id}/grants` grants a group **every** tool registered
under one source, and `DELETE …/grants/{group_id}` revokes the set. Per-tool
grants suit an upstream curated a few tools at a time; a connected Keboola
project registers around forty at once, and granting those one page at a time is
the friction the chat-tools switch exists to remove. Idempotent per tool, refuses
(409 `no_tools_registered`) rather than reporting success over a source with no
tools, and returns `granted` / `already_granted` / `total` separately — "granted
0 of 37" and "granted 37 of 37" are different news. CLI: `agnes admin mcp source
grant <src> --group <id> [--revoke]`. Not MCP-exposed: a tool an agent can call
that widens which tools a group may call is a privilege-escalation seam.

`PUT …/mcp-sources/{source_id}/member-access` enables a source for groups:
body `{group_ids, allow_writes}`. It replaces the source's `mcp_source` grants
with exactly those groups, grants them every enabled tool (write tools only
when `allow_writes` is true), and keeps doing so for tools found later — the
first time a member stores a token or completes an OAuth sign-in, Agnes lists
the source's tools under that member's credential and registers the new ones.
Discovery only adds: it never re-enables a disabled tool or changes an existing
one. A tool whose name is already an Agnes tool's (`get_issue`, for example) or
already exposed by another tool is registered as `<source name>_<tool name>`;
one with no free name is skipped and logged. Member Access grants a tool when it arrives (found on a connect,
registered with `POST /api/admin/mcp-tools`, or re-enabled) and a group when it
joins (here, or with `POST /api/admin/grants` on the `mcp_source`); a per-tool
grant an admin edits or revokes afterwards stays as edited until the next `PUT`
of Member Access, which re-applies the rule to every tool. Removing a group on
`/admin/access` removes its tool grants on the source too, and the last group
cannot be removed there (409 `member_access_last_group`): with no group left the
source would be visible to everyone. Members of those groups see the source on My connections and may connect
before any tool exists. The response reports the access, the tool grants
`added` / `updated` / `removed`, and whether tools were listed now. `GET`
reads it; `DELETE` stops granting future tools and keeps grants already
written. Postgres only (typed 501 on the DuckDB app-state backend). CLI:
`agnes admin mcp source member-access show|set|clear <src>`. Not MCP-exposed,
for the same reason as the source-wide grant.

`GET …/mcp-sources/{source_id}/instructions` shows the MCP Source instructions:
the text the source's server sent in its initialize reply at the last
connection whose text differed (`received_text`, cleaned of control characters
and kept to its first 4000 characters; `received_chars` is the length it had,
`truncated` says it was cut), its `received_sha`, and the approved text the
model receives (`approved`, `approved_is_current`; `approved_text` only while it
differs from the received text, with `approved_at` and `approved_by`). Agnes
records it whenever it connects to the source (a test, an introspection or a
forwarded call). `PUT` with `{received_sha}` approves the received text,
naming exactly the text the admin reviewed: `409 instructions_changed` when the
source has sent different text since, `404 instructions_not_received` when it
sent none. `DELETE` (204) stops delivering it and keeps the received text. A change
upstream is recorded and waits for a new approval while the approved text stays
in use. Changing the source's transport, url, command, arguments or environment drops its
received and approved text, since they came from the old server. All three answer `404` while the `mcp_source_instructions` switch is
off. Postgres only (typed 501 on the DuckDB app-state backend). CLI:
`agnes admin mcp source instructions show|approve|revoke <src>`. Not
MCP-exposed: approving text that is then sent to models is a person's decision.

`POST /api/admin/mcp-sources` gives a new source Member Access as it is
created, with write tools off. An OAuth source gets it for **Everyone**; the
optional body field `member_access_group_ids` names the groups instead and
also works for a source that is not OAuth. The groups are checked before the
source is written, so an unknown group (404 `user_group_not_found`) creates
nothing, and the field answers the typed 501 on the DuckDB app-state backend.
Without the field, a source that is not OAuth, a Purchased Access source, or
any source on the DuckDB backend gets only the default Everyone `mcp_source`
grant. Sources registered earlier are not changed.

### `/api/admin/memory-domains` — Knowledge domain management (admin)

- /api/admin/memory-domains
- /api/admin/memory-domains/{domain_id}
- /api/admin/memory-domains/{domain_id}/restore

`POST /api/admin/memory-domains` creates an empty domain and returns `{id}`; it
no longer takes `content` / `content_title` (no seeded first item). Items enter
a domain only through an approved proposal (`PATCH
/api/memory/proposals/{proposal_id}` with `domain_ids`). The per-domain item
routes `POST /api/admin/memory-domains/{domain_id}/items` and `DELETE
/api/admin/memory-domains/{domain_id}/items/{item_id}` were removed with the
legacy store. `GET /api/admin/memory-domains/{domain_id}` lists the
domain's active items as `{id, title, status, revision, disputed}`.

### `/api/admin/memory-domain-suggestions` — Domain suggestion review (admin)

- /api/admin/memory-domain-suggestions
- /api/admin/memory-domain-suggestions/count-pending
- /api/admin/memory-domain-suggestions/{sid}/approve
- /api/admin/memory-domain-suggestions/{sid}/reject

### `/api/admin/authoring-suggestions` — Authoring studio suggestion review (admin)

Generic non-admin suggestion queue for the authoring studio (data-package / mcp /
marketplace / corporate-memory). Non-admins submit a proposed create payload from
the `/admin/studio/{domain}` builder; admins approve/reject (guarded state
transitions — turning an approved suggestion into the real resource is a deferred
follow-up that must re-validate through the domain endpoint, never replay).

The Studio is **hidden by default** since the admin cleanup (`studio.enabled` /
`AGNES_STUDIO_ENABLED`), and these endpoints answer `403` while it is off. See
[feature-flags.md](feature-flags.md).

- /api/studio/domains — read-only summary (slug/title/subtitle) backing the
  `/admin/studio` landing page's card grid
- /api/studio/suggestions
- /api/studio/suggestions/mine
- /api/admin/authoring-suggestions
- /api/admin/authoring-suggestions/{sid}/approve
- /api/admin/authoring-suggestions/{sid}/reject

### `/api/admin/metrics` — Metric definitions (admin)

- /api/admin/metrics
- /api/admin/metrics/import
- /api/admin/metrics/{metric_id}
- /api/admin/metric-owners/{metric_id}

`POST /api/admin/metrics` never accepts `source`: it stamps `manual`, and a
request carrying the field is refused with 422. `POST /api/admin/metrics/import`
takes one or more `file` parts whose filenames may carry a directory
(`revenue/mrr.yml`); a metric with no `category` takes that directory, the same
rule as `agnes admin metrics import`. `mode=upload` (default) stamps
`web_upload`; `mode=directory` stamps `yaml_import`, reads only
`<dir>/<file>.yml` parts and is the only mode that accepts `prune` and
`source_ref`. `dry_run` writes nothing. The response lists `added`, `updated`,
`adopted`, `deleted`, `unreadable` and `skipped` metric ids and filenames.

`PUT /api/admin/metric-owners/{metric_id}` takes `{"owner": "<email or user id>"}`
and assigns (or replaces) the metric's owner, an active user; `DELETE` removes
it and keeps existing approvals. Both audit as `metric.owner_assign` /
`metric.owner_remove`. Postgres app-state only: on the DuckDB backend they answer
a typed `501 requires_postgres_backend`.

### `/api/admin/recipes` — Recipe management (admin)

- /api/admin/recipes
- /api/admin/recipes/{recipe_id}
- /api/admin/recipes/{recipe_id}/restore

### `/api/admin/observability` — Observability views

With super admin mode on, `facets`, `kpis` and `views` need Audit log access (`403 audit_log_access_required`): reads need only the right, saving or deleting a view also needs admin. With the mode off they are admin-only. The OTLP headers route under this prefix is a system secret (super admin only while the mode is on).

- /api/admin/observability/facets
- /api/admin/observability/kpis
- /api/admin/observability/views
- /api/admin/observability/views/{view_id}

### `/api/admin/adoption` — Adoption dashboard (admin)

- /api/admin/adoption/kpis
- /api/admin/adoption/series
- /api/admin/adoption/top-skills
- /api/admin/adoption/top-users
- /api/admin/adoption/users/{user_id}/kpis
- /api/admin/adoption/users/{user_id}/series
- /api/admin/adoption/users/{user_id}/top-skills
- /api/admin/adoption/users/{user_id}/top-tools

### `/api/admin/dashboard` — Admin dashboard signals (admin)

- /api/admin/dashboard/overview

  The setup chain (ordered steps with facts, health and the next action) and
  the "Needs you" approval queues of the `/admin` dashboard, both cheap repo
  counts resolved on every call. `setup` is null only when the whole chain
  failed to build. Admin-only.

- /api/admin/dashboard/signals

  The "Needs fixing" zone of the `/admin` dashboard — failed syncs, broken
  marketplace syncs, and tools erroring above threshold. Fetched by the page
  after first paint rather than rendered inline, because these read the
  unbounded `sync_history` / `usage_events` tables;
  memoised behind a short process-local TTL. Clear signals are OMITTED rather
  than returned at `count: 0`, so an empty `signals` array is the healthy
  state. A signal whose resolver raised comes back with `failed: true` so a
  broken check never reads as all-clear. Admin-only.

### `/api/admin/reports` — Marketplace usage digest (admin)

- /api/admin/reports/marketplace-digest

  One consolidated, report-shaped JSON payload for an external rendering
  pipeline (e.g. an n8n workflow). `?period=daily|weekly[&date=YYYY-MM-DD]`.
  Returns headline KPIs (with prior-period deltas), a per-day trend series,
  usage by source, top items, rising/falling movers, failures,
  installs/adoption, zero-usage curated plugins, and per-marketplace sync
  health. Admin-only; PAT-gated for headless callers.

### `/api/admin/telemetry` — Query telemetry

- /api/admin/telemetry/ask
- /api/admin/telemetry/chat-cost
- /api/admin/telemetry/export
- /api/admin/telemetry/facets
- /api/admin/telemetry/feedback
- /api/admin/telemetry/kpis
- /api/admin/telemetry/llm-calls
- /api/admin/telemetry/llm-cost
- /api/admin/telemetry/next-actions
- /api/admin/telemetry/prune
- /api/admin/telemetry/query
- /api/admin/telemetry/reprocess
- /api/admin/telemetry/summary
- /api/admin/telemetry/web-journeys

  `llm-cost`, `llm-calls` and `feedback` are the LLM observability read
  surfaces (design 2026-09-08): cross-workload cost grouped by workload /
  agent / user / model / purpose, the underlying `llm_calls` detail rows for
  one session/turn/job/user, and the chat-turn thumbs feedback queue. All
  three are admin-only, Postgres-backed only (typed `501
  requires_postgres_backend` on the frozen DuckDB app-state backend), and
  mirrored by `agnes admin telemetry llm-cost|llm-calls|feedback`.

  `GET /api/admin/telemetry/web-journeys?window=1d|7d|30d` (default `7d`) is
  the read side of client-measured web-chat journey timings (#2951 phase 1,
  see [`observability.md`](observability.md) → *Web journey metrics*):
  p50/p75/p95 duration plus mean long-task count, p95 long-task time and p75
  layout shift per journey (`chat_load`/`chat_new`/`chat_open`/
  `chat_first_token`). A journey with fewer than 5 samples in the window is
  still listed (its `n`) but its percentiles come back `null`, called out in
  `notes` rather than shown on a handful of points. Admin-only,
  Postgres-backed only (typed `501` on the frozen DuckDB backend), mirrored
  by `agnes admin telemetry web-journeys`.
### `/api/admin/conversations/corpus` — Conversation corpus export (evaluation, design 2026-09-08 §3.12)

One COMPLETE record per chat session (every surface), for an evaluation pipeline —
the opposite shape from the telemetry above, which is one row per LLM call with
content capped. See [`observability.md`](observability.md) → *Conversation corpus
export* for the full field table, the content-export policy gate, and a pull example.

`GET /api/admin/conversations/corpus?since=&until=&surface=&agent_id=&format=jsonl|json&limit=&cursor=`
— admin-only (Transcript access with super admin mode on), Postgres-only (typed `501` on the frozen DuckDB backend), `since` required
(`400 since_required` without it), refuses `403 content_export_disabled` when the
instance's `observability.content_export` policy is off/basis-less/excludes workload
`chat`. Newline-delimited JSON by default (`format=json` for one array); keyset
cursor on `(last_message_at, id)`, `limit` at most 500, `X-Next-Cursor` header +
`next_cursor` in the JSON body. CLI: `agnes admin conversations export --since …
--out <file> [--json]`, following the cursor until exhausted. Audit action
`conversations.export` (read; params: window, count, `content_mode`, `placement`,
`delivery` — never content).

### `/api/admin/agents` — Agent governance (admin)

The read model and the two admin actions behind `/admin/agents`, the
cross-owner agent inventory. `GET /api/admin/agents` returns every agent on
the instance whoever owns it — owner and owner state (`active`,
`deactivated`, `missing`, `system`, `unknown`), reach relative to the owner,
the groups it is shared with and its live agent-token count — plus the
leaver counts the page's warning strip shows; audited as
`admin.agents_browse`.
`/api/v1/agents` is owner-scoped by design (an admin may read a foreign agent
there but every mutation answers 403 `agent_not_owned`); these are the admin's
own verbs, each audited under its own action (`agent.admin_tokens_revoke`,
`agent.admin_delete`). `POST …/revoke-tokens` kills every live agent PAT
minted for the agent and keeps the agent; `DELETE` is the owner's delete done
by an admin — soft-delete, token revocation, cascade, grant cleanup — and
refuses the seeded default agent (400 `default_agent_undeletable`) exactly as
the owner route does.

`POST /api/admin/agents/{agent_id}/transfer-ownership` with
`{"new_owner_user_id"}` hands the agent to another active person. The agent
keeps its configuration, schedules, memories and the groups it is shared
with; its slug is kept unless the new owner already uses it, in which case it
gets the next free one. Scope rows the old owner authorised are re-attributed
to the new owner, so the agent reaches only what the new owner can (rows an
admin granted it directly stay). Its webhooks are removed (they post to addresses the old
owner chose), live agent PATs are revoked and the new owner
gets an `agent_transferred` Inbox notice. Answers
`{agent_id, owner_id, owner_name, slug, previous_owner_id, revoked_tokens, shared_groups}`.
`400 default_agent_untransferable` / `system_agent_untransferable` /
`system_user_cannot_own`, `404 agent_not_found` / `user_not_found`,
`409 already_owner` / `user_inactive` / `agent_changed`. Audited as
`agent.admin_transfer`. CLI: `agnes admin agents transfer <agent_id> --to <id|email>`;
MCP: `admin_agents_transfer`.

`GET /api/admin/agents/{agent_id}/tools?user=<id|email>&surface=interactive|api`
is a read-only look at which passthrough tools a named person would have on
the agent, each with a fixed reason code when one is missing. It evaluates that
person's identity, never the admin's own, and has no execution path: no token,
session, upstream call or rate-limit allowance is used. Same sanitized body as
the person's own view, plus `evaluated_user_id`. `404 agent_not_found` /
`user_not_found`, `409 user_inactive` / `agent_not_runnable_by_user`. Audited as
`admin.agent_tools_inspect` (agent, person, surface, engine, outcome). The
answer covers both chat engines; on the Docker engine membership is the tool
list the sandbox's stdio server really registers (`source_name.exposed_name`,
so two connections may expose the same tool name), and every connected-service
tool needs approval on an `api` run. CLI:
`agnes admin mcp effective-tools <agent_id> --user <email|id>`; there is no MCP
tool.

- /api/admin/agents
- /api/admin/agents/{agent_id}
- /api/admin/agents/{agent_id}/revoke-tokens
- /api/admin/agents/{agent_id}/sharing-history
- /api/admin/agents/{agent_id}/share-preview
- /api/admin/agents/{agent_id}/tools
- /api/admin/agents/{agent_id}/transfer-ownership

### `/api/admin/sessions` — Session management (admin)

With super admin mode on, every route here needs Transcript access (`403 transcript_access_required`). Reads need only the right, so a holder who is not an admin reads; saving or clearing an annotation and saving or deleting a view also need admin. With the mode off the routes are admin-only.

`GET /list`, `/kpis` and `/facets` read `usage_session_summary`; `/search`
also reads the transcripts themselves. It matches the session id, the
session-analysis task label/summary, and then the file's own text — on
demand, never indexed — for the sessions the other filters select, and
reports what it could NOT read (`candidates`, `scanned`, `unsearched`,
`unreadable`, `complete`, `stopped`) so a bounded scan cannot pass for an
exhaustive one. `q` needs two characters. See
[`observability.md`](observability.md) → *Finding a session by what it was
about*.

`source` accepts `chat|cli|upload|telemetry` on `/list`, `/search` and `/kpis`. A row's `source` may also be `telemetry+upload` (one session that arrived as telemetry and as an uploaded file); `source=telemetry` matches it, `source=upload` does not. `/list` and `/search` rows carry `origin`, `source`, `client`,
`identity`, `subagent_tokens` and `os_type` (the client's `os.type` resource
attribute, `darwin`, `linux` or `windows`; `null` unless the session arrived as
telemetry and the client sent it). `transcript`, `download` and `search` read
a telemetry session from the session store when no file exists. The
`client-session-projection` job builds these rows from the received events.
An unassigned session is listed and counted by the sessions browser but is
excluded from adoption and digest reads, which require an owner.

`PUT`/`DELETE …/{username}/{session_file}/annotation` carry the one thing on
the page a person writes rather than a machine: tags, a note, a review state
and a good/bad call, with who/when. The PUT is **partial** — only the fields
in the body are written, and `null` clears a field where leaving it out
leaves it alone — so rating a session never drops somebody else's tags.
Postgres-only (`session_annotations`, 0138); a DuckDB instance answers the
typed `501`.

`GET`/`POST /views` and `DELETE /views/{view_id}` keep one admin's named
filter sets for this page. Saving a name that already exists **replaces**
that view. A view stores only the filters the page can apply (never the page
offset), and applying one lands on exactly what was saved — a key the view
omits goes back to its default, not to whatever the operator had open. Its
own table rather than a scope inside the audit page's saved views, whose one
`UNIQUE (user_id, name)` cannot tell the two pages apart. Postgres-only
(`session_saved_views`, 0144); a DuckDB instance answers the typed `501`.

- /api/admin/sessions/facets
- /api/admin/sessions/kpis
- /api/admin/sessions/list
- /api/admin/sessions/search
- /api/admin/sessions/views
- /api/admin/sessions/views/{view_id}
- /api/admin/sessions/{username}/{session_file}/annotation
- /api/admin/sessions/{username}/{session_file}/download
- /api/admin/sessions/{username}/{session_file}/transcript

### `/api/admin/session-analysis` — Conversation facet analysis (admin)

With super admin mode on, every route here needs Transcript access (`403 transcript_access_required`), except `/audit`, which needs Audit log access. Reads need only the right; `run`, `backfill/estimate`, `reextract`, `topics/refit` and the taxonomy edits and rebuilds also need admin. With the mode off the routes are admin-only.

Aggregates over `session_facets` for the `/admin/session-analysis` page,
plus the management surface that page's strip drives. Postgres-only: on a
DuckDB app-state instance these answer a typed `501
requires_postgres_backend`.

`summary` groups conversations by the instance's discovered Conversation
Theme (`by_theme`) and Conversation Category (`by_category`, each row with its
`category_id`, `category_name` and parent `theme_id`/`theme_name`), read
through the `session_conversation_paths` view. Conversations without one
(the miscellaneous bucket, not yet assigned, or a Topic that has no Category
yet) form one row whose ids are `null`, shown as "Unplaced"; probes are never
in it. `taxonomy` says whether the breakdown can be read: `available` is false
until the instance has a named Category, and `reason` then gives the
clustering gate's reason (clustering off, the embeddings extra missing) or
says no topic refit has placed Topics in Categories yet. Until then
`category=__unplaced__` matches every analysed conversation, as the single
`null` row does. A name matches every Category that carries it; the page
always filters by id.

`audit` runs the Stage-1 quality checks — the share of verdicts the model
was unsure of, the share that contradict the sentiment the same extraction
produced, the share `unplaced` (the conversations in `summary`'s Unplaced
row: no Conversation Category, probes excluded; counted only once the
taxonomy is available, which `audit` reports as `taxonomy` too), and the share
resting on the model's unaided opinion rather than user feedback or a
recorded error. It answers whether the aggregates are worth reading, which
is a different question from what they say. `tools` sums tool usage across
analysed conversations.

Each row `facets` returns carries a `flags` list naming the audit checks it
trips, evaluated by the same conditions `audit` counts with — so a caller
never has to re-derive them and cannot disagree with the counts. `flag`
narrows a request to one check, or `any` for the union.
Each row also carries `agent_id`, the agent profile that drove the
conversation (`null` for a plain chat or an analyst upload), and `agent_id` narrows a request to one agent.
Each row carries its path too: `placement` (`placed`, `unplaced` or `probe`),
`topic_id`/`topic_name`, `category_id`/`category_name` and
`theme_id`/`theme_name`. `category` narrows a request to one Conversation
Category, matched by id or by name (case-insensitive); `__unplaced__` selects
the analysed conversations with none, probes excluded. The same `category`
parameter on `/api/admin/sessions/list`, `/search` and `/kpis` (`agnes admin
sessions … --category`) means the same thing, and a session's `outcome` there
carries the Category as `category` (its name) and `category_id`.

`status` reports whether the feature is on, which model actually resolved
(a blank `session_analysis.model` inherits `ai.model`), the enabled corpora,
the cadence, and the current row count. `run` processes one batch now
instead of waiting for the schedule — it takes the same per-processor lock
as the scheduled pass and honours the same batch caps, so it cannot
double-spend against a tick already in flight. It costs one LLM call per
conversation processed.

`prompt-disclosure` (TEAG-37) returns the current extraction system prompt
and the four closed vocabularies (task categories, outcome types, failure
types, sentiments), read straight from in-process constants and
version-stamped with `prompt_version` — what the Audit view's "Prompt &
vocabularies" panel renders.

`facets/{source}/{thread_id}/extraction` (TEAG-37) reconstructs what
produced one row's facets: the clipped transcript exactly as extraction
would clip it today, alongside the stored facet values. It answers with one
of three states — `faithful` (transcript locatable and `prompt_version`
still current), `stale` (transcript locatable but the prompt has moved on
since this row was extracted — no prompt is rendered, since this row never
saw today's version), or `gone` (transcript no longer locatable, facets only).
`facets/{source}/{thread_id}/reextract` re-runs extraction for that one row
and upserts its `session_facets` row — the per-row counterpart to `run`
above, for a single `stale` row rather than a batch. It costs one LLM call.

The `topics` routes (design 2026-09-16) read/drive the clustering tier built
on top of `session_facets`. `GET topics` reports the active run, its topic
mix, drift, and the pending-embedding backlog with `available: false` and
zeroed fields — never an error — behind any of five gates (session analysis
off, clustering off, a degraded embedder, the `agnes[embeddings]` extra
missing, or a DuckDB app-state backend). `GET topics/{topic_id}` lists one
topic's member conversations, nearest-centroid first. `POST topics/refit`
enqueues a whole-corpus refit under the same idempotency key the automatic
assign job uses, so clicking it during an in-flight fit joins that run
rather than racing a second one. A refit is warm (it starts from the active
run's topics and keeps their ids) unless a cold one is due; `?cold=true`
asks for a cold refit from scratch and answers `{"status": "busy"}` when a
fit that is not cold is already queued or running. The run in `GET topics`
carries `fit_mode` (`warm` or `cold`). `GET summary` counts
probe and test conversations separately as `probes` and leaves them out of
every other total. `GET status` carries the same read-side
answer as `clustering: {available, reason}`, so a switched-on instance with
no topics says why.

The `taxonomy` routes (Session Analysis v2) read and curate the
Conversation Taxonomy: durable Conversation Themes, Categories and Topics
that survive refits. All are admin-only and Postgres-only (typed `501` on
DuckDB). While the `session_analysis_hierarchy` switch is off, every route
below, the reads, `taxonomy/health`, the edits and `taxonomy/rebuilds`,
answers `404 session_analysis_hierarchy_disabled` to any caller with
Transcript access, before the admin check of the edits and rebuilds (a
caller without Transcript access still gets `403`); `taxonomy/findings`
follows its own switch.
`GET taxonomy` returns `{run, placement, nodes}`: the active run,
how many analysed conversations have a Conversation Category (`placed`),
have none (`unplaced`, which includes a Topic with no Category yet) or are
`probe`, and
every active or dormant node with `level`, `parent_id`, `name`,
`description`, `name_pinned`, `status`, `conversations` and `health`: the
node's row from `GET taxonomy/health` below over the trailing `days`
(1–365, default 30), `null` for a retired or merged node, and `impact`:
corporate memory's impact under the node over the same window, the
`attributed` conversations that used a memory item and the `unattributed`
ones in the same Conversation Topics that used none, each with its
`_succeeded` count and `_success_rate` (`null` for a retired or merged node
and while `corporate_memory_v2` is off; the same shape as a row of
`GET /api/memory/impact`'s `topics`). `GET
taxonomy/nodes/{node_id}?limit=&days=` returns one node (any status, so a merged
or retired node stays readable) with its `path`, live `children` and up to
`limit` member `conversations` nearest the Topic centre first; it is
audited as `session_analysis.taxonomy.node_view`. The MCP tool
`admin_session_taxonomy` reads these routes with `limit=0` and never
returns member conversations. `GET
taxonomy/events?since=&until=&kind=&node_id=&limit=` lists taxonomy events
newest first; `kind` repeats, `since`/`until` are UTC days.

The writes each take effect in one transaction, write a taxonomy event
naming the admin as `actor_user_id`, and are audited as
`session_analysis.taxonomy.<verb>`. They answer `{node, changed}`, `404`
for an unknown node, `409` when a node is retired or merged or the target is
not active, and `422` for a wrong level. `POST
taxonomy/nodes/{id}/rename` `{name, description?}` renames and pins the
node, so the naming job never renames it. `POST .../move` `{parent_id}`
moves a Topic under an active Category or a Category under an active
Theme. `POST .../merge` `{into_id}` merges two nodes at the same level: the
node becomes `merged`, its live children move to the survivor, and its
conversations resolve to the survivor. `POST .../retire` retires the node
and clears its children's parent, so the conversations under it are
Unplaced until they are placed again: a retired Topic's by the next fit, a
retired Category's Topics by the next naming pass. `POST taxonomy/rebuilds` queues a
`session-taxonomy-name` job in rebuild mode that regroups the named,
unpinned Topics into Categories and Themes with the current ones in view,
keeps pinned nodes in place, and retires unpinned Categories and Themes it
leaves empty; it answers `{"status": "skipped", reason}` when clustering is
off, no run is active, or there are no Categories yet. A cold refit is
`POST topics/refit?cold=true` above.

`GET taxonomy/health?level=topic|category|theme&days=30` returns one
row per live Conversation Topic, Category or Theme at `level` (default
`topic`) over the trailing `days` (1–365, default 30), windowed on each
conversation's end. Each row carries `conversations` and distinct `users`,
`succeeded` and `success_rate`, `failures`, `behavioral_failures` and
`behavioral_share` (failures not marked technical), `failure_types` (count
per failure type), `signals` and `signals_per_conversation` per
organisational signal kind (`user_taught`, `user_corrected`, `source_gap`,
`knowledge_missing`), `knowledge_missing`, and `attributed_conversations` and
`attributed_share` (conversations a memory item was delivered to or
retrieved in). A conversation counts toward the node its row in
`session_conversation_paths` places it under, resolved at read time, so a
signal follows its conversation when Topics move or merge. Probes and
conversations outside every Topic count toward no node. At `category` and
`theme` level, `unplaced` carries the same health for the conversations in a
Topic with no Conversation Category, so the Category rows plus `unplaced` add
up to the Topic rows; a Category with no live Theme counts toward no Theme.
`unplaced` is `null` at `topic` level. Signals are the session-analysis
captures that are not withdrawn, limited to the latest complete prompt
version when the conversation has a complete capture. A node with nothing in the window is still listed, with zero counts
and `null` rates.

`GET taxonomy/findings?status=&kind=&level=&node_id=&limit=` lists Topic
Findings newest first: Conversation Topics and Categories that the daily
`session-topic-findings` job found with `low_success`,
`recurring_missing_knowledge` or `repeated_teaching` (conditions and
thresholds in [`docs/session-analysis.md`](session-analysis.md) → *Topic
Findings*). `status` (`open`, `acted`, `dismissed`, `resolved`) and `kind`
repeat; `level` is `topic` or `category`; `limit` is 1–1000 (default 200).
The answer is `{availability, counts, findings}`: `availability`
`{available, reason}` says whether the job runs (it needs
`session_analysis.findings.enabled` and Conversation Topics), `counts`
counts every finding by status and then kind, and each finding carries its
node (`node_id`, `node_name`, `level`, `parent_id`, `node_status`), `kind`,
`status`, `window_start` (the start of the window it was detected in),
`window_end` (the end of the latest window in which the condition held),
the `metrics` it was judged on and `evidence` (up to ten sample
conversation keys as `source/thread_id`, newest first), both frozen at
detection,
`proposal_id`, `detected_at`, `updated_at` and `dismissed_by`. Because
`evidence` names other people's conversations, the read is audited as
`session_analysis.finding.list_view`; the MCP tool
`admin_session_taxonomy` (`findings=true`) carries only node, kind, status
and window, never `metrics` or `evidence`. `POST
taxonomy/findings/{finding_id}/dismiss` dismisses an `open` or `acted`
finding and returns it, audited as `session_analysis.finding.dismiss`;
`404` for an unknown finding, `409` for one already dismissed or resolved.
Both routes answer `404` (`session_analysis_topic_findings_disabled`) while
the `session_analysis_topic_findings` switch is off, and the MCP tool then
reports `findings` as `{"available": false}`.

- /api/admin/session-analysis/summary
- /api/admin/session-analysis/facets
- /api/admin/session-analysis/status
- /api/admin/session-analysis/audit
- /api/admin/session-analysis/tools
- /api/admin/session-analysis/backfill/estimate
- /api/admin/session-analysis/run
- /api/admin/session-analysis/prompt-disclosure
- /api/admin/session-analysis/facets/{source}/{thread_id}/extraction
- /api/admin/session-analysis/facets/{source}/{thread_id}/reextract
- /api/admin/session-analysis/topics
- /api/admin/session-analysis/topics/{topic_id}
- /api/admin/session-analysis/topics/refit
- /api/admin/session-analysis/taxonomy
- /api/admin/session-analysis/taxonomy/nodes/{node_id}
- /api/admin/session-analysis/taxonomy/events
- /api/admin/session-analysis/taxonomy/nodes/{node_id}/rename
- /api/admin/session-analysis/taxonomy/nodes/{node_id}/move
- /api/admin/session-analysis/taxonomy/nodes/{node_id}/merge
- /api/admin/session-analysis/taxonomy/nodes/{node_id}/retire
- /api/admin/session-analysis/taxonomy/rebuilds
- /api/admin/session-analysis/taxonomy/health
- /api/admin/session-analysis/taxonomy/findings
- /api/admin/session-analysis/taxonomy/findings/{finding_id}/dismiss

### `/api/admin/activity` — Activity feed

With super admin mode on, these routes need Audit log access (`403 audit_log_access_required`); with it off they are admin-only.

- /api/admin/activity
- /api/admin/activity/health
- /api/admin/activity/sync

### `/api/admin/news` — News / announcements

- /api/admin/news/current
- /api/admin/news/draft
- /api/admin/news/preview
- /api/admin/news/publish
- /api/admin/news/unpublish/{version}
- /api/admin/news/versions
- /api/admin/news/versions/{version}

### `/api/news` — Published news

- /api/news — the latest published news for any signed-in user: `version`,
  `intro` and `content` (HTML, sanitized on save), `published_at`,
  `published_by`. 404 `news_disabled` while `features.news_enabled` is off,
  404 `news_not_published` before the first publish. Read by the `/news` page.

### `/api/admin/initial-workspace` — Initial workspace template

Admin-only (web UI at `/admin/initial-workspace`; no analyst CLI/MCP analogue); with super admin mode on, storing a repository token, or repointing a repository that already has one, needs a super admin. The same holds for a marketplace repository's token under `/api/marketplaces`.
`/sync` is the manual "Sync now" action (errors loudly when no repo is
registered). `/sync-if-configured` is the nightly-scheduler wrapper: it always
returns 200, short-circuiting to `{"skipped": true, "reason": "not_configured"}`
when no IWT repo is registered, so the nightly job is a no-op on instances
without one. Cadence is configurable via `SCHEDULER_INITIAL_WORKSPACE_SCHEDULE`
or `instance.yaml` `initial_workspace.sync_schedule` (default `daily 03:30`).

- /api/admin/initial-workspace
- /api/admin/initial-workspace/sync
- /api/admin/initial-workspace/sync-if-configured

### `/api/admin/welcome-template` — Welcome message template

- /api/admin/welcome-template
- /api/admin/welcome-template/preview

### `/api/admin/workspace-prompt-template` — Workspace prompt template

- /api/admin/workspace-prompt-template
- /api/admin/workspace-prompt-template/preview

### `/api/admin/prompts` — Managed prompts (admin, #622)

Unified admin surface for the install + workspace prompts (`kind ∈
install|workspace`), each with an explicit Git ⇄ Editor `source_mode` toggle.
Editor mode keeps the DB override editable; Git mode binds the prompt to a file
in the Initial Workspace Template clone. Backs the `/admin/prompts` page.
`iwt-files` (read-only) lists the repo-root-relative bindable files in the
synced IWT clone for the bind-git file picker.

- /api/admin/prompts/iwt-files
- /api/admin/prompts/{kind}
- /api/admin/prompts/{kind}/source
- /api/admin/prompts/{kind}/bind-git
- /api/admin/prompts/{kind}/preview
- /api/admin/agents/{agent_id}/prompt-binding
- /api/admin/agents/prompt-bindings

An agent profile's system prompt binds the same way (`GET`/`PUT`/`DELETE` on
`/api/admin/agents/{agent_id}/prompt-binding`, admin-only): `PUT` points it at
a file in the IWT clone, after which the prompt is read from the repo on every
spawn and the agent's owner gets `409 source_owned` from
`PUT /api/v1/agents/{id}`. Requires the Postgres app-state backend.

### `/api/admin/bigquery` — BigQuery diagnostics

- /api/admin/bigquery/test-connection

### `/api/admin/doctor` — deployment-gate & support diagnostics

`POST /api/admin/doctor/new-instance` (admin-only) runs the new-instance
deployment checks — `login-door`, `email-delivery`, `chat-grant`,
`agent-scope`, `app-state-backend`, `support-mirror`, `branding` — and returns
`{status, checks: [{name, status, audience, detail}]}` using the
`agnes diagnose` status vocabulary (`ok`/`warning`/`error`/`info`).
Optional body `{"email_to": "..."}` makes the email-delivery check send a
real test message through the same send path the login flows use. CLI:
`agnes admin doctor --new-instance`; the host-side siblings live in
`scripts/ops/post-deploy-smoke-test.sh`.

A URL that is set but is not a usable `https://` URL — wrong scheme, or no
host, or unparseable — counts as part-configured, not as configured: the
send path refuses it (`support_sender._refuse_cleartext` on the scheme, the
guarded transport on the host) rather than put the intake secret on the wire
in cleartext, so an instance with one mirrors nothing. The check is
structural only, never DNS: an unreachable host is an outage, not a
misconfiguration, and a deploy verdict must not swing on name resolution.

`support-mirror` is graded so that mirroring nowhere never marks a deploy:
an instance with none of `AGNES_SUPPORT_INTAKE_URL` /
`AGNES_SUPPORT_INTAKE_SECRET` / `AGNES_SUPPORT_CUTOVER_AT` set reports
`info`, one with all three reports `ok`, and only the half-configured state
— reports accepted, none forwarded, reporters told nothing is wrong —
reports `warning`, naming each missing variable and what it is for. Never
`error`, which the post-deploy smoke test maps to a FAIL of the whole gate.

`GET /api/admin/doctor/support` (admin-only) collects the redacted
support-bundle snapshot that feeds the server section of `agnes doctor`:
`build` (version/channel/image tag/commit), `schema` (backend + migration
verdict), `retrieval` (`hybrid`/`lexical_only`, the latter a loud
`warning`), `sync` (per-source rollup with the most recent failures),
`disk`, `process`, `kai_sandboxes` (the local chat sandbox gateway's
`{status, running, paused, stopped, max_total}` read from its `/e2b/readyz`:
`ok`, `warning` once running, paused and stopped together reach
`chat.kai_max_total_sandboxes`,
`info` when no gateway key is configured or the sidecar cannot be reached),
`support_mirror` (whether issue reports leave this
instance, and the `AGNES_SUPPORT_*` variables that stop them if not —
`{status, outbound_gap: [{variable, why}], inbound_configured}`, names and
fixed reasons, never values; its `status` is the same `ok`/`info`/`warning`
verdict the `support-mirror` deploy check grades, so the two cannot disagree
about one instance, and it is never `error` — that is reserved for a crashed
collector), and `secrets`
(env-var **presence booleans only — never values**). The two are
complementary: `secrets` says a secret is set, `support_mirror` says the
sender refuses it — a secret under the 32-character floor reads as present
in the first and is still named in the second. Each section is collected in
isolation, so a crashing collector reports itself instead of failing the
request.

- /api/admin/doctor/new-instance
- /api/admin/doctor/support

### `/api/admin/keboola` — Keboola diagnostics

- /api/admin/keboola/test-connection

### `/api/admin/data-sources` — Source catalog discovery

Admin-only, read-only browse of a configured source's catalog, for the
"Add data source" wizard's table picker. Keyed on `source_type` rather than a
connection id, because the sources that need it have no connection record — their
coordinates live in `data_source.<name>` (instance.yaml / `/admin/server-config`).
Snowflake today; Keboola keeps its per-connection listing below.

- /api/admin/data-sources/{source_type}/tables

`GET …/{source_type}/tables` attaches, reads `information_schema.tables` and
detaches — no extract is written and no registry row touched (registration stays
`POST /api/admin/register-table`). Optional `?schema=` narrows to one schema.
Returns `{source_type, database, schemas: [{name, tables: [{name, table_type}]}]}`.
400 when the source type is not browsable, when the source is not configured, or
when the resolved host is outside `AGNES_REMOTE_ATTACH_HOST_ALLOWLIST`; 502 when
the driver or catalog query fails — never an empty listing, which would read as
"the account has no tables".

### `/api/admin/source-connections` — Named source connections (multi-project Keboola, #731)

Admin-only CRUD for named data-source connections. Enables multiple Keboola projects
per Agnes instance. Each connection stores a `stack_url` and a vault-backed token.
Tables in `table_registry` can be pinned to a specific connection via `connection_id`.
`GET …/{connection_id}/tables` lists the project's buckets with nested tables (admin-UI
discovery helper for the /admin/data-sources add-project wizard, #755).

**BigQuery enforcement mode.** A `bigquery` connection carries
`config.enforcement_mode` (`service` or `passthrough`; unset is `service`), and
every BigQuery row in the responses has a top-level, resolved
`enforcement_mode`. `POST` takes it inside `config`; `PUT` takes it inside
`config` or as a top-level `enforcement_mode` (not both, `422`; a top-level
value on a non-BigQuery connection is `422`), and a `PUT` without it keeps the
stored value. A write that would make a table passthrough answers
`409 passthrough_blocked_by_materialized` (`tables`) or
`409 passthrough_blocked_by_ducklake_file_catalog`; on the DuckDB app-state
backend it answers `501 requires_postgres_backend`. A create, update, delete,
promotion or demotion that would move any table from passthrough to service
answers `409 enforcement_mode_would_widen` with the `tables`, writing nothing,
until it is resent with `confirm_widen: true` in the body (`DELETE`:
`?confirm_widen=true`). A write made while another BigQuery enforcement change
is being saved answers `409 enforcement_change_in_progress`; retry it. Details:
[`source-permissions.md`](source-permissions.md#changing-a-mode).

`POST …/{connection_id}/test` branches on the row's `source_type`: `keboola` verifies
the storage token against the stack, `snowflake` opens a session against the account
and reads one row of metadata, and every other type answers
`{"ok": false, "status": "unsupported", "detail": "connection test is not implemented
for <type> yet"}`. Failure is HTTP 200 with `ok: false` throughout; only an unknown
connection is a status code (404).

- /api/admin/source-connections
- /api/admin/source-connections/{connection_id}
- /api/admin/source-connections/{connection_id}/secret
- /api/admin/source-connections/{connection_id}/test
- /api/admin/source-connections/{connection_id}/tables
- /api/admin/source-connections/{connection_id}/chat-tools

`PUT/DELETE …/{connection_id}/secret` selects a slot with `kind`: `storage`
(default, the credential the source authenticates with), `master` (a Keboola
owner token, `keboola` only), or `passphrase` (a Snowflake key-pair private
key's passphrase, `snowflake` only). Each is per connection; see
`docs/DATA_SOURCES.md` → "Credential slots on a connection".

The type restriction is enforced on `PUT` only — storing a secret nothing will
ever read is a mistake worth a 400, while a `DELETE` of a slot that cannot
exist is a no-op, and refusing it would make idempotent cleanup something every
caller has to special-case by source type. `kind=passphrase` also accepts an
empty value on `PUT`, which is how a connection records "this key is not
encrypted" (the three slot states are in `docs/DATA_SOURCES.md`).

A connection response reports that slot as `passphrase_state`
(`absent` | `unencrypted` | `set`) — a boolean cannot carry three states —
alongside `has_passphrase_secret`, which is true only for `set`. An
undecryptable slot reads as `set`: something is stored, it simply cannot be
read, and calling it `unencrypted` would report the opposite of the truth.

`POST …/{connection_id}/chat-tools` lends the chat agent the connected project's
own upstream MCP tools (SQL, buckets/tables, search, semantic context): it derives
an `mcp_sources` stdio row from the connection, copies the connection's storage
token into the MCP vault, then **introspects the upstream and registers its tools**
as `tool_registry` passthrough rows — the agent's passthrough surface is built from
that table, so a source alone would give it nothing to call. `mutating` comes from
each tool's `readOnlyHint`; a tool the upstream does not annotate is recorded as
mutating rather than assumed safe. Exposed names are prefixed per connection, so
two projects' identically-named tools stay apart, and capped at 64 characters —
the tool-name limit model APIs enforce. Returns `tools_registered` plus
`tools_admin_only`, the number of registered tools recorded as mutating: the
passthrough policy gate refuses those unless the caller is an admin or one of
the caller's groups holds a grant with `allow_mutating=true` on that specific
tool (`POST /api/admin/mcp-tools/{tool_id}/grants` — schema v121; an agent
needs its owner's groups' grant, narrowed by connection scope, and, when someone
other than the owner drives it, that person's own groups' grant as well), and
on an upstream that annotates nothing that is all of them — the caller needs
to see that before promising analysts anything. A registration failure returns 502
and rolls back the previous chat-tools state; a failed local config write
propagates instead of being dressed up as an upstream problem.
A connection carrying `config.workspace_schema` passes it through as
`KBC_WORKSPACE_SCHEMA`, which is what makes a non-master (read-only) token able
to run `query_data` — with a master token Keboola creates the workspace itself,
so it stays absent.
`DELETE` removes both (idempotent), and deleting the connection itself does the
same. Keboola-only; 400 without a resolvable token — a source that connected
anonymously would fail every call at the far end instead. Enabling is idempotent
and re-running is how a rotated token reaches the derived source. The derived
source lands with **no** `tool_grants`, so nothing is exposed until an admin
grants the tools to a group. CLI: `agnes admin connection chat-tools [--disable]`.
Deliberately not MCP-exposed (credential-provisioning exemption, `CONTRIBUTING.md`).

### `/api/admin/source-pipelines` — Source-card pipeline strip (read-only)

Admin-only, read-only. Returns the per-source pipeline strip keyed by connection
id — `{connection_id: {tables, sync, semantic?, cost?, feeds, file_source?}}` —
which is the same fold `/admin/data-sources` inlines into its own HTML at render
time. It exists because every mutation on that page (the Add-tables wizard,
package creation, token saves, chat-tools toggles) happens over `fetch`, so the
baked strip went stale the moment the admin did anything: a card kept reporting
"Add the first tables → / Never synced / 0 packages" after two dozen tables had
been registered. The page re-reads this after each mutation and repaints the
card in place. No new data and no new authority — same admin gate as the page.

- /api/admin/source-pipelines

### `/api/admin/sharepoint/connections/{connection_id}` — SharePoint connect wizard (spec 2026-08-27 §13.2)

Admin-only surface behind the "connect → scope → share" file-source wizard on
`/admin/data-sources`. The SharePoint connection itself is an ordinary
`source_type=sharepoint` row through `/api/admin/source-connections` (tenant/
client id, certificate via vault secret or `config.cert_private_key_env`);
these three routes are the wizard's own steps 2/3.

`POST/DELETE …/manual-sites` is the other half of the `?site_url=` escape
hatch on `…/tree`: that browse resolves a named site but stores nothing, so
under `Sites.Selected` — where Graph 403-forbids enumeration — the wizard
forgot it on every reopen. The POST resolves and persists it on the
connection (`config.manual_sites`, idempotent on the resolved site id), the
DELETE (`?site_id=`) forgets it again.

`PATCH …/scopes/bulk` (2026-09 fix) flips `access_mode` (manual/mirrored) on
many of a connection's EXISTING scopes in one call — either
`source_scope_ids` (a list) or `all: true`. Never all-or-nothing: each
targeted scope is switched or reported `{"source_scope_id", "reason"}` in
`failed` independently (`missing_drive_id` when switching to `mirrored` a
scope with no `drive_id`). Switching mirrored -> manual deletes the ACL
sync's own sentinel-owned grants for that scope's collection, same as
`POST …/scopes`'s own `access_mode` transition. CLI:
`agnes admin sharepoint scope set-mode <id> --all|--scope <source_scope_id> --mode manual|mirrored`.

`PATCH …/acl-site-group-map` (2026-09 fix) replaces a connection's whole
SharePoint site-group (Owners/Members/Visitors, or custom) -> Agnes-group
mapping. SharePoint site groups are not enumerable through the app-only
Graph surface the connector uses, so ACL mirroring classifies them
`unhonored: site_group` and grants nobody unless mapped here — the mapped
Agnes group(s) are granted directly, never enumerated against the real
site group's membership. `400 invalid_group_id` for an unknown target
group. CLI: `agnes admin sharepoint acl map-site-group <id> --site-group
"<name>" --group <agnes_group_id> [--unmap]` (read-modify-write against the
whole map, so mapping a second site group never clobbers the first).

- /api/admin/sharepoint/connections/{connection_id}/tree
- /api/admin/sharepoint/connections/{connection_id}/tree/search
- /api/admin/sharepoint/connections/{connection_id}/manual-sites
- /api/admin/sharepoint/connections/{connection_id}/scopes
- /api/admin/sharepoint/connections/{connection_id}/scopes/bulk
- /api/admin/sharepoint/connections/{connection_id}/acl-site-group-map
- /api/admin/sharepoint/connections/{connection_id}/facts-graph-counts
- /api/admin/sharepoint/connections/{connection_id}/clone
- /api/admin/sharepoint/connections/{connection_id}/collections/consolidate
- /api/admin/sharepoint/connections/{connection_id}/shard-plan
- /api/admin/sharepoint/connections/{connection_id}/split-plan (deprecated)
- /api/admin/sharepoint/connections/{connection_id}/splits (deprecated)
- /api/admin/sharepoint/connections/{connection_id}/splits/merge
- /api/admin/sharepoint/connections/{connection_id}/certificate
- /api/admin/sharepoint/connections/{connection_id}/extract
- /api/admin/sharepoint/extraction/run-due
- /api/admin/sharepoint/connections/{connection_id}/webhook
- /api/admin/sharepoint/connections/{connection_id}/webhook/secret
- /api/admin/sharepoint/connections/{connection_id}/subscriptions/ensure
- /api/admin/sharepoint/connections/{connection_id}/subscriptions
- /api/admin/sharepoint/subscriptions/run-due
- /api/admin/sharepoint/anonymization/preview
- /api/admin/sharepoint/connections/{connection_id}/changes
- /api/admin/sharepoint/connections/{connection_id}/acl-snapshot
- /api/admin/sharepoint/connections/{connection_id}/acl-sync
- /api/admin/sharepoint/connections/{connection_id}/access
- /api/admin/sharepoint/connections/{connection_id}/access/walk
- /api/admin/sharepoint/connections/{connection_id}/access/membership-refresh
- /api/admin/sharepoint/users/{user_id}/membership-refresh
- /api/admin/sharepoint/connections/{connection_id}/access/acl-refresh
- /api/admin/sharepoint/connections/{connection_id}/access/consent-check
- /api/admin/sharepoint/connections/{connection_id}/subtree-sweep
- /api/admin/sharepoint/connections/{connection_id}/facts-extract
- /api/admin/sharepoint/connections/{connection_id}/facts/reset-no-claims
- /api/admin/sharepoint/connections/{connection_id}/facts/prune-excluded

`GET …/tree` browses the live Microsoft Graph folder tree one level per call
(no `site_id`/`drive_id` → sites; `site_id` alone → that site's document
libraries; `drive_id` → the drive's root children; `drive_id` + `item_id` →
that folder's own children, at any depth — TCRD-240) using the connection's
resolved certificate. `item_id` is structurally validated before it ever
reaches a Graph URL path segment, and is rejected (`422
item_id_requires_drive_id`) without a `drive_id`. A missing/unresolvable
certificate is a typed `409 sharepoint_cert_unresolved` (surface absence
rather than fail the crawl); a rejected/failed Graph call is a typed `502
sharepoint_graph_error`.

`?with_permissions=1` (default off) additionally probes each listed FOLDER
for `hasUniqueRoleAssignments` (batched via Graph's `POST /$batch`, capped
at 20 sub-requests per batch and at 200 folders per browse click) and adds
`unique_permissions: true|false|null` to each folder item — `null` covers
both "never probed" (beyond the 200-folder cap) and "the probe itself
failed", collapsed into one honest "unknown". This is an **advisory-only**
signal for the wizard's own unique-permissions badge (see below) — Agnes
does not derive or enforce anything from a SharePoint ACL today (design
spec §13.1, "Decision #2"); a Phase-2 design for actually deriving and
mirroring source permissions exists as a separate, not-yet-merged spec
("SharePoint ACL mirroring design") and is out of scope for this endpoint.
Off by default so plain browsing never pays the extra Graph round trip; a
probe failure never fails the browse itself, only degrades the affected
folders to `null`.

`GET …/tree/search` (TCRD-240) is a bounded breadth-first folder search over
the same live tree — Graph's own `/search` is known to silently under-return
under app-only auth, so this module never calls it. Params: `q` (required,
`min_length=2`), `mode` (`prefix` default, `contains`, or `glob` —
`fnmatch` syntax, case/composition-insensitive; a malformed glob, defined as
unbalanced `[`/`]`, is a typed `422 invalid_search_pattern`), an optional
`drive_id` + `item_id` subtree root (neither given searches every drive of
every reachable site; `item_id` without `drive_id` is `422`), and
`max_depth`/`max_visited` (defaults `5`/`2000`, CLAMPED to caps `12`/`20000`
rather than rejected — raised from the original `10`/`2000` once a real
library measured at 443k files / 97,899 folders made the old visited cap
truncate almost every whole-library search at the very top; each visited
folder is one *sequential* Graph call, never fanned out concurrently, which
is what keeps the raised cap from turning into a throttling risk). Response:
`{matches: [{item_id, drive_id, display_path}], visited, truncated, hint}`
— `truncated` is `true` whenever a cap is what stopped the walk, never a
silently partial result; `hint` is a short next-step string ("scope the
search to a site or folder, or narrow the pattern") when `truncated` is
`true`, else `null`.

`GET/POST/DELETE …/scopes` manage the wizard's scope rows — each a selected
site/library/folder, stored as `{source_scope_id, display_path, anonymize,
access_mode, drive_id, collection_id, min_modified}` inside the connection's
own `config.scopes` (no new table). `POST` confirms a scope: creates its
collection on first confirmation and reuses the same collection on every
re-confirmation of the same `source_scope_id` (idempotent — a rename/move in
the source updates `display_path` in place rather than forking a second
collection), and optionally applies group grants (ordinary `resource_grants`
rows on the collection — never duplicated onto the scope row itself). The
response's `no_group_warning` flags a collection with no granted group
("indexed but invisible").

`min_modified` (TCRD-296 gap #80) is this scope's OWN "modified since" crawl
filter — an ISO `YYYY-MM-DD` date, or `null` (the default, "not omitted
means unchanged" like `access_mode`/`anonymize`/`include_excluded_subtrees`:
a re-confirm that leaves it out CLEARS a previously-set override) to inherit
`extraction.crawl.min_modified`, the connection-wide default set via `PATCH
…/extraction/crawl-config` below. `400 invalid_min_modified` for anything
that is not a parseable ISO date. Every scope row in a `GET`/`POST` response
projects it as `{value, source, own_value}` — `value`/`source` are the
EFFECTIVE, resolved filter this scope's next crawl would apply (`source` one
of `"scope"`, `"connection"`, `"none"`), `own_value` is this scope's raw
stored override (`null` when it has none). `POST …/scopes/bulk`'s own
`min_modified`, when given, is stored as a BULK DEFAULT on every scope that
call creates (one value for the whole batch, not a per-path choice — same
validation). `DELETE` (`?source_scope_id=`) unselects a scope —
an explicit exclusion — without touching its already-created collection, but
DOES delete any `sharepoint-acl-sync`-owned (sentinel-assigned) grants on
that collection (2026-08-31 plan, Task 8) — with the scope row gone, the
sync never reconciles that collection again, so a leftover sentinel grant
would otherwise dangle forever; an admin-assigned grant on the same
collection is untouched. `GET …/scopes` additionally returns `"zones"` — this
connection's permission zones (Task 3/8, both `active` and `dissolved`), each
`{zone_item_id, display_path, collection_id, status, detected_at}`.

`access_mode: "manual"|"mirrored"` (2026-08-30 plan, Task 5) opts a scope into
the `sharepoint-acl-sync` job's group/grant reconciliation; `mirrored`
requires `drive_id` (`400 missing_drive_id` otherwise). The response also
carries the `sharepoint-subtree-sweep` job's own findings: `excluded_subtree_count`
and `excluded_file_count` (Task 7 / Task 8's file-count split) plus
`excluded_subtrees` (`[{item_id, path, rel_path, kind}]`, `kind` one of
`"folder"`/`"file"`, absent on a pre-sweep-v2 legacy entry which reads as
`"folder"`) — the broken-inheritance folders/files that job excluded from the
crawl by default (spec §3(b); sweep v2, 2026-08-31 plan Task 3, added file
probing and `rel_path`). `include_excluded_subtrees: true` on `POST` asks to
"include anyway" a detected subtree — refused with `409
must_not_forbids_subtree_override` under the `must_not` guarantee mode
(`acl_sync.guarantee_mode`, default), accepted and audited
(`sharepoint_acl.subtree_override`) under `should_not`.

`POST …/scopes/bulk` — CLI: `agnes admin sharepoint scope bulk-add
<connection_id>` — confirms many admin-typed folder paths as scopes in one
call: the fast path for splitting one large SharePoint site across several
connections, each with its own crawl and facts jobs, so they run in
parallel. Body `{"paths": [...], "drive_id"?}`; each path is resolved to a
Graph drive item (`/drives/{drive_id}/root:/{path}`) and written as a scope
with the same defaults a single manual confirm gets
(`access_mode="manual"`, `include_excluded_subtrees=false` — #2032's
round-trip contract). `drive_id` is required unless the connection already
has a scope with one set (reused from the first match) — `400
drive_id_required` otherwise. Never all-or-nothing: the response reports
every path independently, `{"created": [...], "skipped": [...], "failed":
[{"path", "reason"}]}` — `created` entries are `{"path", ...scope}`
(the same projection `GET …/scopes` returns); `skipped` is a path whose
resolved `source_scope_id` is already a scope on this connection
(`{"path", "source_scope_id", "reason": "already_present"}`); `failed` is a
Graph 404/403 on that one path (`{"path", "reason": "not_found"|
"forbidden"}`). Any OTHER Graph failure (401/429/5xx, a network fault)
aborts the remaining unprocessed paths with a typed `502
sharepoint_graph_error` — whatever was already created before that point
stays persisted. Optional `collection_id` (an existing, live collection) or
`collection: {"name"}` (mint one new) routes every scope THIS call creates
to ONE shared target instead of minting one per path — mutually exclusive
(`400 both_collection_id_and_collection`); an unknown `collection_id` is
`404 collection_not_found`.

`GET …/facts-graph-counts` — perf follow-up (2026-09-03): the source card's
"Facts → graph" pipeline-strip cell, fetched by the card ONCE it has painted
rather than computed for every SharePoint connection during
`/admin/data-sources`'s own render. Production incident, same day: the
first cut of this endpoint called `graph_repo().count_visible_facts_for_
collections`/`count_visible_edges_for_collections` — correct, per-caller
visibility CTEs that are deliberately one query PER confirmed scope — which
on a live ~390-collection instance cost 250-316s for a single connection's
worth of scopes and starved the shared Postgres connection pool for
minutes. The endpoint now calls `graph_repo().approximate_counts_for_
collections` instead — one flat, indexed `GROUP BY corpus_id` statement
over `claims` for the whole connection at once, capped at a 5s
`statement_timeout`. Returns `{"facts": int, "edges": int, "graph_counts_
kind": "approximate"}` summed across this connection's own confirmed
scopes; the `"approximate"` label names the tradeoff — the number is not
correction-aware (a `wrong`/`restricted` correction, which withholds a
fact/edge for every caller, is not excluded) — since the endpoint is
`require_admin`-gated, the RBAC narrowing the old CTE also did is a no-op
for every real caller anyway. `{"facts": 0, "edges": 0, "graph_counts_
kind": "approximate"}` with no scopes. `404` for a non-SharePoint or
missing connection id; typed `501` on a DuckDB-backed instance (the fact
graph is PG-only, A3 ratchet). Admin display primitive, no analyst
CLI/MCP analogue.

`POST …/clone` — CLI: `agnes admin sharepoint connection clone
<connection_id>` — the other half of the split-a-large-site workflow: body
`{"name"}` creates a sibling `source_type=sharepoint` connection wired to
the SAME credential material (`tenant_id`, `client_id`, `auth_method`,
`cert_private_key_env`/`client_secret_env` config REFERENCES) with zero
scopes and no extraction-dispatch history, so no scheduled crawl/ACL-sync/
subtree-sweep/facts-extraction sweep touches it until an admin confirms
scopes on it (e.g. via `POST …/scopes/bulk` above). Every OTHER config key
carries over, notably `manual_sites` — under `Sites.Selected` (`/sites`
enumeration 403-forbidden) a bookmarked site is how the clone can resolve
the site AT ALL, so leaving it behind would leave the clone unable to
browse the very site it exists to split. When the source's certificate
lives in a deployment env var, the clone resolves the identical value with
no further action; when it was instead uploaded to the source's own vault
slot, that row's ciphertext is duplicated verbatim under the clone's id
(never decrypted/re-encrypted) so the clone is immediately ready to
crawl — no re-upload. `409 connection_name_exists` if `name` is taken (same
rule as `POST /api/admin/source-connections`). Returns `{"id", "name",
"secret_copied"}` — `secret_copied` is `true` iff a vault row existed to
copy (`false` just means the source's credential comes from an env var,
which the clone already resolves on its own).

`POST …/collections/consolidate` — CLI: `agnes admin sharepoint collections
consolidate <connection_id>`; UI: the source card's overflow menu
("Consolidate collections…", an inline drawer row) — the after-the-fact fix
for a site that ALREADY ended up split across many per-scope collections (a
large split predating the shared-collection default below, or several
bulk-add calls without it). Body `{"target_collection_id"|"target":
{"name"}, "dry_run"?, "include_split_siblings"?}` — exactly one of
`target_collection_id` (an existing, live collection — not necessarily one
of this connection's own) or `target` (mint a new one) is required (`400
target_required` / `400 both_target_collection_id_and_target`); an unknown
`target_collection_id` is `404 collection_not_found`; no OTHER scope
collection on this connection (or its family, with
`include_split_siblings`) is `400 nothing_to_consolidate`. `dry_run`
defaults to `true` — a pure preview (`{"dry_run", "target", "sources":
[{"id", "name", "slug", "file_count"}], "blocking", "connection_ids",
"running"}`; a NAMED `target` is not minted during a preview, so `target.id`
is `null` there) that touches nothing. Set `dry_run: false` to perform the
real merge: every row carrying a `corpus_id` for a source collection
(`corpus_files`, `corpus_chunks`, `corpus_file_sources`,
`corpus_file_events`, `claims`, `node_alias_sources`) is re-pointed to the
target in ONE transaction, every scope (across the whole fold) that routed
to a source now routes to the target, the sources' `resource_grants` are
unioned onto the target (ties go to the target's own pre-existing grant),
and the emptied sources are soft-deleted. Refused with `409
collection_referenced_by_other_connection` (nothing touched) when a source
is still routed to by a connection OUTSIDE the fold, and `409
consolidation_conflict` (nothing touched) when the merge would collide on a
duplicate `corpus_files.path` or `corpus_file_sources.source_stable_id`
across the collections being folded. PG-only (A3 ratchet) — `501
requires_postgres_backend` on a DuckDB-backed instance. ACL-mirroring
permission zones (`config.acl_zones`) are NOT touched — only scope-level
collections.

`include_split_siblings: true` (CLI `--site`) widens the fold from THIS
connection alone to its whole site-split family — every OTHER connection
`POST …/splits` created together with it (sharing its `config.split
.parent_connection_id`), plus the connection it split FROM — folded into
ONE target in ONE call instead of N repeats with the same target
(`connection_ids` in the response lists the whole family). A sibling's own
scope routing to a source is never "foreign" (that guard is only for a
connection genuinely OUTSIDE the fold). Refused with `409
sibling_crawl_running` (nothing touched, checked before the real merge —
`running` in the preview response reports it ahead of time) when a family
member currently has a `corpus-extraction` job queued/running.

`GET …/shard-plan` (2026-09-03 auto-parallel-crawl design §4.7) — CLI:
`agnes admin sharepoint shard-plan <connection_id> [--min-modified
YYYY-MM-DD] [--json]` — read-only preview of the AUTOMATIC parallel crawl
`POST …/extract` runs on its own for a large site: no `n` to choose, no
connections created — one connection, one site, planned into shards behind
the scenes on trigger. Response: `{mode: "inline"|"sharded", target_docs,
signal: "search"|"child_count"|"none", shards: [{drive_id, index, label,
expected, targets_count}], loose_root_files, scope_errors: [{scope, error}]}`.
`scope_errors` lists each confirmed scope that could not be planned (for
example a folder scope whose drive-relative root could not be resolved from
Graph): a crawl skips exactly those scopes, so a non-empty list means the plan
covers less than the connection's scopes; `agnes admin sharepoint shard-plan`
and the admin preview print it. `mode == "inline"` (`shards`
empty) exactly when the site would stay a single ordinary crawl: the active
backend is DuckDB (this feature is PG-only, A3 ratchet),
`extraction.crawler.shard_target_docs` is `0`, there is no confirmed scope
to plan against, or the site's summed document count stays at or under the
target. `expected` is a live Graph Search count per shard — `≈`, never
exact (index lag). `min_modified` narrows every count to that date or later
for THIS preview call only; omitted, the plan resolves the connection's own
configured `extraction.crawl.min_modified` uniformly across every scope in
the plan — a scope with its OWN filter (TCRD-296 gap #80) is not yet
reflected in this estimate, only in what its actual crawl applies (see
`docs/sharepoint-extraction.md`'s completeness "known gap" note for the
same caveat on `…/extraction/completeness`). `409 sharepoint_cert_unresolved` /
`502 sharepoint_graph_error` on a credential/Graph failure — unlike
`split-plan` below, a shard-plan failure is surfaced rather than silently
degrading to a small-looking site. See `docs/sharepoint-extraction.md` for
the full per-site semantics (`resync`, `retry_failed`, `shards: [i]`, …).

**Deprecated** — `GET …/split-plan` / `POST …/splits` (superseded by the
automatic behavior above; kept as a migration-window escape hatch, slated
for removal after one release — `POST …/splits` answers with a
`Deprecation: true` response header). `split-plan`'s response gains one
ADDITIVE field, `mode` — the SAME `"inline"|"sharded"` verdict `shard-plan`
would give this connection right now (an informational hint; `null` if it
could not be computed, which never fails the manual preview below). CLI:
`agnes admin sharepoint
split-plan <connection_id> --n <n>` / `agnes admin sharepoint split
<connection_id> --n <n>` — the MANUAL, admin-chosen-`n` version of the
`clone` +
`scopes/bulk` recipe above: greedy-packs (longest-processing-time-first) the
drive root's top-level folders into `n` groups of roughly equal document
count, using a live per-folder Graph Search count (`POST /search/query`,
`entityTypes: ["driveItem"]`, `path:"<folder web url>" AND IsDocument:1`,
optionally `AND LastModifiedTime>=<min_modified>`) — never a delta walk,
which throttles under repetition and biases its own first pages. A folder
whose count could not be read is still packed into a group at `documents:
0`, never dropped from the plan.

**Collection routing (both endpoints, same options and validation)**:
every part's scopes route to ONE shared collection by DEFAULT — this
connection's own, when it has exactly one confirmed scope carrying a
`collection_id` (the common "one root scope, not yet split" shape),
otherwise a new collection minted named after the source connection — using
the SAME "assign the precomputed `collection_id` directly" mechanism
`scopes/bulk`'s own `collection_id` option already uses, never a second one.
`target_collection_id`/`target: {"name"}` (query params on `split-plan`:
`target_collection_id`/`target_name`) name an explicit shared target
instead — mutually exclusive with each other (`400
both_target_collection_id_and_target`) and with `per_folder_collections`
(`400 per_folder_collections_and_target`); an unknown/soft-deleted
`target_collection_id` is `404 collection_not_found`.
`per_folder_collections: true` restores the OLD default: every folder
mints its own collection (`agnes admin sharepoint scope bulk-add`'s
un-shared shape), forking the site across as many collections as there are
folders. Every part created by `POST …/splits` also records
`config.split = {parent_connection_id, part, n, created_at}` — the lineage
`POST …/collections/consolidate {include_split_siblings: true}` reads to
find every part of the split without guessing off name patterns; carried
forward across an ordinary connection edit the same way every other
server-written SharePoint config key is
(`connectors.sharepoint.site_split.SPLIT_SERVER_WRITTEN_CONFIG_KEYS`).

`GET …/split-plan?n=<n>[&min_modified=YYYY-MM-DD][&drive_id=<id>]
[&target_collection_id=<id>|&target_name=<name>][&per_folder_collections=true]`
is read-only — no state written, no collection minted even for a named
target (the response's `collection.id` is `null` for a not-yet-minted one).
`drive_id` is optional, same inference as `scopes/bulk` (reused from the
connection's first existing scope; `400 drive_id_required` if neither is
available). Response: `{drive_id, folders: [{name, documents}],
loose_root_files: [names], groups: [{name, folders: [{name, documents}],
documents}], total_documents, collection}` — `loose_root_files` lists
drive-root items that are FILES, not folders, so a folder-based split can
never cover them; `groups[].name` (`"<source name> — part i/n"`) is the
exact name `POST …/splits` will give the corresponding clone; `collection`
is `{id, name, slug}` (the shared target this split would use — `id`/`slug`
`null` if not minted yet) or `null` only when `per_folder_collections=true`.

`POST …/splits` body `{"n", "min_modified"?, "transport"?: "sync"|"batch",
"retry_mode"?, "start"?: bool, "target_collection_id"?, "target"?: {"name"},
"per_folder_collections"?: bool}` creates all `n` clones AND their scopes in
one call (the same `clone` + `scopes/bulk` primitives above, run
automatically): `409 split_exists` if connections named like this split
already exist, checked BEFORE creating anything — a repeat call never
double-creates. `min_modified`, when given, is written onto EACH clone's
`config.extraction.crawl.min_modified` — the same key the built-in crawl
reads (`resolve_min_modified`) and `PATCH …/extraction/crawl-config`
writes; `transport`/`retry_mode` land on each clone's
`config.extraction.facts`, the same keys `PATCH …/extraction
/facts-config` writes. `start: true` enqueues each clone's
`corpus-extraction` job immediately after creating it, in creation order —
skipped silently, never a failed apply, when extraction readiness
(`sharepoint.enabled` / the `extraction` extra) is not currently satisfied.
Returns `{"connections": [{id, name, folders: [{name, documents}],
documents}], "collection"}`, one connection entry per created clone plus the
resolved/minted shared target (`null` only for `per_folder_collections`).

`POST …/splits/merge` — CLI: `agnes admin sharepoint split-merge
<target_id> --sibling <id>... | --all-siblings --target-collection-id <id>
| --target-name <name> [--execute]`; UI: the source card's overflow menu
("Merge split parts back into this source…") — the REVERSE of `splits`
above: folds several sibling SharePoint connections (a large site manually
split across them, each with its own folder scopes) back into ONE, carrying
over every sibling's crawl/facts progress so the merged connection resumes
INCREMENTALLY instead of re-downloading the site. Body
`{"sibling_ids"|"all_split_siblings", "target": {"collection_id"|"name"},
"dry_run"?}` — exactly one of `sibling_ids` (explicit connection ids) or
`all_split_siblings` (every OTHER connection named like this one's own
split family, `"<base> — part i/n"`, the same convention `POST …/splits`
establishes) is required, and exactly one of `target.collection_id`/
`target.name`. `dry_run` defaults to `true`.

Refused BEFORE anything is touched: `404 connection_not_found` (target or
an explicit sibling); `400 sibling_ids_includes_target` /
`400 duplicate_sibling_ids`; `409 target_already_merged` /
`409 sibling_already_merged` (a `config.merged_into` marker from an earlier
merge); `409 crawl_or_facts_running` (any involved connection has a
queued/running `corpus-extraction`/`sharepoint-facts-extraction` job);
`409 acl_zones_present` (a sibling or the target carries `config.acl_zones`
— permission-zone reconciliation is its own surface and is not folded
here); `409 audience_class_conflict` (a sibling's `access_mode='mirrored'`
scopes use a different audience-class vocabulary than the target's own —
fail closed rather than silently mis-mirror); `409
collection_referenced_by_other_connection` / `409 consolidation_conflict`
(the collection fold itself, via the SAME repository `POST …/collections
/consolidate` uses).

`dry_run: false` performs the real merge, per-step idempotent so a retried
call after a partial failure converges: folds every involved scope
collection into the target collection (delegated wholesale to
`SharePointCollectionConsolidationPgRepository.consolidate` — not
reimplemented); unions every sibling's crawl/facts state
(`sharepoint_connection_state`: `delta_links` for `kind='crawl'`, `docs`
for `kind='facts'`, plus `ctags`/`failed_items`/`empty_items` — split into
the per-file `sharepoint_crawl_items` table since migration
`0110_sharepoint_crawl_items`, transparently to this merge) onto the
target's own — disjoint keys are simply carried over, a genuine collision
keeps the target's own `delta_links`/`ctags` entry (no per-entry freshness
signal exists for either) or the newer entry by timestamp for
`failed_items`/`empty_items`/`docs` (`status='done'` beats any other status
regardless of timestamp for `docs`); re-points every sibling's
`extraction_runs` history onto the target, marking each moved run's
`progress.merged_from`; writes the merged, deduped (by `(source_scope_id,
drive_id)`) scope list onto the target; marks every sibling
`config.merged_into` with its scopes cleared — siblings are NEVER deleted,
only marked merged-away, and their `connection_secrets` vault rows (if any)
are left completely untouched (an admin who wants to fully remove one can
still use the generic `DELETE /api/admin/source-connections/{id}`).
PG-only (A3 ratchet) — `501 requires_postgres_backend` on a DuckDB-backed
instance.

`GET …/acl-snapshot` (TCRD-296 gap #79) reads the SharePoint permissions
snapshot the `sharepoint-acl-sync` job captures for EVERY scope, regardless
of `access_mode` — who SharePoint itself says can see each scope, purely
informational (only a `mirrored` scope also derives real Agnes access from
the same read). Always returns `{aggregate: {entra_groups, site_groups,
folders_with_org_links, folders_with_individual_users, scopes_captured,
captured_at}}`; `?scopes=true` additionally returns `scopes: [{source_
scope_id, display_path, captured_at, principals: [{principal_kind,
principal_id, display_name, roles, via}], summary}]`. CLI: `agnes admin
sharepoint acl-snapshot <id> [--scopes] [--json]`. PG-only (A3 ratchet —
`sharepoint_connection_state`) — `501 requires_postgres_backend` on a
DuckDB-backed instance; see [`sharepoint-extraction.md`](sharepoint-
extraction.md) → "SharePoint permissions as metadata vs. mirrored access".

`GET …/access` is the connection's document-permission status: per drive the
last permission walk (`delta_status`, `delta_synced_at`, `walk_stats`,
`walk_error`, `fresh`: a walk has completed and `delta_synced_at` is within
`sharepoint.access.max_age_hours`, which is what makes the drive ready), ACL Sets by
status, file bindings `verified`/`unverified`; `entries` (ignored permission
entries by reason and kind, hidden-membership site groups, files with redeemed
organization links and their distinct redeemers); site-group snapshot statuses
and how many site groups had their last refresh fail (`last_attempt_failed`);
per-site role-definition flags; membership snapshot counts;
`membership_change_tracking` (`null` unless the `document` read model is on;
otherwise `state` `live`, `delayed` or `off` (the worst of the two feeds),
`last_ok_at` of the older of the two directory delta feeds, and per feed
`groups`/`users` its `state`, `last_ok_at`, `last_error` and
`consent_denied_until`: a feed is `off` for an hour after Graph answered `403`,
and `delayed` when a requested read has not finished within 5 minutes or its
last successful read is older than 15 minutes; `subscriptions` lists the `/groups` and `/users` change
notification subscriptions with their `resource` and `expires_at`, empty when
the instance has no webhook secret or public HTTPS URL); `not_walked_scopes`
(scope drives and sites with no walk yet); and `readiness` (origin
classification pending, every drive walked and fresh, SharePoint files with no
binding, and `files_not_ready`: SharePoint files hidden in the `document` read
model because no fresh, verified binding covers them, which includes the files of a
site library that has no drive row yet because it was never walked). `POST …/access/walk` enqueues one `sp-acl-walk` job per drive
the scopes cover (walks run one at a time) and names sites whose drives the app
cannot see. `POST …/access/membership-refresh` refreshes the site-group snapshots now and
marks the membership snapshot of every linked user of the connection's tenant
due now (`params.scope=connection` in the audit record). `POST
/api/admin/sharepoint/users/{user_id}/membership-refresh` marks one user's
snapshot due now and starts the users refresh of every SharePoint connection in
the tenant of the user's linked Entra identity (`202` with one job per
connection; `404 user_not_found`, `409 no_linked_entra_identity`, `409
no_sharepoint_connection_for_tenant`; `params.scope=user`). A user marked due is
refreshed before every user who is only due on schedule, newest mark first; the
users refresh of a connection runs one at a time under its own lease, so it does
not wait for a permission walk. `POST …/access/acl-refresh` re-reads the
permissions of every ACL Set of every managed drive now (one `sp-acl-refresh`
job per drive). `POST …/access/consent-check` runs live,
read-only probes (Graph content read, Graph `/permissions`, Graph directory read
of one linked user, `graph_group_delta` and `graph_user_delta` for the directory
delta feeds of Membership Change Tracking, SharePoint REST site groups). It
stores nothing, except that a delta probe that succeeds in the `document` read
model ends that feed's `403` backoff and queues `sp-directory-delta`. CLI: `agnes
admin sharepoint access status|walk|membership-refresh [--user <id>]|acl-refresh|consent-check`. PG-only —
`501 requires_postgres_backend` on a DuckDB-backed instance. In the `document`
read model, search and collection reads use this data; `collection` mode does
not.

`POST …/connections/{id}/webhook` rotates the Graph change-notification secret.
For a connection with no walked drive it is stored in the connection config and
returned; for a walked connection it is written to the vault row
`sharepoint/<connection_id>/webhook_secret` and the answer is `{webhook_url,
has_secret: true}` without the secret. `GET …/webhook/secret` answers
`{has_secret, in_vault}` and `DELETE …/webhook/secret` removes the vault row
and any legacy config copy (`204`); neither returns the value. CLI: `agnes
admin sharepoint webhook-secret status|rotate|delete`. `GET …/access` lists the
drive's `subscriptions` with their `security` flag.

`POST …/acl-sync` is the admin "sync now" trigger for the
`sharepoint-acl-sync` job (spec §5.1) — enqueues
`{"connection_id": connection_id}` and returns `202 {"job_id", "status"}`;
`409 feature_disabled` when the `sharepoint` switch is off (router-level
gate, shared with every other route under `/api/admin/sharepoint/*`), `409
acl_sync_already_running` when one is already queued/running for this
connection.

`POST …/subtree-sweep` (2026-08-31 plan, Task 8) is the admin "re-check
subtrees now" trigger for the `sharepoint-subtree-sweep` job — identical
mechanics to `POST …/acl-sync` above (same enqueue/flag-gate/dedup shape,
`202 {"job_id", "status"}`, `409 feature_disabled`, `409
sweep_already_running`), except the explicit-connection payload also bypasses
the job's own per-connection due-guard (`acl_sync.sweep_interval_days`), so
this always triggers a real sweep rather than a same-day no-op.

`POST …/facts-extract` is the admin/ops trigger for the
`sharepoint-facts-extraction` job — build the fact graph over whatever this
connection's collections ALREADY hold, without running a crawl first (the
only way this pass ran before this route existed was chained onto a crawl's
tail, `maybe_run_after_crawl`, sharing that crawl's own budget). Optional
JSON body `{doc_ids?, timeout_s?}`: `doc_ids` narrows the pass to specific
documents (`corpus_file_sources.source_doc_id`), `timeout_s` overrides this
run's OWN wall-clock budget (`extraction.facts.run_timeout_s`, default 3600s,
0 = unbounded — never the crawl's `extraction.timeout_s`). Enqueues
`{"connection_id": connection_id, ["doc_ids"], ["timeout_s"]}` and returns
`202 {"job_id", "status"}`; `409 feature_disabled` when the `sharepoint`
switch is off (router-level gate); `409 facts_extraction_disabled` when
either of the stage's own two switches (`extraction.facts.enabled`,
`graph.enabled`) is off, checked BEFORE enqueue so a misconfigured instance
never gets a job that fails 30+ minutes later in a worker; `409
facts_extraction_already_running` when one is already queued/running for
this connection (its own idempotency key, distinct from every other kind's
— a facts-extraction trigger never dedups against a crawl, an ACL sync or a
subtree sweep). The `facts_extraction_disabled` body also names the config
key that is off in `switch` (`extraction.facts.enabled` or `graph.enabled`).
CLI: `agnes admin sharepoint facts-extract <connection_id>`; UI: the source
card's **Extract facts now** button (next to **Run extraction now**), which
renders disabled with that same reason while either switch is off.

**Fact-extraction path exclusions (`facts_exclude_paths` switch).** `PATCH
…/extraction/facts-config` accepts `exclude_paths`: a list of globs matched
case-insensitively against each document's whole stored path (`*` is any run
of characters, `/` included, `?` one character, everything else literal; at
most 200 patterns of 512 characters). The given list replaces the
stored one, `null` or an empty list clears it, and omitting the field leaves it
alone. Matching documents are skipped by this connection's facts-extraction
passes, counted as `docs_skipped_excluded`, and recorded in the facts ledger
as `skipped-excluded` so they no longer count as pending. While the switch is off the field is
refused with `409 facts_exclude_paths_disabled` and a stored list is ignored.
`POST …/facts/prune-excluded` (body: `dry_run`, `max_files` 1–20 000, default
2 000; `sweep_limit` 1–200 000, default 20 000) deletes the claims of up to
`max_files` excluded files per call; once none carry claims, each call
removes up to `sweep_limit` edges and nodes left with no evidence, with the
end-of-pass orphan sweep's rule and 15-minute grace period. Repeat until
`done` is true. `dry_run` returns `files_excluded`, `files_with_claims` and
`claims` and writes nothing. Collections another SharePoint connection also
routes into are left alone and counted as `shared_collections_skipped`. `404`
while the switch is off; `409 facts_exclude_paths_empty` when the connection
has no exclude paths; `409 facts_extraction_running` while a facts pass runs
for it and `409 facts_batch_in_flight` while any of its documents sit in a
submitted batch. CLI:
`agnes admin sharepoint facts-config <id> --exclude-path '<glob>'` and
`agnes admin sharepoint facts-prune-excluded <id> [--dry-run]`, which repeats
the call until done.

**Facts ledger reset-no-claims (TCRD-296 gap #62).** `POST
…/facts/reset-no-claims` is the recovery surface for a facts-ledger entry a
PRE-fix pass wrote as `status: "done"` with facts extracted (`nodes > 0`)
that never landed a single claim in the fact graph — an ingest refusal, or a
rejected/deferred citation, that happened AFTER the ledger's optimistic
write. Left alone, the ledger's own `is_up_to_date` check treats `"done"` as
current forever, so the document is invisible to every later pass — a live
sweep found roughly 6 400 such documents. A fresh pass now corrects its own
ledger entries as it runs; this endpoint is the one-time fix for entries an
older pass already wrote. Every candidate is checked against the REAL claims
table (the ledger itself never recorded a claim count) and sorted into three
outcomes: already has a claim (left untouched); a TCRD-241 duplicate copy
whose SIBLING (same `corpus_id` + `source_doc_id`) carries the claim
(backfilled with `claims_on_file_id` on the entry, never reset — it already
has a graph presence via its winner copy); or genuinely missing (the ledger
entry is removed so the next pass re-derives and re-extracts it — cache-served
after the evidence doc_id-normalization fix above, so this costs no
additional model call once the original extraction already produced a usable
reply). Optional JSON body `{"dry_run": false}` (the default) — `true`
computes and returns the same counts without writing anything. Response:
`{dry_run, candidates, reset: [file_id, ...], duplicates_recorded: {file_id:
winner_file_id, ...}, already_had_claims, unmapped: [file_id, ...]}`. `404`
on an unknown/non-SharePoint connection; `409 facts_extraction_running` when
a facts-extraction pass — chained or standalone — currently holds this
connection's per-connection facts-pass lock (that pass upserts the whole
ledger payload on its own schedule). CLI: `agnes admin sharepoint facts reset
--no-claims <connection_id> [--dry-run]`. Deliberately NOT MCP-exposed, same
reasoning as `extract`/`facts-extract`/`retry-empty` above — it mutates
per-document extraction state and can trigger a re-extraction spend on the
next pass, an operator decision no analyst query needs.

The exclusion
handoff (`AGNES_SP_EXCLUDED_SUBTREE_IDS`, carried by the `corpus-extraction`
job) may also contain unique-permission FILE item ids, riding the same
per-scope item-id list as folder exclusions.

`GET …/certificate` returns read-only certificate metadata — the thumbprint
the client actually presents (`thumbprint_x5t`, the JWT assertion's `x5t`
header value) plus the conventional uppercase-hex SHA-1 fingerprint
(`thumbprint_sha1_hex`), `subject`/`issuer`, `not_before`/`not_after`, and a
derived `expires_in_days` (may be negative) / `status`
(`ok`/`expiring_soon` at ≤30 days/`expired`) — derived at request time from
the connection's already-stored PEM, no new schema. Catches two real
failure modes: a registered certificate that doesn't match what the
connection presents (opaque provider auth error), and a certificate
expiring silently. Never returns the private key. No certificate configured
or an unparseable one is a typed absence — `{"certificate": null, "reason":
"..."}` — not an error status.

**Extraction enqueue wiring (TCRD-226).** `POST …/extract` is a one-off
admin trigger for the existing `corpus-extraction` job kind
(`app/worker/kinds.py::_run_corpus_extraction`) — enqueues
`{"connection_id": connection_id}` and returns `202
{"job_id", "status"}`. An optional JSON body carries per-run overrides —
`concurrency` (files pipelined at once, 1–16) and `timeout_s` (0–86400) —
which ride the job payload for THIS run only; out-of-range values are
refused with `422` rather than silently re-clamped. 404s on an
unknown/non-sharepoint connection before any other work; refuses cleanly
(never a job that fails 30 minutes later in a worker) with
`409 extraction_disabled` (the `sharepoint` switch is false) or
`409 extraction_dependencies_missing` (the `extraction` optional dependency
extra is not installed); a run already queued/running for the same
connection is `409 extraction_already_running` — deduped on a stable
per-connection idempotency key shared with the sweep below. When the body
sets `retry_failed: true` and/or `retry_empty: true` (TCRD-296 synthesis /
source-card redesign — the source card's `Run now ▾` popover checkboxes
and `agnes admin sharepoint extract --retry-failed --retry-empty`), the
response also carries `queued_count` — the combined size of this
connection's persisted `failed_items`/`empty_items` backlogs at the moment
this call reads them, before the job is enqueued, mirroring
`…/extraction/retry-empty`'s own `queued_count` below. `retry_empty` here
is the SAME replay the standalone `…/extraction/retry-empty` route below
triggers, offered here so one request can combine it with the other
options. Absent for a plain trigger, `--resync`, or `--force-reprocess`.

`POST …/extraction/retry-empty` re-queues this connection's `convert_empty`
backlog — documents that converted fine but carried no text (a scan with no
text layer, most commonly). Graph's delta feed never re-offers an unchanged
item, so an ordinary crawl would otherwise never revisit one of these even
after `extraction.scan_ocr.enabled` (and its `triage` block, see
[`sharepoint-extraction.md`](sharepoint-extraction.md) § 6) turns on and
becomes able to read it. Enqueues the SAME `corpus-extraction` job `POST
…/extract` does, with `{"retry_empty": true}` added, which replays the
backlog BEFORE the run's ordinary incremental delta walk. Returns `202
{"job_id", "status", "queued_count"}` — `queued_count` is read from the
connection's persisted crawl state before the job is enqueued, so an admin
learns how much work this triggered without waiting for the run to finish;
`0` is a normal, successful answer, not an error. Same 404/409 preconditions
as `POST …/extract`, and the SAME per-connection idempotency key — a
retry-empty run can never overlap an ordinary trigger (or another
retry-empty run) for the same connection, since both mutate the same crawl
state. CLI: `agnes admin sharepoint retry-empty <connection_id>`. Deliberately
NOT MCP-exposed, same reasoning as `extract`/`facts-extract` — an
agent-invokable trigger for a re-conversion pass over an entire corpus is a
cost surface no analyst query needs.

`POST /api/admin/sharepoint/anonymization/preview` is the config drawer's
dry-run: an admin pastes a sample (≤50 000 chars) and gets back what the
anonymizer would redact, under the instance's real pseudonym key — nothing
is persisted, and the audit row records length and per-kind counts, never
the text.

`POST /api/admin/sharepoint/extraction/run-due` is the scheduler-driven
sweep: fires `corpus-extraction` for every SharePoint connection whose
cadence (`extraction.schedule`, a single instance-wide setting in the
`extraction:` config block, applied independently to each connection's own
last-run stamp) says it is due — same shape as `POST /api/v1/agents/run-due`
(walk + per-row due-check + enqueue into an existing job kind, no second
scheduling mechanism). Scheduler row `extraction-run-due` in
`services/scheduler/__main__.py`, registered only when `extraction.schedule`
is configured (absent/empty = off). A clean, typed no-op (`{"dispatched":
[], "count": 0, "skipped": true, "reason": ...}`), never an error, when the
feature isn't usable or no schedule is configured.

`GET …/changes` (2026-08-30) is the observed-changes feed — "what changed
between two timestamps" for this connection — derived from the append-only
`corpus_file_events` log that `POST /api/collections/{id}/files`'s
upsert-on-upload and `DELETE /api/collections/{id}/files/{file_id}` already
write (never a live Graph query). Params: `since`/`until` (ISO 8601,
inclusive, both optional), `limit` (default 50, max 500), `cursor` (opaque,
from a prior page's `next_cursor`; a malformed one is a typed `400
invalid_cursor`). Each item is `{change, name, path, collection_id,
file_id, source_stable_id, source_modified, observed_at, ingest_run_id}` —
`change` is `added`/`updated`/`renamed`/`deleted`; `renamed` is only ever
produced for uploads anchored by a `source_stable_id` (a bare path match has
no identity that survives a path change, so a path-only upload can never be
told apart from a plain re-upload after the fact). `observed_at` is when
Agnes learned of the change (its own upload/delete handler's write time),
never SharePoint's own modified-timestamp — a document edited at the source
but not yet re-crawled does not appear until the next sync uploads it.
Ordering is `(observed_at, id)` ascending, deterministic even when several
events share a timestamp. Scoped to every collection any of the
connection's confirmed scopes maps to; no scopes yet is an empty page, not
an error. PG-only (`corpus_file_events` has no DuckDB counterpart, A3
ratchet) — a DuckDB-backed instance answers a typed `501`.

Admin-only wizard bookkeeping with no analyst CLI/MCP analogue; the eventual
document surface is `agnes graph …`.

**Graph change-notification receiver.** `POST …/webhook` (re)generates this
connection's Microsoft Graph change-notification shared secret and returns
`{webhook_url, secret}`. The secret becomes the `clientState` of every Graph
drive subscription for this connection, and the URL is the receiver those
subscriptions push to. Always mints a FRESH secret; there is no "read the
current one" verb, so a caller who needs it again calls this again — which
also invalidates whatever subscription was signed with the old value, so
follow a rotation with `POST …/subscriptions/ensure` below (a rotation does
not rewrite live subscriptions' `clientState`; re-creating them does).
Persisted in `config.webhook_secret` — the same trust boundary
`config.tenant_id`/`client_id` already sit behind, unlike the outbound
agent-webhook secret this mirrors, which is shown once and never re-served.
See `/api/webhooks/sharepoint/{connection_id}` below for the receiver
itself.

**Graph subscription lifecycle.** Minting a secret and answering
notifications are only two thirds of near-real-time crawling; something has
to tell Graph to push. `POST …/connections/{id}/subscriptions/ensure` does,
and is the single idempotent verb: for every DISTINCT drive named by a
confirmed scope (several scopes in one document library share one
subscription) it creates a Graph subscription where there is none, renews the
one on record when it is within 72h of expiring, leaves a healthy one alone,
and deletes one whose drive has left scope. Returns the per-drive outcome
(`created` / `renewed` / `unchanged` / `removed` / `failed`) plus counts, so
one library failing on permissions never hides four successes. State lives in
the connection's own `config.webhook_subscriptions` — a server-written list
of `{drive_id, subscription_id, expires_at}`, no new table, never the secret.

Refuses before touching Graph, with a body naming the fix, when
`sharepoint.enabled` is off (`409 sharepoint_disabled` — a
subscription pointed at a 404 receiver is dead on arrival), no secret has been
minted (`409 webhook_secret_missing`), no public HTTPS origin is configured
(`409 public_url_not_configured` — Graph validates the notification URL
synchronously during create, by calling the receiver's own handshake, so
`AGNES_BASE_URL`/`SERVER_URL` must name a publicly reachable origin), or the
certificate does not resolve / Entra rejects it (`409
sharepoint_cert_unresolved` / `502 sharepoint_graph_error`).

`DELETE …/connections/{id}/subscriptions` is the teardown — deliberately NOT
gated on `sharepoint.enabled`, since the moment an operator most needs
cleanup is right after turning the receiver off. A connection with no records
is a clean `{"removed": 0}` no-op; Graph answering `404` for a subscription
counts as removed; a real failure keeps the record so a later call retries.

`POST /api/admin/sharepoint/subscriptions/run-due` is the renewal sweep,
shaped exactly like `extraction/run-due` (walk + per-row due-check + act, no
second scheduling mechanism). Agnes requests a 25-day subscription against
Graph's 30-day ceiling and renews inside 72h, so a daily sweep can miss
several runs before anything lapses. Scheduler row
`sharepoint-subscriptions-renew` in `services/scheduler/__main__.py`,
registered whenever `sharepoint.enabled` is on (default cadence
`daily 04:30`, re-timed by `SCHEDULER_SUBSCRIPTION_RENEWAL_SCHEDULE`). A
typed no-op when the flag is off; a connection whose own preconditions fail
lands in `errors` and the sweep continues.

There is no `GET` for subscription state: it is plain server-written config,
already returned by `GET /api/admin/source-connections/{id}`.

### `/api/webhooks/sharepoint/{connection_id}` — Graph change-notification receiver

Public, unauthenticated (Microsoft Graph is the caller) `POST` route that
lets a SharePoint drive push near-real-time change notifications instead of
Agnes waiting for `extraction.schedule`'s clock. Feature-gated by the
single `sharepoint` switch (default off) — the whole route 404s when off,
same posture as `/api/graph*`.

Two request shapes on the same route, matching Graph's own contract:

- **Validation handshake** — a `?validationToken=` query param is present
  (sent when a subscription is created/renewed). Echoed back verbatim as
  `200 text/plain` within Graph's 10-second window; no body read, no
  connection lookup, no side effects.
- **Notification delivery** — a JSON body `{"value": [{..., "clientState":
  "..."}]}`. Every notification's `clientState` is checked in constant time
  (`hmac.compare_digest`) against the connection's own `config.
  webhook_secret` (minted by `POST /api/admin/sharepoint/connections/
  {connection_id}/webhook` above). The response is `202` regardless of
  whether the connection exists, a secret is configured, or any
  notification verified — never an oracle. Verified notifications are
  handled after the `202` is sent. A drive-level notification names no
  changed item, so a delta read from a per-drive cursor decides whether the
  change can touch one of the connection's scopes; only then is the SAME
  `corpus-extraction` job kind the manual admin trigger uses enqueued, with
  the same idempotency key (so a burst of notifications for one connection
  collapses onto a single run), a ~60s `run_after` debounce and a minimum
  spacing between webhook-triggered runs (`extraction.webhook_min_interval_s`,
  default 300s, `0` keeps only the debounce). Anything that cannot be ruled
  out of scope (a Graph failure, a missing cursor, an ancestry it cannot resolve) still enqueues.
  A webhook enqueue never touches `config.extraction.last_run_at`. Skipped
  (still `202`) when the `sharepoint` switch is off, so a webhook burst never
  queues a job doomed to fail. The `webhook.sharepoint_received` audit row
  records `subscription_ids`, `resources`, `change_types`, `decision`,
  `reasons` and `cursor_held`. A verified directory notification (resource
  `Groups/…` or `Users/…`, or a lifecycle notification such as
  `reauthorizationRequired`) never reaches that path: before the `202` it
  records a directory read request for the connection and queues
  `sp-directory-delta` (Membership Change Tracking, `document` read model
  only), audited with `decision` `directory`; if the request cannot be
  recorded the answer is `503` and Graph retries. Hard 1 MiB request-body cap, enforced by streaming rather than
  buffering first (`413` on overflow).

Admin-only wizard/system-to-system bookkeeping with no analyst CLI/MCP
analogue — Graph is the only caller.

### `/api/admin/sharepoint/connections/{connection_id}/extraction` — extraction observability (design 2026-08-31)

Mostly read-only surface (`app/api/admin_extraction.py`) behind the SharePoint
source card's live crawl cell, its run-history drawer and its configuration
drawer — plus one write, the cooperative stop below. No new page and no new
nav entry for the per-connection routes below — the card is the only client.
The fleet endpoint two paragraphs down (`.../extraction/runs` with no
`{connection_id}`) is the one exception: it backs its own page,
`/admin/extraction`.

- /api/admin/sharepoint/connections/{connection_id}/extraction/status
- /api/admin/sharepoint/connections/{connection_id}/extraction/runs
- /api/admin/sharepoint/connections/{connection_id}/extraction/runs/{run_id}
- /api/admin/sharepoint/connections/{connection_id}/extraction/config
- /api/admin/sharepoint/connections/{connection_id}/extraction/stop
- /api/admin/sharepoint/connections/{connection_id}/extraction/facts-config
- /api/admin/sharepoint/connections/{connection_id}/extraction/crawl-config
- /api/admin/sharepoint/connections/{connection_id}/extraction/retry-empty
- /api/admin/sharepoint/connections/{connection_id}/extraction/completeness
- /api/admin/sharepoint/connections/{connection_id}/extraction/breakdown
- /api/admin/sharepoint/extraction/runs/{run_id}/cancel

`GET …/extraction/status` returns the live run (if any) and the last completed
one. Liveness is **derived, never trusted**: a worker killed outright finalizes
nothing, so a run whose last checkpoint is older than `extraction.stall_after_s`
(default 900s/15min, admin-editable — `/admin/server-config` → Extraction →
Stall threshold, same knob the fleet endpoint's own `stuck` flag reads below)
comes back as `outcome: "stalled"` with its `stale_s`, and a run whose `jobs`
row already ended comes back as `failed` — the stored `running` is reported
separately as `stored_status`, so the two can never be confused. A `stalled`
run can be force-cancelled — see `POST …/extraction/runs/{run_id}/cancel`
below. Counters are **absolute**
(files processed, new/changed/unchanged/renamed, bytes, elapsed, 429 count and
wait; `renamed` — D.18 — is the subset of what would otherwise be
`unchanged` whose content matched but whose name/path moved, updated in
place with no re-download):
there is no fraction, no progress bar and no ETA, because the crawl enumerates
and processes in lockstep per delta page and `files_per_s` counts only
new+changed documents. `can_stop` is `true` — a running (or `stalled`) run
draws a Stop control (owner-frustration fix, 2026-09-01: "it's a black box, I
can't see what's happening and I can't stop it"). A running run's payload also
carries an `activity` block — `{phase, current_path, current_started_at,
recent}`, where `current_path` is a drive-relative path of ANY one file
currently being downloaded/converted/ingested (any of several under
concurrency) and `recent` is the last up to 5 completed items
(`{path, outcome}`) — so the card can show what the crawl is touching right
now instead of only aggregate counters. `activity` is `null`/absent on older
rows and on a finished run (nothing left in flight). `facts_job` is the
queued/running standalone facts pass for this connection
(`{id, status, created_at, started_at}`) or `null` — a job, never a run: the
`sharepoint-facts-extraction` pass opens no `extraction_runs` row, so it is
read off the job queue (matched on the same idempotency key the trigger
dedups on) and never appears in `running`/`last_completed`. The card shows
it as a "facts pass queued/running" line in the Run row and locks its own
"Extract facts now" button while one is in flight. `crawl_job` mirrors
`facts_job` for the crawl trigger's own `corpus-extraction` job kind — the
queued/running job or `null`, source-card redesign §8 — filling the window
between a trigger enqueueing and a worker claiming it and opening the
first `extraction_runs` row, where `running` would otherwise read as
"never run". `files_per_min` is the same windowed-rate computation the
fleet view's own `files_per_min` column already uses, derived over
`running` (`null` when nothing is running or the rate is not yet
computable) — the source card's live line reads this rather than dividing
absolute counters itself. `failed_items_count` /
`empty_items_count` (TCRD-296 synthesis) are the SIZE of this connection's
persisted `failed_items`/`empty_items` backlogs (a cheap `jsonb_object_keys`
count, never a decode of the — potentially huge — payload on this
polled-every-few-seconds path) — what the Run row's "Retry failed (N)" /
"Retry empty (N)" buttons show as `N`, `0` (never `null`) for a connection
that has never crawled. `skipped_unsupported_count` has no persisted
backlog to count (no retry mechanism replays it — see `CrawlStats.
skipped_unsupported`'s docstring), so it is read off whichever of
`running`/`last_failed`/`last_completed` above is most recent, and `null`
when none of the three exist. `next_run_at` (D.16) is the same best-effort
"when will this connection's own crawl cadence next fire the sweep" hint
`…/extraction/crawl-config`'s PATCH response and the fleet endpoint carry —
`null` for an `off` connection or whenever the instance-wide sweep has no
cadence configured at all. `indexed_documents` is the connection-wide count
of `indexed` files across this connection's own scope collections (`0` with
no scopes, `null` when unreadable) — the source card's **Indexed** tile
follows it on every poll. Each of `running`/`last_completed`/`last_failed`
carries `trigger`, the kind of run its job asked for, read off the job
payload's option flags: `crawl` (an ordinary incremental crawl, manual or
scheduled), `retry_failed`, `retry_empty`, `retry` (both), `force_reprocess`
or `resync` — `null` when the job row is unknown, never a guessed `crawl`.
The card's **Latest run** row labels the run with it, so a one-file retry's
counters are not read as the connection's state.

`GET …/extraction/runs` (`?limit=`, ≤100) lists runs newest-first with a
`total` covering every recorded run; `GET …/extraction/runs/{run_id}` adds the
stored crawl report and the capped skip list (`{items, listed, total,
truncated}` — only oversize skips keep a path, so `listed` and `total` differ
whenever a run also refused documents it cannot name).

All three read `extraction_runs`, a PG-only table (A3 ratchet), so a
DuckDB-backed instance gets a typed `501 requires_postgres_backend` and the
card stops polling and says why.

`GET …/extraction/config` is the read-out behind the configuration drawer:
every effective `extraction.*` value with its `origin` (`env` | `yaml` |
`default` | `builtin`), the env var's NAME where one applies (never its value),
and per-leaf `editable` + `lock_reason` read from the switch registry at render
time. An env-set value is always locked — an admin edit writes YAML, which the
environment overrides. The whole `extraction` section stays out of
`_EDITABLE_SECTIONS` (`section_editable: false`): server-config validates the
section name and then deep-merges, so one editable key would make the section
that holds a producer command line admin-writable. This endpoint reads no run
rows and therefore answers on both backends. Audited as
`sharepoint_connection.extraction_config_read`. Two rows — "Facts provider"
and "Facts transport" — show the CONNECTION-RESOLVED value
(`resolve_effective_provider`/`resolve_transport`), not just the instance-wide
setting: an operator debugging why a pass spent against one provider instead
of another needs the resolved answer for THIS connection. The response also
carries `min_modified: {value, source}` and, since D.16, `schedule: {value,
source, next_run_at}` — the SAME resolved shapes `…/extraction/
crawl-config`'s own PATCH response returns. The card's own "Crawl schedule &
filter" control (a cadence select plus a date input, next to "Facts
policy") reads its PRE-FILL straight off the connection row it already has
rather than calling this endpoint (there is no instance-level default
`min_modified` could resolve against, and a stored `schedule` string reads
back identically), but polls `…/extraction/status` for the live
`next_run_at` hint — see the PATCH entry below for both fields' contracts.

`POST …/extraction/stop` sets `config.extraction.stop_requested_at` on the
connection row (`connectors.sharepoint.crawler.request_stop`) — the same JSON
column the extraction dispatch bookkeeping already lives in, carried forward
on every generic connection edit. The crawl polls this flag at the same
quiescent points its own `extraction.timeout_s` ceiling already checks
(unconditionally between delta pages, every 10 completed items between
files) — and, since the shard planner got a checkpoint of its own, during a
large site's minutes-long shard planning too — stopping there exactly like a
timeout: `interrupted_reason: "stopped"`, a run that is resumable, state
saved. The flag also records `stop_job_id`, the connection's in-flight
`corpus-extraction` job at the moment Stop was pressed, which is how a run
starting later tells a stop aimed at itself (pressed while its own job was
still queued or still planning) apart from one left over from an earlier run
— by identity, never by comparing two wall clocks written by two different
roles. Unlike the four routes
above, this one touches no `extraction_runs` row, so it answers `202` on
BOTH app-state backends (`source_connections`/`config_patch` predate the A3
Postgres-only ratchet) even though the run-state reads next to it are
PG-only. Always `202` once the connection exists, whether or not a run is
visibly active — a stop requested with nothing running simply waits on the
connection row until the next run starts, at which point it is consumed (or,
unconsumed, cleared); the response's `note` says so when this instance can
tell no run is currently active. `404` for an unknown or non-SharePoint
connection. Audited as `extraction.stop_requested` (emitted by the fallback
middleware — the handler writes no row of its own).

`GET /api/admin/sharepoint/extraction/runs` (no `{connection_id}` — one row
per SharePoint CONNECTION, not one route per connection) is the extraction
FLEET dashboard's own endpoint, behind `/admin/extraction`. Unlike the
per-connection routes and the run cancel above, which stay reachable so a
run can be stopped after the feature is switched off, it is also behind the
SharePoint feature switch and refuses while that switch is off. An operator
running several connections' crawl + facts passes at once needs one screen
that answers "is it on pace, is anything stuck, what is it costing" rather
than opening N source cards. Default scope (and `?active=1`) is connections
with a run CURRENTLY `running`; `?all=1` broadens to every SharePoint
connection, idle ones included, each with its own latest run or `null`.
Every row reuses the SAME per-run projection the routes above render, plus
two fleet-only fields: `files_per_min` (derived from consecutive checkpoints
this endpoint itself has observed across repeated polls — the table is
stored, never a history, so there is nothing to read back) and `stuck`
(`true` exactly when that same row's `run.outcome` is `"stalled"` — ONE rule,
read twice, so the fleet's "Stuck?" badge and the per-run outcome word can
never disagree; before 2026-09-03 this was its own, independent, tighter
threshold). `facts` carries the facts stage's own counters, read off the SAME
run row (crawl and facts are literally one row; `phase` flips from `"crawl"`
to `"facts"` mid-run). Each row also carries `failed_items_count`/
`empty_items_count` (TCRD-296 synthesis) — the SAME persisted-backlog counts
`…/extraction/status` returns, one cheap query per row, backing the table's
own "Retry failed (N)"/"Retry empty (N)" buttons so an operator does not
need to open a source card just to see whether there is anything to retry.
Each row also carries `next_run_at` (D.16) — the same best-effort "next
sweep" hint the crawl-config PATCH response and `…/extraction/status`
carry, pure computation, no extra query per row.

Each row's `estimated_cost_usd`/`cost_status`/`cost_models`/`token_totals`
(cost-truth fix) sum TWO cost sources: the crawl run's own inline `usage`
block, and this connection's own attributable slice of `graph_ingest_runs`
— the SEPARATE ledger a standalone `sharepoint-facts-extraction` job writes
to instead of the crawl's row, resolved for the WHOLE page in one batched
query keyed by each connection's scope collections. `cost_status` is
`"no_usage"` (nothing recorded anywhere — `estimated_cost_usd: null`, never
a fabricated `0`), `"unpriced"` (tokens known, no single named model to
honestly price — also `null`) or `"priced"` (a real figure); `cost_models`
names what a `"priced"` figure was actually priced at. A SharePoint
bulk-add's shared-collection option, or the sibling connections a site
split creates, can legitimately route more than one connection's scope at
the SAME collection — a row's own figure stays a FULL, un-split
attribution in that case (never a fabricated fractional split), marked by
`cost_shared`/`cost_shared_with` (the other connection name(s) sharing at
least one contributing `graph_ingest_runs` run) so that is never left
implicit. `totals.estimated_cost_usd` is NOT the sum of the rows' own
`estimated_cost_usd` — that would double-count a shared run — it sums each
rendered row's own crawl-run cost (never shared between connections) plus
the ledger cost de-duplicated by run id exactly once across every rendered
row, with `totals.cost_note` stating this in the response itself. The
top-level `llm_usage_totals` is the SAME instance-wide cumulative rollup
`GET /api/graph/ingest-runs` already returns — every `graph_ingest_runs`
row this instance has EVER persisted, not scoped to the page's own rows or
`active`/`all` filter, rendered as its own distinctly-labelled summary tile.

The response also carries a top-level `jobs` block — `{kind: {queued,
running}}` for `corpus-extraction` and `sharepoint-facts-extraction`, read
in one grouped query off the jobs table independent of `active`/`all` scope
— the queued-vs-running lane-starvation strip above the table: a starved
job (queued, never yet claimed) has no `extraction_runs` row and so no
table row of its own to show it otherwise. CLI: `agnes admin sharepoint
runs [--all] [--json] [--watch]` (`--watch` refreshes every 10s; the
human-readable table also prints a `Jobs — …` line for the same `jobs`
block, flagging a starved lane).

`POST /api/admin/sharepoint/extraction/runs/{run_id}/cancel` (no
`{connection_id}` — a run id is enough) force-closes a run the cooperative
Stop above cannot reach: a crawl loop that is genuinely stuck (never yielding,
never reaching a checkpoint) never observes `stop_requested_at` either, so it
stays `running` with an ever-extending lease until someone intervenes by
hand. Cancel = stop + force-close, reusing rather than duplicating the
cooperative path: it (1) sets the SAME `stop_requested_at` flag `…/extraction
/stop` does — a merely slow (not truly stuck) run still exits cleanly at its
next checkpoint; (2) force-finalizes the owning job to `failed`
(`error: "cancelled_by_admin"`) with no lease token needed (an admin never
claimed the job) — clearing the lease is what stops the worker's heartbeat
loop on its own, the next `heartbeat()` call re-checks `status = 'running'`,
finds it false, and stops extending, no separate worker-side mechanism
required; (3) closes the `extraction_runs` row immediately as `interrupted`
with `interrupted_reason: "cancelled"` — never waiting on the crawl to
notice; (4) for a top-level run, including a planner that has not yet
recorded its shard count, also force-finalizes every queued/running
`corpus-extraction-shard` job whose payload names this run and closes its
still-running child rows the same way. The planner's own enqueue loop stops
at the next shard once the parent is no longer running and sweeps anything
it created after the cancel. A late finalize from a handler the worker
could not kill never overwrites the cancelled row. If any shard job cannot
be cancelled, the call answers `503 shard_cancel_incomplete` and leaves the
parent open, so repeating the cancel finishes the job. A repeat against a
parent that has meanwhile closed (for example, the planner stopped on the
flag) still sweeps any shard jobs it left live and answers `200`. `409
run_not_active` is returned only when nothing is left to sweep. Without this, one shard stuck in a
single file kept heartbeating, and the next trigger for the connection
(webhook-driven ones included) was refused as "previous run still draining"
until the worker was restarted. A zombie handler thread may keep running a while longer (Python
cannot force-kill a thread): its eventual `complete()`/`fail()` call carries
the now-stale lease token and is a guaranteed no-op, so it can never
resurrect the state this call just wrote — and its *crawl-side* side effects
(file walks, crawl-state writes, shard-child enqueues) are bounded by the
connection's **run generation**, a monotonic counter every trigger claims
atomically and every actor re-checks at its own checkpoints. The next trigger
claims a newer one, at which point the zombie raises `CrawlSuperseded` and
stops; its shard children carry the generation they were planned under, in
their idempotency key as well as their payload, so they can neither run for a
superseded plan nor collide with the fresh run's children. Returns `{connection_id, ...}` —
the rest is the run's new projection, same shape as every other run read in
this module, so the caller repaints without a second fetch. `404
run_not_found` for an unknown run id; `409 run_not_active` when the run's
stored status is not `running` (already finished, or already cancelled).
Audited as `sharepoint_extraction_run.cancel` — the handler writes its own
row (the connection id, the job id, whether a job was actually
force-finalized, and how many shard jobs and child runs were cancelled with
it). CLI: `agnes admin sharepoint runs cancel <run_id> [--json]`.
Web: a "Cancel run" button on `/admin/extraction`'s fleet table for every
`running`/`stalled` row, and on the SharePoint source card's Run row once a
run reads `stalled` (a merely `running` one offers Stop first) — both behind
a confirm dialog.

`PATCH …/extraction/facts-config` (cost-levers task, lever A) sets or clears
per-connection overrides for the corrective-retry policy, transport and LLM
provider — `config.extraction.facts.{retry_mode,transport,provider}`, siblings
of `config.extraction.stop_requested_at` above on the same JSON column. A
single high-value connection can keep the retry ON (a dropped quote there is
a lost citation on stage) while a long-tail connection runs with it OFF,
without an `instance.yaml` edit that would flip every connection at once;
`provider` is the same lever for the incident it was added for — a connection
whose Anthropic key hit its workspace usage cap can be pinned to `vertex`
without waiting for the instance-wide `ai.provider` to change. Body:
`{"retry_mode": "off" | "on_gate_fail" | "always" | null, "transport": "sync"
| "batch" | null, "provider": "inherit" | "anthropic" | "vertex" | null}`.
`retry_mode` is always touched (omitted behaves like `null`); `transport` and
`provider` are touched ONLY when present in the body — so a retry-mode-only
call can never silently move a connection off the Batches API or off (or
onto) Vertex. `null` (or the field omitted, for `transport`/`provider`) clears
the override and falls back to the instance-level default. Returns
`{connection_id, retry_mode: {value, source}, transport: {value, source},
provider: {value, source, effective, effective_source}}` — `source` is
`"connection"` or `"instance"`; `provider.value` can be `"inherit"` itself
(the RAW setting), while `provider.effective` is ALWAYS a concrete
`"anthropic"`/`"vertex"` (the provider a pass actually builds a client from —
see `connectors.sharepoint.facts_extraction.resolve_effective_provider`), with
`effective_source` carrying an `:inherit` suffix when it resolved through
`ai.provider` rather than an explicit setting. `422` for a value outside the
three enums above; `404` for an unknown or non-SharePoint connection. Works on
both app-state backends, same as `…/extraction/stop`. Audited as
`extraction.facts_retry_mode_set` — the handler writes its own row (more than
the fallback middleware could say: the requested values, their resolved
values and sources). CLI: `agnes admin sharepoint facts-config <connection_id>
--retry-mode <mode>` / `--clear` / `--transport <sync|batch>` /
`--clear-transport` / `--provider <inherit|anthropic|vertex>` /
`--clear-provider`. The Anthropic Batches API has no Vertex equivalent: a
pass resolved to `provider: vertex` always runs the `sync` transport
regardless of its own `transport` setting — one warning log line, never an
error — and the run report (`…/extraction/runs/{run_id}`) names the ACTUAL
`provider`/`transport` a pass used, which can differ from what was
configured. All three overrides are also settable from the SharePoint source
card on `/admin/data-sources`, for an admin with no server or CLI access.

`PATCH …/extraction/crawl-config` sets or clears TWO independent
per-connection levers on the same JSON column — `config.extraction.crawl.
min_modified` (a backfill age filter, and since TCRD-296 gap #80 the
DEFAULT for any confirmed scope that does not set its own — see `POST
…/scopes`'s `min_modified` above) and, since D.16,
`config.extraction.crawl.schedule` (this connection's own scheduled-sweep
cadence — see `docs/sharepoint-extraction.md` → *Keeping a site current*
for the full interplay with the instance-wide `extraction.schedule`
switch). Body: `{"min_modified": "YYYY-MM-DD" | null, "schedule": "off" |
"instance" | "<cadence>" | null}`, both optional.

`min_modified` keeps its ORIGINAL contract: `null` **or the field
omitted** clears the override (there is no instance-level fallback — the
cutoff is inherently connection-specific). `schedule` has a DIFFERENT
contract, because it now shares this endpoint with an independent field
that must never be silently reset by a call that only means to touch the
other: the field **omitted** leaves the stored `schedule` untouched
(checked via `"schedule" in body.model_fields_set`, the same pattern
`facts-config`'s `transport`/`provider`/`vertex_region` already use);
`null` **given explicitly** clears it back to `"instance"` (follow the
instance-wide cadence); any other value must be `"off"`, `"instance"`, or a
cadence string in the SAME grammar `extraction.schedule` itself uses
(`"every 6h"`, `"daily 03:00"`, `"cron 0 3 * * *"`), refused otherwise with
`400 invalid_crawl_schedule`. **A caller that wants to change one field
without disturbing the other must resend the OTHER field's current value
explicitly** — the endpoint itself does not protect against a bare
single-field body clobbering `min_modified`'s "omitted == cleared"
contract; the CLI (a `GET` of the connection first) and the source-card
panel both do this for you.

Returns `{connection_id, min_modified: {value, source}, schedule: {value,
source, next_run_at}}` — `min_modified.source` is `"connection"` or
`"none"`; `schedule.source` is `"connection"` or `"default"`;
`schedule.next_run_at` is a best-effort display estimate (`null` when this
connection is `off`, or when the instance-wide switch itself has no
cadence configured — the sweep never runs at all regardless of this
override, see `POST …/extraction/run-due` below). `400
invalid_min_modified` for a `min_modified` value that is not a parseable
ISO date; `404` for an unknown or non-SharePoint connection. Works on both
app-state backends, same as `…/extraction/stop`. Audited as `extraction.
min_modified_set` — the handler writes its own row (covering both fields'
values and resolutions), same shape as `facts-config`'s above. CLI: `agnes
admin sharepoint crawl-config <connection_id> --min-modified <date>` /
`--clear` / `--schedule <off|instance|cadence>` (any combination; the CLI
GETs the connection first to resend whichever field the call is not
explicitly touching). `GET …/extraction/config` and `GET …/extraction/
status` also carry the resolved `schedule`/`next_run_at` (the drawer's and
the source card's own reads), and the fleet endpoint's rows carry
`next_run_at` too.

The crawler's age-filter gate keeps items on/after 00:00:00 UTC of the
`min_modified` cutoff date, skips strictly-before ones (counted as
`filtered_by_age` in the run report), and always keeps an item whose
modified timestamp cannot be read at all (counted separately as
`age_unknown`) — an unfilterable item is never silently dropped. A deleted
item is still processed for deletion regardless of the filter.

`POST /api/admin/sharepoint/extraction/run-due` (the scheduler-driven sweep
behind `extraction.schedule`) evaluates each SharePoint connection's OWN
`config.extraction.crawl.schedule` (D.16) against its own last-run stamp —
`"off"` is skipped unconditionally, `"instance"` (the default) follows the
sweep's own instance-wide cadence, and any other value REPLACES that
cadence for this one connection's due-check. The instance-wide
`extraction.schedule` switch remains what turns the sweep on AT ALL: with
it unset, this route is a clean no-op (`{"dispatched": [], "skipped":
true, "reason": "no_schedule_configured"}`) regardless of any per-connection
override — a per-connection cadence only narrows WHEN a running sweep picks
up a connection, it cannot make the sweep run on its own.

The four `GET`/stop routes above are admin-only display primitives with no
analyst CLI/MCP analogue. The fleet endpoint, `cancel`, `facts-config` and
`crawl-config` are all CLI-reachable — an operator watching the fleet, force-
closing a stuck run, or scripting a per-connection cost/recall/scope
tradeoff — but deliberately not MCP-exposed: a fleet-wide operational status
read, force-terminating a crawl, and a connection's retry/crawl policy are
all operator decisions, not query surfaces any agent needs.

`GET …/extraction/completeness` (TCRD-296 synthesis item B.9) answers "did we
really get everything?" — the same question an operator's ad hoc script
answered once by hand, promoted to a read-only surface. One row per confirmed
scope (and, only when the connection has exactly one WHOLE-DRIVE scope and no
others, one additional row per top-level folder under it — see
`connectors.sharepoint.completeness`'s module docstring for the full
attribution rules), plus a `total` row:

```
{expected, indexed, rejected, failed, empty, skipped_unsupported, oversize,
 gap, status}
```

`expected` is a live Graph Search count (`IsDocument:1`, narrowed to
convertible formats via the crawler's own unsupported-extension set) under
the scope/folder's `web_url` — the SAME mechanism `…/split-plan` uses, never
a delta walk. `indexed`/`rejected` come from `corpus_files.processing_status`
in the scope's own collection. `failed`/`empty`/`skipped_unsupported`/
`oversize` come from the persisted crawl state
(`connectors.sharepoint.crawler.load_state` — `ctags`/`failed_items`/
`empty_items` live in the per-file `sharepoint_crawl_items` table since
migration `0110_sharepoint_crawl_items`; `load_state` is what reconciles
that with `sharepoint_connection_state(kind="crawl")`'s own
`delta_links`/`last_run`) — exact for a single-scope
connection, best-effort attributed for a multi-scope one (a "site" scope
spanning several drives cannot resolve a single `expected` count at all,
and reads `status: "unknown"` rather than a misleading 0). `gap = expected -
indexed - failed - empty - skipped_unsupported - oversize`; `status` is
`"complete"` (indexed already covers expected), `"accounted"` (a gap exists
but every missing document has a recorded reason), `"missing"` (an
unexplained gap), or `"unknown"` (expected itself could not be resolved).
Any attribution shortcut taken for this particular connection is named in
the response's own `caveats` list, never silent.

`min_modified` (`YYYY-MM-DD`, `400 invalid_min_modified` otherwise) defaults
to the connection's own resolved crawl cutoff (`resolve_min_modified` — same
`{value, source}` shape as `…/extraction/config`) so "expected" matches the
population the last crawl actually attempted; an explicit query param
overrides it. Cached per `(connection_id, resolved min_modified)` for 10
minutes (`cached: true/false` in the response) — one Graph Search call per
scope/folder, so a repeat open of the drawer must not re-fan-out;
`?refresh=true` bypasses and repopulates the cache. `provisional: true` when
a `corpus-extraction` job is currently queued/running for this connection —
the numbers are still returned, just flagged as a snapshot mid-crawl.
Answers on BOTH app-state backends (no `extraction_runs` read — crawl state,
`corpus_files` and the job queue are all backend-agnostic). `404` for an
unknown/non-SharePoint connection; the same `409`/`502` `…/split-plan` raises
when the connection's certificate is unresolved or Graph rejects the token
exchange (skipped entirely for a connection with no confirmed scope — nothing
to count against, so no token is ever requested). Audited as
`sharepoint_connection.completeness_read`, same disclosure class as
`split_plan_read`. CLI: `agnes admin sharepoint completeness <connection_id>
[--min-modified <date>] [--refresh] [--json]`, rows sorted by `gap`
descending. Deliberately not MCP-exposed — an admin/ops display primitive
over live Graph data, same reasoning as `…/split-plan`.

`GET …/extraction/breakdown` (2026-09-04) answers a different question than
completeness above: not "does the corpus match what Graph Search says
exists", but "of what the crawl itself touched, what became of it" — read
entirely from `extraction_runs`/`corpus_files`, no Graph calls. `since`/
`until` (`400 invalid_since`/`invalid_until` on a malformed bound) scope
which runs contribute; the default is every run on record for this
connection, capped defensively at 500, newest first — every PARENT (planner)
row and every shard CHILD alike, so a sharded site's real per-shard failures
count once each rather than folding into (or missing from) a near-empty
parent report.

`by_extension` groups `corpus_files` rows by the extension parsed from
`path` — **never `filename`/`file_type`**, which for a converted document
always name the stored markdown artifact ("md" regardless of whether the
source was a `.pdf` or a `.pptx`) — into `indexed`/`rejected`/`processing`/
`pending`/`needs_review` counts and byte totals, merged with per-extension
`failed`/`empty_text` counts from `failures` below. `needs_review`
(`src/ingest/runner.py`) is a DIFFERENT "produced no text" signal than
`empty_text` — conversion succeeded and CHUNKING still yielded zero chunks,
one stage later in the pipeline than the crawler's own `convert_empty`.
This is the corpus's CURRENT state, unscoped by `since`/`until` by design;
narrowing the window only narrows which runs' failure/skip/scalar counters
are aggregated, so `reconciliation.unexplained` becomes an increasingly
approximate figure the narrower the window gets (never hidden either way —
see its own `note`).

`failures` groups `report.failed_items` by NORMALIZED reason: every item's
`reason` has its leading local-temp-filename prefix stripped (crawl items
download to a `tempfile.mkstemp()` path before conversion, and a convert
failure's message is `"{temp_filename}: {message}"`, so one underlying fault
across a thousand files would otherwise list as a thousand one-row reasons)
before grouping, and the `convert_empty` cohort — "conversion succeeded but
produced no extractable text", usually a scanned document that needs OCR,
not a broken pipeline — is called out separately from every other failure
rather than folded in with it. `listed` is a lower bound, never a fabricated
total, when `truncated` is true (a contributing run's own `failed_items`
list hit its 5000-item cap; the crawl does not persist how many more there
were past it).

`scalars` sums the run-level counters (`new`/`changed`/`unchanged`/
`filtered_by_age`/`permission_skips`/`excluded_subtree_skips`/
`bytes_downloaded`/`http_429`/`requests`/... ) across the window, reading
each run's REPORT when it finished normally and its live PROGRESS checkpoint
otherwise — the trap this exists to avoid: an interrupted run (worker killed
before writing a report) has an empty `report` and only `progress`, and a
few fields (`permission_skips`, `excluded_subtree_skips`, `requests`,
`item_seconds`, `duration_s`, oversize bytes) exist ONLY in a finished run's
report, so they undercount by exactly however many runs in the window never
got one — `runs.progress_only` and `scalars.contributed_runs` say by how
much, rather than a silent average. `reconciliation` reads `seen = new +
changed + unchanged + filtered_by_age` against `accounted_for = indexed +
needs_review + failed + empty_text + skipped_unsupported +
permission_skips + excluded_subtree_skips + oversize_files`, and reports
`unexplained` as their difference — positive, negative, or zero, never
suppressed.

`404` for an unknown/non-SharePoint connection. Exempt (`ui_support`), same
disclosure class as A2/A3 above: unlike `extraction/runs/{run_id}` (A3),
this never carries a `path`/`item_id`/`drive_id`, only extensions,
normalized reason strings and counts — with one exception on "reason
strings": a `convert_failed` reason can itself quote a short fragment of the
document the converter just failed on (`_convert_failure_detail`,
`connectors/sharepoint/crawler.py`) when the owning scope is not
anonymize-marked, the same exposure A3's own `report.failed_items`/
`errors_detail` already carry (A3 additionally names the real path/item_id,
which this endpoint never does — so this sits at or below A3's own
disclosure level). CLI: `agnes admin sharepoint breakdown <connection_id>
[--since <iso>] [--until <iso>] [--limit <n>] [--json]`, same reasoning as
`completeness` above. Deliberately not MCP-exposed — an
aggregate operational diagnostic, not a bounded analyst query, same
reasoning as `…/extraction/config`.

### `/api/admin/ontology` — Ontology builder (spec 2026-08-27 §13.2)

Admin-only, behind the `facts` feature flag. The builder shell on
`/admin/ontology` authors the entity/relationship types the fact graph
extracts against. Everything fills an **unsaved draft**; only `save`
materializes it — conversation and import never apply on their own.

- /api/admin/ontology/drafts
- /api/admin/ontology/drafts/{draft_id}
- /api/admin/ontology/drafts/{draft_id}/import
- /api/admin/ontology/drafts/{draft_id}/save
- /api/admin/ontology/dry-run

`POST/GET /drafts` create and list drafts; `GET/PUT/DELETE /drafts/{id}` read,
edit and discard one. `POST …/import` translates a pasted or uploaded
ontology (the producer's YAML) into the draft, reporting the leftovers the
translator could not place structurally (mirrors the allowlisted
`/api/admin/metrics/import`). `POST …/save` validates the frozen draft against
the vendored Ossie schema and materializes it into a semantic model through
the same path `agnes admin semantic import` uses. `POST /dry-run` runs
the draft's current types over one selected document through the server-side
LLM and returns proposed facts/edges plus a **not-captured** block; it is a
typed `501` when no LLM provider is configured. Admin-only authoring with no
analyst CLI/MCP analogue (the ontology is consumed as a semantic model, which
has its own surface).

### `/api/admin/contributed-skills` — Contributed skill management

Admin-only CRUD for the Agnes Contributed marketplace. `POST` wraps a pasted `SKILL.md` in a one-skill plugin and publishes it; `GET` lists contributed plugins with their granted group; `DELETE` removes a plugin and clears its grants. Backs the `/admin/contribute-skill` page, `agnes admin skill list/contribute/delete` CLI, and `list_contributed_skills`/`contribute_skill`/`delete_contributed_skill` MCP tools.

These endpoints are NOT gated by `features.contribute_skill_enabled` — that flag hides the `/admin/contribute-skill` WEB PAGE only (off by default since the admin cleanup; the Library's skill builder is the supported path). The API, CLI and MCP surfaces keep working, so automation that publishes contributed skills is unaffected.

- /api/admin/contributed-skills
- /api/admin/contributed-skills/{name}

### `/api/admin/datasource-secrets` — Datasource credential management

Admin-only, write-only vault for datasource secrets (`KEBOOLA_STORAGE_TOKEN`, `BIGQUERY_SERVICE_ACCOUNT_JSON`). Values are encrypted via `AGNES_VAULT_KEY`; the GET endpoint returns presence/source status only, never the value.

- /api/admin/datasource-secrets
- /api/admin/datasource-secrets/{name}

`POST /api/admin/validate-gws-credentials` format-checks a Google Workspace OAuth `client_id` (no network call, no persistence) for the UI "Test" button; returns `{"valid": bool}`.

- /api/admin/validate-gws-credentials

### `/api/admin/ai/key` — AI key

Admin-only, write-only vault secret `ai/api_key` (writes need a super admin while super admin mode is on). `GET` → `{set}` (presence
only), `PUT {value}` → `204` (`422` empty, `409 vault_key_not_configured` or
`vault_key_invalid`), `DELETE` → `204`. The AI features read the row on every
call and prefer it over `ai.api_key` in the configuration; after a `DELETE`
that configured key, if any, applies again. The value is never returned or
audited (`ai.key.update`, `ai.key.read`). CLI: `agnes admin ai-key
status|set|clear` (`set` reads the key from a hidden prompt or one line of
stdin, never argv); no MCP tool (vault writes are never MCP-exposed).

- /api/admin/ai/key

### `/api/admin/slack-secrets` — Slack secret management

Writes need a super admin while super admin mode is on.

- /api/admin/slack-secrets
- /api/admin/slack-secrets/{name}

### `/api/admin/wallet` - Agent Wallet key and RPC provisioning

Admin-only, write-only (writes need a super admin while super admin mode is on). Writes need a human credential (an interactive session
or your own full-surface PAT); an agent or stack-surface credential gets 403.
Never MCP-exposed. Answers `501 requires_postgres_backend` on DuckDB.
`PUT /rpc-url` takes `{url, network?}`: each network (`base-sepolia`, `base`)
keeps its own RPC URL, `network` defaults to the configured `wallet.network`,
and an unknown network is `422 unsupported_wallet_network`. `GET /secrets`
answers `{key, rpc_url, rpc_urls, address}`, where `rpc_url` is the configured
network's presence and `rpc_urls` maps every network to its presence.
`PUT /key` answers `409 purchases_in_flight` when the configured network
differs from the live wallet's and that wallet still has reserved or signed
purchases.

- /api/admin/wallet/key
- /api/admin/wallet/rpc-url
- /api/admin/wallet/secrets

### `/api/admin/wallet/catalog` - x402 discovery catalog freshness

Admin-only (`require_admin` on each route). Answers `501 requires_postgres_backend`
on DuckDB, also while the `wallet` switch is off. `GET /api/admin/wallet/catalog`
answers `{wallet_enabled, last_success_at, last_failure_at, last_error,
item_count, stale, refresh_interval_seconds}` for the instance's copy of the
x402 discovery catalog that `GET /api/v1/wallet/services` searches. Before the
first sync the timestamps are `null`, `item_count` is `0` and `stale` is `true`;
`stale` is also `true` when the last complete refresh is more than twice
`refresh_interval_seconds` old. `last_error` is upstream text, untrusted.
`POST /api/admin/wallet/catalog/refreshes` queues the `wallet-catalog-sync` job
under the scheduler's own idempotency key and answers `202 {job_id, deduped}`;
`deduped: true` means a refresh already queued or running was joined. `409
{code: "wallet_disabled"}` while the `wallet` switch is off. Audited as
`wallet.catalog.read` and `wallet.catalog.refresh`. CLI: `agnes admin wallet
catalog status|refresh`; MCP: `wallet_catalog_status`
(admin-gated, read only; the refresh has no MCP tool). `GET /api/v1/wallet/services` carries the same freshness as
`catalog_stale` and `catalog_refresh_interval_seconds`.

- /api/admin/wallet/catalog
- /api/admin/wallet/catalog/refreshes

### `/api/v1/wallet/allowances` and `/api/v1/wallet/mandates` - Spending Allowances and Mandates

A wallet manager (an admin or a holder of the Agent Wallet `default` grant) sets
each user's Spending Allowance; a user then gives one agent a Spending Mandate
drawn from it. Amounts are decimal USD strings (at most 6 decimals). Writes need
a human credential (an interactive session or your own full-surface PAT); an
agent or stack-surface credential gets 403. Creating a mandate is off (404) while
the `wallet` switch is off; listing and revoking keep working. Never MCP-exposed.
The 403 `detail` is `{code, message}` and the code names the credential:
`stack_surface_credential` (a stack-surface PAT such as the one `agnes auth login`
stores; the message says to create a full-surface token on the profile page and
load it with `agnes auth import-token`), `agent_pat_not_allowed`,
`restricted_principal_not_allowed`, `sandbox_credential_not_allowed` (the last
three never suggest a stronger token), `credential_surface_not_allowed`,
`storage_token_not_allowed` and `service_token_not_allowed`. Session-only routes
answer `interactive_session_required` with the same `{code, message}` shape.
`PUT /allowances/{user_id}` takes a user id or an email (`404 user_not_found`
when neither matches) and `{daily_usd, monthly_usd, frozen, frozen_reason?}`;
freezing a person who is not frozen yet needs `frozen_reason` (`422
reason_required`). An edit sends the `updated_at` it started from as
`expected_updated_at`; when the allowance changed since, the write is `409
allowance_changed` instead of reverting the other change. `PUT
/allowances/{user_id}/freeze` (`agnes admin wallet allowance freeze|unfreeze`)
takes `{frozen, reason?}` and changes only the freeze (a reason is required to
freeze, `404 allowance_not_found` for a person without an allowance). Both return `{before, after, exposure_before, exposure}`, where
`before` and `after` carry the person as `{id, name, email, deleted}`, who froze
them and why, and the two exposures are the person's Remaining Exposure just
before and after the change, each with its own `as_of`. `GET /allowances` (manager or Finance Reader) adds `used_today_usd`,
`pending_today_usd`, `used_month_usd` and `pending_month_usd`, counted by
reservation date in UTC. `DELETE /mandates/{mandate_id}` (optional `reason`
query parameter) is for the mandate's own Funding User; a manager revoking
someone else's mandate gets `403 finance_revocation_required` and uses the
finance revocation below. `PATCH /mandates/{mandate_id}` edits the caller's own
active mandate with the same human-credential gate as creating one (never MCP):
the body holds the `expected_revision` the caller read (every mandate carries a
`revision`, starting at 1 and rising by one per edit) and only the fields to change
among `task`, `amount_usd`, `per_purchase_cap_usd` (`null` removes the cap, an
omitted field is kept), `expires_at` or `expires_in_days`. The funding person, agent,
session and period never change. A mandate edited since answers `409
mandate_revision_conflict` whose `detail.mandate` is the current mandate; a purchase being reserved on it `409
purchase_in_flight` (retry in a moment); a mandate that is not active `409
mandate_not_active`; an amount below the settled usage (lifetime, or the current
UTC month for a monthly mandate) plus every unresolved purchase `409
amount_below_usage`. `422` codes: `task_required`, `task_is_placeholder` (the task
is interface text), `task_too_long`, `invalid_amount` (the resulting cap would exceed the
amount), `expires_in_the_past`, `invalid_field` and `no_changes`. A task change, a
removed or raised cap, a raised amount or a later expiry re-checks the allowance as
creation does (`403 allowance_missing`, `403 allowance_frozen`). The edit is audited as
`wallet.mandate.updated` with the before and after limits and revisions, never the
task text. A purchase whose intent check ran before the edit is refused with
`mandate_changed` and the agent retries it. Both `POST /mandates` and the edit refuse a
task that is only interface text (`422 task_is_placeholder`). Every mandate view
(`POST`/`PATCH`/`GET /mandates` and the finance reads below) carries
`authorization_ceiling_seconds`, the payment window for newly signed payments
(`wallet.authorization_validity_seconds`, default 900, read on every call; a
merchant's `maxTimeoutSeconds` is honoured up to it), and
`authorization_ceiling_error`, set with a `null` window when the instance value
is invalid. Answers `501 requires_postgres_backend` on DuckDB.

Allowed spenders: `POST /mandates` and `PATCH /mandates/{mandate_id}` take `spenders:
[{type: "user"|"group", id}]` (a user is an id or an email), the whole list of people and
groups allowed to spend from the agent owner's standing mandate; on `PATCH` an omitted
field keeps the list and `[]` empties it. Only the agent owner may set it, on a standing
mandate (`422 spenders_owner_only`); at most 50 entries (`422 too_many_spenders`); a user
must exist (`422 spender_not_found`) and be able to run the agent (`422
spender_cannot_run_agent`); a group must exist (`422 spender_group_not_found`). A
non-owner who sends `spenders` gets `404 mandate_not_found` before any entry is resolved.
Terms and spenders in one `PATCH` are applied in a single transaction with one revision bump
and one `wallet.mandate.updated` audit record. Removing spenders alone is allowed while a
purchase on the mandate is `reserved`; adding one, or any term change, answers `409
purchase_in_flight`. `MandateView.spenders` and `FinanceMandateView.spenders` are
returned to the funding person and to wallet finance only, never to a spender.

`GET /finance/mandates` (manager or Finance Reader; `status`
`active|revoked|expired`, `user_id`, `agent_id`, `cursor`, `limit` 1..200
default 50) returns `{mandates, next_cursor, last_page, total, as_of}`; each
mandate carries its usage in its `usage_window` (the current UTC month for a
monthly mandate, its lifetime otherwise) and its `effective_limits` (allowance
remainders, per-purchase cap, wallet availability). A cursor used under other
filters is `422 invalid_cursor`. `PUT /finance/mandates/{mandate_id}/revocation`
(manager, human credential) takes `{reason}` (`422 reason_required`), returns
`{before, after, exposure_before, exposure}` (the mandate's Remaining Exposure
before and after, each with its own `as_of`), and answers `404 mandate_not_found` or `409
mandate_not_active`. `GET /people` (manager, human credential; `q` of at least 2
characters, `limit` 1..10) searches active people to assign an allowance to;
`GET /finance/funding-users` (manager or Finance Reader, same parameters) finds
only people who hold an allowance or funded a purchase. Both return people as
`{id, name, email, deleted}`. `GET /finance/people/{user_id}` (manager or
Finance Reader) returns one person by id when they appear on wallet records:
an allowance holder, a mandate's or purchase's Funding User, or a person
recorded acting on an allowance, mandate, wallet, Merchant or notice; anyone
else is `404 user_not_found`. The /wallet person page uses it. The reads are
on MCP as `wallet_mandates` and `wallet_funding_users`; `/people`,
`/finance/people/{user_id}` and the writes are never MCP-exposed.

- /api/v1/wallet/allowances
- /api/v1/wallet/allowances/{user_id}
- /api/v1/wallet/allowances/{user_id}/freeze
- /api/v1/wallet/mandates
- /api/v1/wallet/mandates/{mandate_id}
- /api/v1/wallet/finance/mandates
- /api/v1/wallet/finance/mandates/{mandate_id}/revocation
- /api/v1/wallet/people
- /api/v1/wallet/finance/people/{user_id}
- /api/v1/wallet/finance/funding-users

### `/api/v1/wallet/overview`, `/finance/*`, `/merchants`, `/notices`, `/freeze` - Agent Wallet finance

Reads and exports need a wallet manager (an admin or a holder of the Agent
Wallet `default` grant), an investigator (the `finance-investigate` grant) or a Finance Reader (the `finance-read`
grant); the controls need a manager with a human credential. Acknowledging and resolving a notice needs a manager or an
investigator with a human credential (`403 wallet_grant_required` otherwise); an investigator has no spending control. None is gated by the `wallet`
switch, and every route answers `501 requires_postgres_backend` on DuckDB. All
dates are UTC ISO-8601 and `until` is exclusive. A figure that cannot be
computed is `null` with a reason, never zero.

`GET /overview` returns the wallet's `address`, `network`, `status` with who
changed it and why, `current` (ledger balance, pending, signed subset and
available, all from one snapshot with its `as_of`), `chain` (the on-chain USDC
balance with its `observed_at`, or `null` with `error` `not_configured`,
`chain_unavailable` or `chain_mismatch`), `balance_check` (`ok|shortfall|unknown` from the chain balance at one
recent block against the ledger minus every signed purchase, independent of reconciliation; `shortfall_usd`, `block`,
`observed_at`, and `unknown_reason` when no verdict was possible; a lower bound, not an attribution), `reconciliation` (`current`,
`delayed` or `halted`), `settled_today_usd` and `settled_month_usd` (by
reservation date), `last_deposit`, `action_items` (live conditions first, then every unresolved notice of a condition or an
investigation, any age, capped, with `action_truncated`), `activity_items` (notices that only inform, resolved or
not, from the attention window, capped separately, with `activity_truncated`), `can_control` and `can_manage_notices`.
This replaces the earlier single `attention` list and `attention_truncated`. A notice item carries `kind`, `severity`,
`workflow` (`condition|investigation|activity`), `status`, `title`, a plain-text `message` that may quote untrusted text,
`resolved_automatically` and the usual acknowledged and resolved fields.

`GET /finance/purchases` (`user_id`, `agent_id`, `merchant_id`, `mandate_id`,
repeatable `state`, `since`, `until`, `sort` `reserved_at|amount`, `order`,
`cursor`, `limit` 1..200 default 50) returns `{purchases, next_cursor,
last_page, total, applied_filters, sort, order, timezone, as_of}`; each row
names its Funding User and agent as `{id, name, deleted}` references, its
`delivery_outcome`, its `kind` (`fetch` or `access`, a Purchased Access), and
the `response_size` and `response_sha256` of the delivered response (an access
purchase keeps no body or headers). `format=csv` streams every matching row from one snapshot,
with the snapshot time in `X-Export-As-Of`; cells that start with `=`, `+`, `-`
or `@` are prefixed with `'`. `GET /finance/purchases/{purchase_id}` adds the
mandate, a timeline of lifecycle events (`at: null` when the time was not
recorded), the settlement with its block and explorer link, delivery details
and technical fields (`404 purchase_not_found`).

`GET /finance/reconciliation` (`since`, `until`, default the current UTC month)
returns the period's cash by chain date (`opening_usd`, deposits, settled and
unexplained outflows, `closing_ledger_usd`, the count of entries dated by
recording time, and a bridge from reservation-date spending) apart from the
`current` figures and the chain balance (`404 wallet_not_provisioned` without
a wallet). `period.complete` is true only once the period has ended and
reconciliation has read the chain through its end; `period.reconciled_through`
is the time of the last block it read. `current.unreconciled_difference_usd`
(chain minus ledger) is given only while reconciliation is current, otherwise it
is null and `unreconciled_difference_unknown_reason` says why
(`reconciliation_not_current`, `chain_balance_unknown`, `ledger_balance_unknown`);
pending purchases and deposits not yet read explain a non-zero value. `GET
/finance/ledger` (`since`, `until`, `kind`, `cursor`, `limit` 1..200) returns
journal entries newest chain date first, each with `occurred_at`, `recorded_at`
and `time_basis`. Paging is a live view: an entry recorded later with an earlier
chain date can land on a page already read; `format=csv` streams every entry
from one snapshot like the purchases export and is the complete record. A
server streams at most `wallet.export_max_concurrent` CSV exports at once (more
are `429 export_busy` with `Retry-After`), and an export that waits longer than
`wallet.export_timeout_seconds` on a database read or a stalled download is cut
off. `GET
/finance/exposure` (`scope` `wallet|user|mandate|merchant`, `id`, required
except for the wallet) returns the Remaining Exposure of that scope with its
`as_of` (`404 exposure_scope_not_found`).

`GET /merchants` lists Merchants with spend, `purchase_count`,
`settled_count`, the agent that first used them and who last changed their
status. `GET /notices` (`limit` 1..500 default 50, optional `kind`, keyset
cursor `before` plus `before_id`) returns `{notices}`, each with `severity`,
`incident_key` and the related record, newest first.

`PATCH /merchants/{merchant_id}` takes `{status: observed|blocked|promoted,
reason?, daily_usd?, monthly_usd?}` (`reason` required to block, both amounts to
promote). `POST /freeze` and `POST /resume-scan` take `{reason}` (`422
reason_required`), `POST /unfreeze` takes an optional `reason` (`resume-scan`
also an optional `wallet_id`, default the live wallet); a reason longer than
500 characters is `422 reason_too_long`. Freeze and unfreeze answer `409` when
the wallet is already there; resume-scan answers `409 scan_not_halted` when it
is not halted, and while a wallet is halted every new purchase is refused with
`wallet_halted`. Every control returns `{before, after, exposure_before,
exposure, after_is_current}` and is audited with the actor, the reason and the
before and after state. A key rotation while the wallet is frozen creates the
new wallet frozen. Reads are on MCP as `wallet_overview`, `wallet_purchases`,
`wallet_purchase`, `wallet_reconciliation`, `wallet_ledger` and
`wallet_exposure`; the controls are never MCP-exposed.

- /api/v1/wallet/overview
- /api/v1/wallet/finance/purchases
- /api/v1/wallet/finance/purchases/{purchase_id}
- /api/v1/wallet/finance/reconciliation
- /api/v1/wallet/finance/ledger
- /api/v1/wallet/finance/exposure
- /api/v1/wallet/merchants
- /api/v1/wallet/merchants/{merchant_id}
- /api/v1/wallet/notices
- /api/v1/wallet/freeze
- /api/v1/wallet/unfreeze
- /api/v1/wallet/resume-scan

### `/api/v1/wallet/finance/trend`, `/top`, `/agents`, mandate and notice detail, `/notice-settings` - Agent Wallet trends and notice workflow

The reads need a wallet manager or a Finance Reader, the notice workflow needs
a manager with a human credential, and `/notice-settings` needs only a human
credential. Every route answers `501 requires_postgres_backend` on DuckDB.

`GET /finance/trend` (`since`, `until` as UTC days, default the 30 days ending
tomorrow, at most 366; `basis` `reservation|chain`) returns `{basis, timezone,
as_of, since, until, previous_since, previous_until, days, total_usd,
pending_total_usd, previous_total_usd, change_pct, current_period_complete,
recorded_basis_entries, previous_recorded_basis_entries,
reconciled_through_block, scan_checked_at}`; every day is listed and a day
without purchases is zero. The reservation basis carries pending spend and
nulls the chain-only fields; the chain basis has no pending figure and counts,
per period, settlements dated only by their recording time. `change_pct` is
`null` without a previous total, and `current_period_complete` is false while
the period includes today. `GET /finance/top` (`dimension`
`merchant|person|agent`, `since`, `until`, `limit` 1..20 default 5) ranks by
settled, then pending spend, then id; `purchase_count` counts settled and
pending purchases. `GET /finance/agents` (`q`, `limit` 1..200) lists the agents
that made a purchase or hold a Spending Mandate as `{id, name, deleted}`. `GET
/finance/mandates/{mandate_id}` returns one Spending Mandate with its usage in
the current window (`404 mandate_not_found`).

`GET /notices/{notice_id}` returns one notice with `status`
(`open|acknowledged|resolved`), `workflow` and `resolved_automatically` (true when Agnes closed it itself after the
condition recovered: `resolved_by` is null and the note starts "Resolved automatically"), who acknowledged and resolved it and when, the
resolution note and `incident_key` (`404 notice_not_found`); `GET /notices`
also takes `status`. `PUT /notices/{notice_id}/acknowledgement` and `PUT
/notices/{notice_id}/resolution` (`{note}`, 1..1000 characters, `422
note_required` / `note_too_long`) return `{before, after, after_is_current}`,
answer `409 notice_already_acknowledged` / `notice_already_resolved`, and are
audited with the actor and the before and after state; neither hides the live
condition a notice reports. The overview's `action_truncated` says when
older unresolved notices were left out of `action_items`. `GET /notices` also returns `can_manage_notices`, and
`status=unresolved` lists open and acknowledged notices together. `GET`/`PUT /notice-settings`
(`{email_mode?: all|urgent|none, muted_kinds?: [kind]}`, `422 invalid_email_mode`,
`422 notice_kind_not_mutable` for a kind in the Needs action lane or an urgent
kind) read and set the caller's own email preference and the informational
notice kinds they hide from their own Recent activity and in-app and email
delivery, and return `{email_mode, muted_kinds, mutable_kinds: [{kind, label}],
eligible_for, email_available, explanation}`. Hiding never changes `GET /notices`
or `action_items`. Reads are on MCP as `wallet_spend_trend`,
`wallet_top_spend`, `wallet_agents`, `wallet_mandate` and `wallet_notice`; the
notice workflow and the settings are never MCP-exposed.

- /api/v1/wallet/finance/trend
- /api/v1/wallet/finance/top
- /api/v1/wallet/finance/agents
- /api/v1/wallet/finance/mandates/{mandate_id}
- /api/v1/wallet/notices/{notice_id}
- /api/v1/wallet/notices/{notice_id}/acknowledgement
- /api/v1/wallet/notices/{notice_id}/resolution
- /api/v1/wallet/notice-settings

### `/api/v1/wallet/purchases` and `/api/v1/wallet/status` - Wallet Purchases (agents only)

Two callers reach these routes, both agents. A live agent run calls them
under that run's own session identity and spends the session's Spending
Mandate (or the standing one the session's user gave the agent): on the
native runner through its in-sandbox `paid_fetch` and `wallet_status` tools
and the chat relay, on the `kai-agent` engine through the MCP foundation tools
`wallet_paid_fetch` and `wallet_status` served at `/api/kai/mcp`. The
engine's MCP credential is either the agent's session identity (a
scope-limited agent) or, for an unrestricted agent run by its owner, the
owner's MCP token carrying the server-minted `chat_session_id` claim; the
spender is that session's agent and the funding user its owner, and a token
whose session belongs to someone else, or has no agent, is refused. An agent PAT (`agnes
wallet buy`, `agnes wallet status`) may call exactly `POST /purchases`,
`GET /status`, `GET /services` and the Purchased Access routes below, and
nothing else under `/api/v1/wallet`; it spends the standing
Spending Mandate the agent's current owner gave it, with no session, and a PAT
of a system-owned agent gets `403 wallet_system_agent`. Any other credential (a
person's own PAT, a browser session, an MCP connector token with no chat
session) gets `403 wallet_requires_agent`, whose `detail.message` tells a
person to use an agent token (created in the agent's Spending section on
`/agents`) or to ask the agent in chat. On MCP the three wallet agent
routes are `wallet_paid_fetch`, `wallet_status` and `wallet_discover`, listed
only while the `wallet` switch is on; `wallet_paid_fetch` mints the
idempotency key when the caller sends none and returns it, decodes a UTF-8
body to text capped at 200 KB, and runs without an approval card on both
engines because the mandate is the approval.
`POST /purchases` takes `{url, method, body_base64?, headers?, max_amount_usd?,
purpose, expected_deliverable, idempotency_key, quote_only?}`; `max_amount_usd`
is required and positive for a purchase, and a `quote_only` call may omit it or
send `0`. The server fetches the HTTPS
URL and, when the merchant answers 402 with x402 terms, pays it from the Agent
Wallet within the agent's Spending Mandate, then returns `{paid, delivered,
state, purchase_id, amount_usd, merchant, status, headers, body_base64,
truncated, response_available}`. With `quote_only: true` it stops after
checking the terms against the wallet, the mandate, `max_amount_usd` (when
given) and the merchant, including the per-purchase limits the purchase would
hit (`over_purchase_cap` for the mandate's per-purchase cap or the merchant's
published maximum, `over_instance_ceiling`), and returns `{quoted: true, amount_usd, merchant, pay_to, network,
asset, resource}` with nothing reserved, signed or paid (audited as
`wallet.quote`, not `wallet.purchase`); a resource that is not behind a paywall
comes back unpaid as usual. Repeating an `idempotency_key` with the same
request returns the stored result instead of paying again. Every refusal is
`402 {error, detail}` with `error` naming the reason (`wallet_disabled`,
`no_active_mandate`, `mandate_exhausted`, `over_max_amount`, `mandate_changed`,
`mandate_task_not_actionable` (the intent check found the mandate's task describes
nothing to buy; its funding person edits the task), `intent_rejected` (its
`detail` gives the check's reason, flattened to one line and length-capped, and
quotes the mandate task it was judged against), ...); malformed
input is `422 invalid_request`, an unreachable merchant `502
merchant_unreachable`, an unreachable chain `503 chain_unavailable`, and any
other failure `503 purchase_failed` with no detail. An invalid
`wallet.authorization_validity_seconds` is `402 authorization_ceiling_invalid`:
nothing is signed and the purchase is released. `duplicate_intent` covers an
identical request on the same mandate that is still `signed` (whatever its age)
or was reserved or settled within `wallet.duplicate_window_seconds`. Each send of
a signed purchase, the first included, re-checks the wallet, the allowance, the
mandate, the merchant's origin and the run; a refused send comes back as a `200`
outcome with `state: signed`, `delivered: false` and `refusal` naming the reason,
and the purchase stays outstanding until the chain resolves it. `GET
/status` returns the mandate's task, remaining and outstanding USD, recent
purchases, the payment window for newly signed payments
(`authorization_ceiling_seconds`, `authorization_ceiling_error`, also without an
active mandate), and the wallet's network (`network`, `network_caip2`,
`network_label`) with `funds`: `real` on Base mainnet, `test` on Base Sepolia.
An `unsupported_terms` refusal names both the wallet's network and what the
merchant offered. Answers `501 requires_postgres_backend` on DuckDB.

Whose budget pays is decided by one resolver: the caller's own active mandate first (an
exhausted one refuses and never falls back), then the agent owner's standing mandate that
lists the caller, directly or through a group. `GET /status`, a purchase result and a
Purchased Access purchase carry `funding: {source: own|shared|none, payer_name?,
switched_from?, notice?}`; `switched_from` and `notice` appear when the caller's own mandate
expired or was revoked and the shared budget paid. For `shared` funding `/status` returns
`remaining_usd: null`, `outstanding_usd: null`, `mandate_id: null` and only the caller's own
recent purchases. A caller on neither budget gets `402 no_active_mandate` with the same
text whether or not the owner has a mandate. `GET /api/v1/wallet/funding?agent_id=` (person
credential) returns the same `funding` plus `mandate_id` for `own`; an unknown agent and an
agent the caller cannot run both answer `404 agent_not_found`. Audited as
`wallet.funding.read`; MCP `wallet_funding`, CLI `agnes wallet funding --agent`.

- /api/v1/wallet/purchases
- /api/v1/wallet/status
- /api/v1/wallet/funding

### `/api/v1/wallet/my/purchases` - Your purchase history

`GET /my/purchases?agent=&status=&since=&until=&cursor=&limit=` answers "what
have I bought?": the caller's own Wallet Purchases, newest first, matched on
the purchase's immutable funding user so history stays after a Spending
Mandate expires or is revoked. Read-only and not money-capable, so it accepts
an interactive session, a person's own user PAT of any surface (including the
stack-surface login PAT) and an ordinary chat session's own identity (the
session owner's history). A connector (MCP-OAuth or headless-MCP) or sandbox
credential bound to no conversation is `403 wallet_history_not_available`;
it never defaults to the person view. Any agent run, whatever the agent's scope mode, sees
only what that agent bought for the run's funding user (`scope.kind` is
`agent`); only a session not bound to an agent gets the person view. Asking
for another agent is `403 wallet_history_agent_scope`. A durable agent PAT is refused (`401`, the
agent-PAT route allowlist; the resolver also answers `403
wallet_history_agent_token`), as is a co-drive or data-app credential
(`403 wallet_history_not_available`). Answers `404 wallet_disabled` while the
`wallet` switch is off and `501 requires_postgres_backend` on DuckDB.

The response carries `scope` (`{"kind": "person"}` or `{"kind": "agent",
"agent_id": ...}`) so an agent-scoped answer is never presented as the whole
history, `totals` (`purchases`, `settled_usd`, `outstanding_usd`,
`outstanding_purchases`) computed over every purchase matching the filters and
from the same snapshot as the page, and `purchases`. Settled spend is money
paid; outstanding exposure is held by a purchase not yet settled or released.
Each purchase has `payment_state` and `delivery_outcome` as separate fields
(a settled payment is not proof the goods arrived), `amount_usd`, `purpose`,
`agent`, `mandate_id`, `merchant`, `kind` and timestamps. `resource_url` has
its query string, credentials and secret-looking path segments removed; no signature, credential, request or
response body is returned. `merchant`, `purpose` and `resource_url` are
untrusted text (`untrusted_fields`). Pages are keyset-paged: pass `next_cursor`
back as `cursor` with the same filters; a cursor reused under other filters or
by another caller is `422 invalid_cursor`. CLI `agnes wallet purchases`
(`--cursor`, `--all`), MCP
tool `wallet_my_purchases`.

- /api/v1/wallet/my/purchases

### `/api/v1/wallet/access` - Purchased Access

A Purchased Access is prepaid access an agent bought from a Merchant through a
reviewed Access Adapter (release one: `apify`), shared within its Funding
User's reach and called through Agnes. The credential stays in the vault: no
route returns it, and it never appears in an audit record. Every route
resolves its caller once (an agent PAT, an agent run's session, the MCP
bridge, or a person) and answers `501 requires_postgres_backend` on DuckDB.
An agent PAT may call exactly these six routes. A manager is the buying agent
acting for its Funding User, or that Funding User with a human credential.

`POST /access` (`agnes wallet access buy`) takes `{adapter, amount_usd,
purpose, sharing?, renew_access_id?, idempotency_key, quote_only?}` and buys
with the calling agent's Spending Mandate, under the same rules and refusals as
`POST /purchases`. Only an agent can buy (`403 wallet_requires_agent`), and the
`wallet` switch gates it (`404` when off). `sharing` lists `self`, `everyone`
or `group:<id>` for groups the Funding User belongs to; `renew_access_id`
buys the next generation of an access the caller manages and keeps its
sharing. A `renew_access_id` the caller can neither manage nor use is refused
`access_not_found`, the same as an unknown id. It returns the access view (below), `201` when created and `200` for
a replay of the same key. With `quote_only` it returns the Merchant's terms
(`{quoted: true, ...}`) and creates nothing. A refusal is `402 {error,
detail}` (`no_active_mandate`, `invalid_sharing`, `renewal_in_flight`,
`access_revoked`, `sharing_beyond_reach`, ...), an unreachable Merchant is
`502 merchant_unreachable`, and an unreachable chain or a failed purchase is
`503`.

`GET /access?adapter=&limit=&offset=` (`agnes wallet access list`) lists the
accesses the caller manages or that are shared with it, in any status, newest
first, as `{accesses: [...], next_offset}`. `limit` is 1-200 (default 50), and
`next_offset` is the `offset` of the next page, or `null` on the last one. Each access view is `{access_id, mcp_source_id, adapter, status,
expires_at, balance_usd, balance_status, balance_observed_at, sharing:
{everyone, group_ids, locked}, buying_agent_id, funding_user_id, manager_user_id,
purchase_id, purchase_state, tools, mutating_tools, is_manager}`. `funding_user_id`
is the payer of the access's current generation (the active one, else the
newest) and `manager_user_id` the owner who manages sharing and renewal; today
they are the same person. `mutating_tools` names
the tools that run paid actions at the Merchant (`apify_call_actor`). An unknown adapter is `422
access_adapter_unknown`. The `/agents` page offers each active one as a
connection labelled "Purchased access: <adapter> (expires …)" and says which
tools spend its prepaid credit.
`GET /access/{access_id}` (`agnes wallet access show`) returns one view. It
answers `404 access_not_found` unless the caller manages the access or it is
shared with the caller (in any status), whether or not the access exists. Listing, reading and calling are
not gated by the `wallet` switch.

`PUT /access/{access_id}/sharing` (`agnes wallet access share`) takes
`{sharing: [...]}` and replaces the sharing. An access the caller can neither
manage nor use is `404 access_not_found`, a recipient gets `403
not_access_manager` (before the values are checked), a group outside the Funding User's groups `403
sharing_beyond_reach`, widening while finance has locked it `403
sharing_locked`, a revoked access `403 access_revoked`, and a malformed value
`422 invalid_sharing`.

`GET /access/{access_id}/usage?since=&group_by=user|agent|group|tool`
(`agnes wallet access usage`) returns `{access_id, group_by, since, rows:
[{key, total, started, ok, denied, upstream_error, timeout, cancelled,
unknown}]}` to the access's managers and to finance (the Agent Wallet grant
or the `finance-read` grant, with a human credential). A recipient gets `403 not_access_manager`; anyone
else gets `404 access_not_found`. Rows
never carry arguments, results or credentials.

`POST /access/tools/{tool}/call` (`agnes wallet access call`) takes
`{arguments, access_id?}` and calls one adapter tool (`apify_search_actors`,
`apify_fetch_actor_details`, `apify_call_actor`, `apify_get_actor_run`,
`apify_get_dataset_items`). Without `access_id` it uses the caller's own
usable access first, then the shared one that expires last. It returns
`{ok, access_id, usage_id, result: {text, data}, truncated}`. The result is
untrusted Merchant data, scrubbed of credentials and capped at
`wallet.access_max_result_bytes`. Errors are `{error, detail?, access_id?,
usage_id?, result?}`:

- `404` for `access_tool_unknown`, `no_purchased_access` and `access_not_found`.
- `422` for `invalid_arguments`.
- `403` for a denial: `access_revoked`, `access_expired`, `access_not_active`,
  `access_not_shared_with_you`, `connection_not_in_scope` or
  `caller_unresolved`.
- `429 rate_limited` with `Retry-After: 60`.
- `503` for `credential_unavailable`.
- `502` for `upstream_error` (with the Merchant's scrubbed message in
  `detail`, or its error result in `result`), `destination_refused` and
  `response_too_large`.
- `504` for `timeout`.

Every call, including a refused one, is recorded as Access Usage. The usage
row takes its credential kind from the server and stores the
`X-Agnes-Transport` header only as the client reported it.

- /api/v1/wallet/access
- /api/v1/wallet/access/{access_id}
- /api/v1/wallet/access/{access_id}/sharing
- /api/v1/wallet/access/{access_id}/usage
- /api/v1/wallet/access/tools/{tool}/call

### `/api/v1/wallet/finance/access` - Purchased Access for finance

Finance (an Admin or a holder of the Agent Wallet grant) sees and controls
every Purchased Access; a Finance Reader (the `finance-read` grant) reads the
list and the usage, JSON or CSV, and every write refuses it with `403`. None of these routes is gated by the `wallet` switch,
the writes need a human credential, an agent credential is refused, and every
route answers `501 requires_postgres_backend` on DuckDB. Errors are `{error,
detail?}`.

`GET /finance/access?status=&adapter=&funding_user_id=&limit=&offset=`
(`agnes admin wallet access list`; `funding_user_id` keeps accesses the person
paid for in any generation) lists every access, newest first, as
`{accesses: [...], next_offset}` (`limit` 1-500, default 100). Each entry is
the access view above plus `created_at`, `sharing_locked_by`,
`sharing_locked_at`, `revoked_by`, `revoked_at`, `revoked_reason`, `usage`
(its Access Usage counted per outcome), `generations` and `reprovisionable`,
and the readable names `merchant_name`, `buying_agent_name`,
`funding_user_email`, `funding_user_name`, `manager_user_email`,
`manager_user_name` (each `null` when the agent or person
no longer exists) and `group_names` (`{group_id: name}` for the groups it is
shared with). `status` includes `failed` (the purchase was refused or released, nothing was
paid). Each generation is `{generation, status, outcome, payer_user_id,
spent_by_user_id, failure_reason, paid, amount_usd, purchase_id, purchase_state, expires_at, activated_at,
created_at}`; `outcome` is `active`, `pending`, `superseded`,
`failed_unpaid`, `failed_paid`, or `paid_lost_activation` for a paid
generation that a newer generation beat to activation. `reprovisionable` is
true when the newest generation failed after payment and its captured
response is still kept, whether the access itself failed or a renewal failed
while an older generation stays active. A balance that could not be read is
`balance_status: unknown`, never zero.

`GET /finance/access/usage?since=&until=&group_by=user|agent|group|access|tool&format=json|csv`
(`agnes admin wallet access usage`) returns `{access_id: null, group_by,
since, until, note, rows}` with the same row shape as the per-access usage. A
call allowed through several groups counts in each of them, so `group` totals
overlap; `note` says so, and in the CSV it is the first row.

`PUT /finance/access/{access_id}/revocation` (`agnes admin wallet access
revoke`) takes `{reason}` and revokes the access for good: the next call is
`403 access_revoked`, its MCP source is disabled, and no sharing change or
renewal undoes it. Revoking again returns the view unchanged. The reason is
kept on the access, and the audit record carries who revoked it, the reason
and the state before and after, like every wallet control.

`PUT /finance/access/{access_id}/sharing` (`agnes admin wallet access narrow`)
takes `{sharing: [...], reason}`, narrows and locks in one step, and returns the view.
Widening is `403 finance_can_only_narrow`, a revoked access `409
access_revoked`, a malformed value `422 invalid_sharing`. While locked, a
manager may narrow but widening is `403 sharing_locked`.
`DELETE /finance/access/{access_id}/sharing-lock?reason=...` (`agnes admin wallet access
unlock`) lifts the lock (`204`; a revoked access is `409 access_revoked`).

`POST /finance/access/{access_id}/provisioning` (`agnes admin wallet access
reprovision`) takes `{reason}`, re-runs provisioning from the Merchant's captured
response and moves no money. It is `409 nothing_to_reprovision` when nothing paid is
waiting, `409 renewal_in_flight` while a generation is being provisioned, and
`409 access_revoked` for a revoked access.

Narrow, unlock and reprovision each need a reason (`422 reason_required`) and,
like revoke, are audited with the reason and the state before and after. Every
wallet control writes its audit record in the same transaction as the change:
when the record cannot be written the change is rolled back and the call answers
`503 control_audit_failed`.

`POST /finance/access/{access_id}/test-calls` (`agnes admin wallet access
test`) takes `{tool, arguments}` and calls one read-only tool through the same
executor as every other call, under the finance person's own identity with the
credential kind `admin_test`. A tool that runs a paid action at the Merchant
(`apify_call_actor`) is `403 access_tool_not_testable`, so a test call never
spends prepaid credit. Otherwise it answers like `POST
/access/tools/{tool}/call`.

The two reads are on MCP as `wallet_access_overview`; the writes are never
MCP-exposed. Finance alerts about Purchased Access (`access.expiring`,
`access.expired`, `access.low_balance`, `access.provisioning_failed`,
`access.delivery_unrecoverable`, `access.delivery_recovered`) are listed by
`GET /api/v1/wallet/notices?kind=`.

- /api/v1/wallet/finance/access
- /api/v1/wallet/finance/access/usage
- /api/v1/wallet/finance/access/{access_id}/revocation
- /api/v1/wallet/finance/access/{access_id}/sharing
- /api/v1/wallet/finance/access/{access_id}/sharing-lock
- /api/v1/wallet/finance/access/{access_id}/provisioning
- /api/v1/wallet/finance/access/{access_id}/test-calls

### `/api/v1/wallet/services` - x402 service discovery

`GET /services?query=&max_price_usd=&limit=` searches the instance's copy of
the public x402 Bazaar discovery catalog for services the Agent Wallet can pay:
an `exact` accept on the active wallet's network (or `wallet.network` when no
wallet exists yet) in its USDC, priced at or below `max_price_usd`, with every
word of `query` (at most 10 words) in the description or URL
(case-insensitive). Returns `{network, services: [{resource, description,
method, price_usd, pay_to, network, scheme}], catalog_synced_at}`, cheapest
first and, at equal price, most recently updated first, at most `limit` (1-100,
default 20). `catalog_synced_at` is the last complete refresh (ISO 8601 UTC, or
`null`). Read-only: nothing is reserved, signed or paid, no outbound request is
made, and the `wallet` switch does not gate a search of an existing copy. Any signed-in caller may use it:
a person, an agent run's `wallet_discover` tool (in-sandbox on the native
runner, the MCP foundation tool on the `kai-agent` engine), or an agent PAT
(`agnes wallet discover`). A listing is not an endorsement; quote before
buying. A malformed `max_price_usd` is `422 invalid_request`; a catalog copy
that has never been filled is `503 discovery_unavailable` (`detail: "catalog
not synced yet"`) while the `wallet` switch is on and `404 wallet_disabled`
while it is off. Answers `501 requires_postgres_backend` on DuckDB.

The copy is filled by the `wallet-catalog-sync` worker job (light lane), which
the scheduler runs every hour on Postgres while the `wallet` switch is on. It
pages through `wallet.discovery_url` (default
`https://api.cdp.coinbase.com/platform/v2/x402/discovery/resources`) 1000
entries at a time (at most 200 pages, 20 s and 20 MB per page, 15 minutes per
run, HTTPS only, no redirects) and keeps one row per service, method and network
with its cheapest `exact` USDC price (on a tie, the most recently updated
listing). Each run writes its own copy, which readers see only once the run has
read the whole catalog: publishing it replaces the previous copy in one step. A
failed or partial run discards what it wrote, keeps the previous copy and
records the error.

- /api/v1/wallet/services

### `/api/admin/support-secrets` - support mirror secret management

Admin-only, write-only vault (writes need a super admin while super admin mode is on) for the support mirror's two shared secrets,
`AGNES_SUPPORT_INTAKE_SECRET` (this instance to the tracker) and
`AGNES_SUPPORT_PUSH_SECRET` (the tracker to this instance). Same contract as
`/api/admin/slack-secrets`: `GET` returns
`{"secrets": [{name, source, has_value, usable}], "min_length": 32}`, where
`source` is `env` / `vault` / `unset` and `usable` says whether the resolved
value clears the 32-character floor (never a value; a vault row the current
`AGNES_VAULT_KEY` cannot decrypt reads `vault`, `usable: false`, here and in the
support bundle alike); `PUT {name}` with
`{"value": "..."}` stores or rotates it (400 `unknown_support_secret`, 400 for
an empty value or one shorter than 32 characters, 409
`vault_key_not_configured` without `AGNES_VAULT_KEY`) and answers
`{name, active, source, detail}`: while the server environment sets that
variable the value is stored staged, `active: false`, `source: env`, and takes
effect once the variable is removed; `DELETE {name}` clears
it. `{name}` is the variable name; the vault rows themselves are
`support/intake_secret` and `support/push_secret`. An environment variable of
the same name always wins over the vault. Read on every request, so a write takes effect without a restart. Audit actions
`support.secret.set|clear|read`, params always empty. CLI:
`agnes admin support-secret status|set|clear` (the value comes from a hidden
prompt). Deliberately not MCP-exposed.

- /api/admin/support-secrets
- /api/admin/support-secrets/{name}

### `/api/admin/data-app-files-secrets` - hosted app file store credentials

Admin-only, write-only vault (writes need a super admin while super admin mode is on) for the access key pair of the bucket hosted apps
store their files in (`data_apps.object_store.*`, set in
`/admin/server-config`). Only the `s3` backend reads these keys; `gcs` uses the
instance's service account and `local` the data disk. `bucket_configured` is
true whenever a store is configured, whichever backend. `{name}` is `access_key` or `secret_key`, stored as
`system_secrets` rows `data_apps/object_store_access_key` and
`data_apps/object_store_secret_key`. `GET` answers
`{"secrets": [{name, has_value}], "bucket_configured": bool}` (never a value);
`PUT {name}` with `{"value": "..."}` stores or rotates it (400
`unknown_data_app_files_secret`, 400 for an empty value, 409
`vault_key_not_configured` without `AGNES_VAULT_KEY`), `DELETE {name}` clears
it. With neither stored the server uses its ambient S3 credentials; with only
one, file routes answer `503 data_app_files_unavailable`
(`credentials_incomplete`). Read on every request, so a write takes effect
without a restart. Audit actions `data_app_files.secret.set|clear|read`,
params always empty. CLI: `agnes admin data-app-files-secret
status|set|clear` (the value comes from a hidden prompt). Deliberately not
MCP-exposed.

- /api/admin/data-app-files-secrets
- /api/admin/data-app-files-secrets/{name}

### `/api/admin/jira-secrets` - Jira connector secret management

Admin-only, write-only vault (writes need a super admin while super admin mode is on) for the Jira connector's two secrets, `api_token`
(the REST API token) and `webhook_secret` (the HMAC secret Jira signs webhooks
with), stored as `system_secrets` rows `jira/api_token` and
`jira/webhook_secret`. `GET` returns
`{"secrets": [{name, source, has_value, usable}], "settings": [{name, source}]}`:
`source` is `vault` / `env` / `unset` for a secret (`usable: false` marks a
vault row the current `AGNES_VAULT_KEY` cannot decrypt, or a vault that could
not be read) and `config` / `env` /
`unset` for each non-secret `jira.*` setting, so an operator can see which
values still come from the legacy `JIRA_*` environment variables (never a
value). `PUT {name}` with `{"value": "..."}` stores or rotates it (204; 400
`unknown_jira_secret`, 400 for an empty value, 409 `vault_key_not_configured`
without `AGNES_VAULT_KEY`); `DELETE {name}` clears it (204). A stored value wins
over the environment variable, which is read only once the vault confirms it
holds no row: an unreadable row or a failed lookup fails closed and never
falls back to the environment. Read on every request, so a write takes effect without a restart.
Audit actions `jira.secret.set|clear|read`, params always empty. CLI:
`agnes admin jira-secret status|set|clear` (the value comes from a hidden
prompt). Deliberately not MCP-exposed. The non-secret settings are the `jira`
section of `/api/admin/server-config`; a patch carrying `api_token` or
`webhook_secret` there is refused with 422.

- /api/admin/jira-secrets
- /api/admin/jira-secrets/{name}

### `/api/admin/voice-secrets` - voice-call secret management

Admin-only, write-only vault (writes need a super admin while super admin mode is on) for the three voice-call secrets: `gemini_api_key`
(Google Gemini Live), `twilio_account_sid` and `twilio_auth_token` (phone
calls and Phone Enrolment), stored as `system_secrets` rows `voice/<name>`.
`GET` returns `{"secrets": [{name, has_value}]}` (never a value); `PUT {name}`
with `{"value": "..."}` stores or rotates it and answers `{name, has_value}`
(400 `unknown_voice_secret`, 400 for an empty value, 409
`vault_key_not_configured` without `AGNES_VAULT_KEY`); `DELETE {name}` clears
it (204). Read on every call, so a write applies to the next call without a
restart. There is no environment-variable fallback. CLI:
`agnes admin voice-secret status|set|clear` (the value comes from a hidden
prompt or `--value-stdin`). Audit actions `voice.secret.set|clear|read`,
params always empty. Deliberately not MCP-exposed. Set-up of the rest
of the feature: `docs/CONFIGURATION.md` → *Voice calls to agents*.

- /api/admin/voice-secrets
- /api/admin/voice-secrets/{name}

### `/api/admin/push-secrets` - Apple push signing keys

Admin-only, write-only vault (writes need a super admin while super admin mode is on) for the APNs signing key (.p8, an EC P-256 PEM)
of each environment, stored as `system_secrets` rows
`push/apns/<environment>/signing_key`. `<environment>` is `sandbox`
(development builds) or `production` (App Store and TestFlight builds).
`GET` returns `{"secrets": [{environment, has_value}]}` (never a value); `PUT
{environment}` with `{"value": "<PEM>"}` stores or rotates it and answers
`{environment, has_value}` (400 `unknown_push_environment`, 400 for an empty
value, 400 `invalid_signing_key` when the value is not an EC P-256 private key,
409 `vault_key_not_configured` without `AGNES_VAULT_KEY`); `DELETE
{environment}` clears it (204). Read on every send, so a write applies to the
next alert without a restart. The team ID, topic and key IDs are settings in the
`push.apns` section of `/admin/server-config`. CLI: `agnes admin push-secret
status|set|clear` (the key comes from a hidden prompt or `--value-stdin`).
Audit actions `push.secret.set|clear|read`, params always empty. Deliberately
not MCP-exposed.

- /api/admin/push-secrets
- /api/admin/push-secrets/{environment}

### `/api/admin/sso` — External SSO login (runtime-configured OIDC: Entra ID, Okta, generic)

Singleton runtime config for the optional external-identity login (`sso`
provider slot), changeable only by a super admin while super admin mode is on
(`PUT /config`, `PUT`/`DELETE /client-secret`, `DELETE /config`, and deleting a
person's identity binding): the `preset` (`entra`, located by `tenant_id`; `okta` or
`generic`, located by `issuer`, an absolute https URL with no query or
fragment whose host resolves to a public address — 422 otherwise), client ID, a write-only Fernet-encrypted client
secret, the mandatory email-domain allowlist, the provider name (`display_name`,
shown as "Sign in with <name>") and enable flag,
plus the captured external-identity bindings. `GET /config` also returns
`idp_registration` — per preset, what the identity provider's admin must
register for this instance (redirect URI, app type, scopes, claims).
`POST /test-config` fetches the discovery document through the guarded HTTP
client and, for an issuer-located preset, refuses an issuer that resolves to
a private address, a document whose published `issuer` differs from the
configured one, and a document whose `authorization_endpoint`,
`token_endpoint` or `jwks_uri` is not `https://` on the issuer host. `PUT`/`DELETE` on the config and secret are guarded by the
last-login-door rule (422 `last_login_door` when the operation would leave
no usable sign-in method). Postgres app-state backend required (typed 501 on
DuckDB). With super admin mode on, `DELETE /api/admin/sso/identities/{user_id}` needs a super admin for every account. See `docs/auth-sso-entra.md` and `docs/auth-sso-okta.md`.

- /api/admin/sso/config
- /api/admin/sso/client-secret
- /api/admin/sso/test-config
- /api/admin/sso/identities
- /api/admin/sso/identities/{user_id}

### `/api/admin/group-sources/okta` — Okta group source (runtime-configured)

Reads each user's groups from the Okta API with a service app. Admin only (with super admin mode on, `PUT /config`, `POST /key` and `PUT /state` need a super admin, and so does deleting any account's binding); Postgres app-state only
(`501 requires_postgres_backend` otherwise). The signing key is generated server-side and never returned.

- /api/admin/group-sources/okta
- /api/admin/group-sources/okta/config
- /api/admin/group-sources/okta/key
- /api/admin/group-sources/okta/test
- /api/admin/group-sources/okta/state
- /api/admin/group-sources/okta/bindings
- /api/admin/group-sources/okta/bindings/{user_id}

### `/api/admin/group-sources/entra` — Microsoft Entra ID group source (runtime-configured)

Reads each user's transitive Entra group memberships from Microsoft Graph with an app registration
(client credentials), independently of how the user signs in, and writes the same `microsoft_sync`
rows and `entra:<object id>` groups the Microsoft sign-in sync writes, so a removal in Entra lands
within 15 minutes whichever door the person used. Admin only (with super admin mode on, `PUT /config`, `PUT`/`DELETE /client-secret` and `PUT /state` need a super admin, and so does deleting any account's binding); Postgres app-state only
(`501 requires_postgres_backend` otherwise). The client secret is a write-only vault row
(`PUT`/`DELETE /client-secret`) and is never returned. Reference: `docs/auth-group-sources.md`.

- /api/admin/group-sources/entra
- /api/admin/group-sources/entra/config
- /api/admin/group-sources/entra/client-secret
- /api/admin/group-sources/entra/test
- /api/admin/group-sources/entra/state
- /api/admin/group-sources/entra/bindings
- /api/admin/group-sources/entra/bindings/{user_id}

### `/api/admin/directory` — Directory import

An admin imports where people sit in the company: per person an email plus optional `unit`,
`unit_path` (the units from the top of the company down to the person's own, so `["Engineering",
"Platform", "Data Platform"]`, whose last entry must be the unit itself, else
`422 directory_rows_inconsistent`), `manager_email` and `title`. `PUT /sources/{source}` replaces every
row an earlier import from the same source stored. Every row is kept, keyed by the normalized email,
whether or not that person has an account yet; `unmatched_emails` lists the ones without an account
today so the admin can tell how much of the import is visible. A person appears once across all
sources: the latest import that names them wins. `GET /sources` lists the sources (generated and
imported times, and how many people each holds and how many of them have an account, counted at
read time). Both are audited (`directory.import`,
`directory.sources_read`), counts only. Admin only; Postgres app-state only
(`501 requires_postgres_backend` otherwise). Behind the rollout switch `directory`
(`features.directory`, off by default): while it is off every route here and under
`/api/directory` answers `409 directory_disabled`, the MCP tools `directory_person` and
`directory_unit` are hidden, and rows already imported stay stored. CLI: `agnes admin directory import <file.json|file.csv>
--source <name>` (CSV `unit_path` is `/`-separated) and `agnes admin directory sources`.

Which teams the Activity center leaderboard (switch `activity_leaderboard`) shows is the setting
`instance.activity_leaderboard_teams`: `groups` (the default) or `directory`, where each person's
label and the Teams panel come from their `unit` and people the directory does not know are
"Not in the directory". Either way the Teams panel pools every team under 5 accounts, those two
buckets included, into one `Other` team that leaves out anyone a listed team already counts, and
leaves `Other` out while it holds fewer than 5.
While the `directory` switch is off the leaderboard uses groups whatever
the setting says. The directory describes the organization and never grants access; the
mapping from a customer's own export to these fields is done before the import, outside Agnes.

- /api/admin/directory/sources
- /api/admin/directory/sources/{source}

### `/api/directory` — Where people sit

Any signed-in person, and through the MCP tools `directory_person` and `directory_unit` any agent
working for one, can read the imported directory. `GET /person?email=` answers one person's card:
unit, `unit_path`, manager (as a card), title, direct reports, and `in_directory: false` with empty
fields for an account the directory does not know; without `email` it is the caller's own card.
`GET /unit?name=` answers one unit: its path, the units directly below it, how many people sit in it
or below it, and the people whose own unit it is; `name` may be a path with ` / ` between levels (a
name that itself contains ` / ` is tried as a literal unit name first), and a bare name found in
several branches answers `409 directory_unit_ambiguous` with the paths. People imported with the
unit but no path are listed under the name's only branch; a path lookup lists only the people whose
path matches. 404 for an unknown email or unit name, `409 directory_disabled` while the
`directory` switch is off. Audited as
`directory.person_read` and `directory.unit_read`. CLI: `agnes directory person [email]` and
`agnes directory unit <name>`.

- /api/directory/person
- /api/directory/unit

### `/api/admin/db` — Database state and migration

With super admin mode on, `POST /api/admin/db/migrate` and `POST /api/admin/db/cancel/{job_id}` need a super admin (`403 super_admin_required`); `state` and `job/{job_id}` stay admin-only.

- /api/admin/db/cancel/{job_id}
- /api/admin/db/job/{job_id}
- /api/admin/db/migrate
- /api/admin/db/state

### `/api/admin/cache-warmup` — Cache warmup

- /api/admin/cache-warmup/run
- /api/admin/cache-warmup/status
- /api/admin/cache-warmup/stream

### `/api/admin/store` — Marketplace store submissions (admin)

`GET /api/admin/store/verification-requests` is the `/admin/store` moderation
hub's "Verification requests" queue: store entities with
`verification_state='requested'`, no visibility filter (a pending/hidden
entity still surfaces). Separate from `GET /api/store/entities`'s own
`verification` facet, which only distinguishes `verified`/`unverified` for
the public browse grid and cannot select `requested` alone.
`enabled=false` (`store.verification_enabled` off) returns an empty queue
rather than an error — see [feature-flags.md](feature-flags.md).

`GET /api/admin/store/submissions/{submission_id}/detail` is the
`/admin/store/submissions/{id}` detail page's read model: the submission
alongside its entity lifecycle, delete scope, sibling versions, override
attribution and activity timeline, in one typed call. For a row at
`status='pending_llm'` it carries `review_state`: `held` (no review was
scheduled; Retry review and Override apply) or `in_flight` (a review is
running); it is `null` for every other status.
`POST /api/admin/store/submissions/{submission_id}/retry` and `…/rescan`
refuse a submission whose review is in flight with `409`
`{"code": "review_in_flight"}`, and answer `503`
`{"code": "review_state_unavailable"}` when the coordination backend cannot
say.

The same list, retry and override routes back `agnes admin store submissions
list|retry|override`. Override takes a required `reason` of 4-2000 characters
and always force-publishes; there is no publish-or-not choice. The CLI
exposes no MCP counterpart on purpose: forcing past a guardrail verdict stays
a deliberate human action.

`GET /api/store/entities/{entity_id}/status` (owner or admin) returns, on
`submission`, the reviewer's `findings` (`severity`, `category`, `file`,
`message`, `fix_hint`) and `content_quality` (`verdict` plus `issues` with
`file`, `field`, `issue`, `hint`). A submission without recorded findings
returns `findings: []` and `content_quality: null`.

Creating an entity, or renaming one, onto a name its owner already uses
answers `409` with
`{"code": "conflict_owner_name", "entity_id", "name", "type", "status",
"message", "hint"}` naming the conflicting entity. It only ever names the
caller's own entity.

- /api/admin/store/lint-audit
- /api/admin/store/lint-dismiss
- /api/admin/store/lint-findings
- /api/admin/store/submissions
- /api/admin/store/submissions/{submission_id}
- /api/admin/store/submissions/{submission_id}/bundle.zip
- /api/admin/store/submissions/{submission_id}/detail
- /api/admin/store/submissions/{submission_id}/override
- /api/admin/store/submissions/{submission_id}/rescan
- /api/admin/store/submissions/{submission_id}/retry
- /api/admin/store/verification-requests

### `/api/admin/semantic-layer` — Keboola semantic-layer import status

- /api/admin/semantic-layer/coverage

`GET /api/admin/semantic-layer/coverage` (admin) reports, per Keboola
connection holding a master token, how much of that project's semantic layer
actually reaches `metric_definitions`: `metrics.upstream` vs
`metrics.importable`, the glossary count, metrics `blocked` by their own
definition (with the skip reason), and the datasets that have no registered
table. Computed live against the Metastore and `table_registry` — it reads no
stored sync counters, so it is accurate immediately after a restart.

`warnings[]` carries the two conditions worth acting on:
`token_project_mismatch` (the connection's storage and master tokens resolve to
different projects, so tables sync from one project while the semantic layer is
read from another — no metric can bind) and `no_metrics_bound` (the project
publishes metrics but none bind to a registered table). Datasets with no
registered table are reported as a plain count, never as pending work — a
semantic layer routinely describes more of a project than an instance registers.

CLI: `agnes admin semantic keboola-import [--json] [--limit N]` (renamed from
`agnes admin semantic-layer coverage`, which called itself coverage while
answering a third question — see the two neighbours below). MCP:
`admin_semantic_layer_coverage`.

### `/api/admin/semantic-coverage` — source-agnostic semantic-layer coverage

- /api/admin/semantic-coverage

`GET /api/admin/semantic-coverage` (admin) lists every registered table with
NO valid semantic model describing it at all — `{"tables": [...]}` of full
`table_registry` rows. Unlike `/api/admin/semantic-layer/coverage` above
(Keboola-only, predicted live against one connected project's Metastore),
this reads what is already stored in `semantic_models` regardless of source
(Keboola, git, manual, upload, connection): a table is covered the moment
ANY valid model's dataset resolves to it, whether that dataset is bound via
a Keboola tableId or a plain `dataset.source`/`.name` match against
`table_registry.id`/`.name`.

CLI: `agnes admin semantic coverage tables [--limit N] [--json]`. MCP:
`admin_semantic_coverage`.

### `/api/admin/semantic-auto-draft-sweep` — auto-draft uncovered tables

- /api/admin/semantic-auto-draft-sweep

`POST /api/admin/semantic-auto-draft-sweep` (admin; scheduler-driven every
55 minutes) drafts a semantic model for up to a handful of uncovered tables
(`tables_without_semantic_coverage`) per tick via a headless
`semantic-model-builder` chat session, authenticated as the non-admin
`semantic-drafter@system.local` system identity so every draft lands in the
`authoring_suggestions` moderation queue exactly like a human-submitted
proposal — never applied directly. Each selected table's
`semantic_draft_pending_at` is stamped before its session is invoked (not
after), so a table can never be double-picked by an overlapping tick; the
flag clears when an admin resolves the resulting suggestion, approve or
reject alike.

A table is a candidate again once its stamp is **older than 7 days**
(`_SWEEP_STAMP_RETRY_AFTER_S`), and never-stamped tables are drafted ahead
of stale-stamped ones. So a session that ran but filed nothing keeps its
stamp and retries about once a week instead of on the very next tick — a
handful of repeatedly-declined tables can no longer hold the whole batch
and starve everything behind them. A session whose wait hits the per-table
timeout also keeps its stamp (counted in `timed_out`, not `no_apply_call`):
the sandbox keeps working on that turn after the sweep stops waiting, so the
suggestion may still arrive, and un-stamping would re-draft the same table
on every following tick.

A session hitting the chat manager's concurrency cap is counted and
skipped, never a 500 — and its stamp *is* cleared again on the way out,
since the cap is enforced before the session starts, so that session
provably never ran and cannot file anything later. Any OTHER failure from a
table's session is handled the same way (counted in `errored`): the table is
un-stamped, logged, and the sweep continues to the next table rather than
letting one transient error 500 the whole tick and abandon the rest of the
batch.

Returns `{"triggered", "applied", "no_apply_call", "timed_out",
"skipped_cap", "errored", "remaining"}`. No CLI/MCP surface —
scheduler/admin maintenance trigger, same class as the `/api/admin/run-*`
jobs below.

Postgres app-state only (A3 PG-first ratchet — the dedup column is a
Postgres-only addition, no DuckDB migration step exists for it): on a
DuckDB-backend instance this returns `501` (`{"error":
"requires_postgres_backend"}`) before any work runs.

### `/api/admin/semantic-model/coverage` — Cross-domain completeness (admin)

- /api/admin/semantic-model/coverage
- /api/admin/semantic-model/coverage/tags
- /api/admin/semantic-model/coverage/tags/{tag_id}

`GET /api/admin/semantic-model/coverage` (admin) answers the wider question
the endpoint above cannot: for **every** connected data source, not just
Keboola, what is still missing across **six** domains — `semantic`, `metrics`,
`glossary`, `skill`, `agent`, `knowledge_base`. Each is
`{status, detail, action, raw}` with `status` one of `ok` / `partial` /
`missing` / `not_applicable`.

Note the path: `semantic-model` (singular), deliberately distinct from
`semantic-layer` above. The Keboola report is not superseded — it is one
provider inside this one, and rides along per-source as
`domains.semantic.raw`, which is why a Keboola row's detail is richer than a
Snowflake row's. That is a fact about what each connector computes, not a
per-vendor design.

`not_applicable` is not a gap: it means the domain cannot be filled for that
source type in this build (e.g. no semantic-layer adapter exists for it), so
it is never reported as work to do. `?source=<id>` narrows to one source;
`__local__` is the synthetic bucket for registered tables that belong to no
connection.

`POST /api/admin/semantic-model/coverage/tags`
(`{resource_type, resource_id, source_id}`) and
`DELETE …/coverage/tags/{tag_id}` maintain the one input the report cannot
derive: which skill (`marketplace_plugin`), agent (`agent`) or knowledge base
(`memory_domain`) is *about* a source. 409 when the triple is already tagged,
404 when the source or tag does not exist.

**Postgres-only.** All three routes read `resource_source_tags`, which exists
on Postgres only (see `docs/migrations.md` → "Adding a PG-only feature"); on
an instance still running the frozen DuckDB app-state backend they answer
`501` with `error: "requires_postgres_backend"`.

CLI: `agnes admin semantic coverage [--source <id>] [--json]`,
`… coverage tag <type> <resource-id> <source-id>`, `… coverage untag <tag-id>`.
MCP: `semantic_model_coverage`, `semantic_model_coverage_tag`,
`semantic_model_coverage_untag`.

### `/api/admin/semantic-layer/health` — is the layer trustworthy right now?

- /api/admin/semantic-layer/health

`GET /api/admin/semantic-layer/health` (admin) answers "is what exists broken,
stale, or internally inconsistent", as opposed to `…/coverage`'s "what
exists". One response carries: `sources` (every `semantic_sources` row's
`last_sync_status`/`last_sync_at`/`last_sync_error`, verbatim); `orphaned_models`
(non-`manual` models whose `source_ref` names no live source — the deletion
that fed them never cascades); `invalid_models` (`status='invalid'` documents,
with their `validation_errors`); three static, document-only quality checks —
`metrics_missing_description` (a measure with no business decision written
down), `duplicate_metric_names` (the same name with two different formulas —
"four sources of truth"), and `metrics_missing_relationships` (a metric whose
SQL table-qualifies columns from two datasets with no declared relationship
between them, read straight off the Ossie document — a substring heuristic,
advisory not authoritative); `coverage_summary` (`…/coverage`'s missing/partial
cell counts, rolled up); and `mutes` (every active silence from F4.3, so a
finding already signed for is never reported as news twice).

**Postgres-only.** The mute overlay reads `semantic_health_mutes`; resolved
FIRST, before any other check runs, so a DuckDB-backed instance answers a
clean `501 requires_postgres_backend` for the whole report rather than one
silently missing the one field F4.3 exists to keep visible.

CLI: `agnes admin semantic health [--json]`. MCP: `semantic_layer_health`.

### `/api/admin/semantic-layer/page-context` — what the admin page offers

- /api/admin/semantic-layer/page-context

`GET /api/admin/semantic-layer/page-context` (admin) returns the vocabulary the
`/admin/semantic-layer` page builds its pickers from: the coverage `domains`
with their labels, the `feedback_statuses`, the `tag_types` a resource can be
tagged as, the connected `sources` and the `mute_sources` a mute can name, and
a `sync` summary of the last semantic-source refresh. It works on either
app-state backend.

### `/api/admin/semantic-layer/mutes` — silencing a check, on the record

- /api/admin/semantic-layer/mutes
- /api/admin/semantic-layer/mutes/{mute_id}

Turning a check off is legitimate — an admin who has read a finding, judged it
expected and scheduled the work should not be shouted at on every page load.
Turning it off **anonymously** is not: a check that simply stops appearing
leaves the next reader unable to tell "fixed" from "hidden". So a mute is a
signature. `muted_by` is taken from the authenticated caller (never from the
body), `muted_at` is stamped by the database, and both come back out of every
read alongside the optional `reason`.

`POST /api/admin/semantic-layer/mutes` (admin) takes `{scope, reason?,
expires_at?}`. `scope` is one of three forms — `domain:<domain>` (one domain
across every source), `source:<source_id>` (one source entirely), or
`source:<source_id>:domain:<domain>` (a single cell of the coverage grid).
`__local__` is a valid source id: it is the report's synthetic bucket for
registered tables with no connection. A scope that parses to neither is a `400
invalid_scope` rather than a stored row that would sit in the list looking like
a silenced check while the check carries on firing; a scope naming a source
that does not exist is a `404 unknown_source`; a scope that already has an
**active** mute is a `409 already_muted` carrying the existing `mute_id`.
`expires_at` (ISO-8601, must be in the future — `400 expires_in_past`
otherwise) makes the check come back on its own; omit it for "until somebody
unmutes it".

`GET /api/admin/semantic-layer/mutes[?include_expired=true]` (admin) lists what
is currently silenced and by whom. Its own route rather than a corner of the
health report: "what are we not being told about" is a question worth asking on
its own, and F4.2's health response carries the same rows. Expired mutes are
hidden by default and returned with `include_expired` — the silence ends at the
expiry, the record of who chose it does not. `DELETE
/api/admin/semantic-layer/mutes/{mute_id}` (admin) unmutes; `404 unknown_mute`
when there was nothing to unmute.

**Postgres-only.** All three routes read `semantic_health_mutes`, which exists
on Postgres only (see `docs/migrations.md` → "Adding a PG-only feature"); on an
instance still running the frozen DuckDB app-state backend they answer `501`
with `error: "requires_postgres_backend"`.

CLI: `agnes admin semantic mute <scope> [--reason …] [--expires <ISO8601>]`,
`agnes admin semantic unmute <mute-id>`, `agnes admin semantic mutes
[--include-expired] [--json]`. MCP: `mute_semantic_check`,
`unmute_semantic_check`, `semantic_mutes_list`. UI:
`/admin/semantic-layer?tab=mute`.

### `/api/semantic-feedback` — "that answer looked wrong"

- /api/semantic-feedback
- /api/admin/semantic-feedback
- /api/admin/semantic-feedback/{feedback_id}/resolve
- /api/semantic-feedback/{feedback_id}/resolution
- /api/metric-catalog/{metric_id}/waiting

The one report channel coverage and health structurally cannot cover: they say
what is undocumented and what is broken, not the case where the layer looked
complete and the **answer** was still wrong — an unsupported number, a metric
that means something other than its name, a concept nobody defined.

`POST /api/semantic-feedback` (**any signed-in caller**, deliberately not
admin) files one: `{question, sql?, metric_id?, model_content_hash?,
comment?}`. Only `question` is required — a concept nobody defined has no SQL
and no metric to name, and that is the case most worth reporting. Restricting
this to admins would mean the only people who can flag a wrong number are the
ones who never see it inside an analysis. `model_content_hash` pins which
version of the semantic model produced the answer, so a report filed against a
since-rewritten document is not confused with one filed against the current
text.

`GET /api/admin/semantic-feedback[?status=open]` (admin) is the queue, newest
first; an unrecognized `status` is a `400 unknown_status` rather than an empty
list, because "nothing to do" is the opposite of the truth when the filter was
a typo. `POST /api/admin/semantic-feedback/{id}/resolve` (admin,
`{resolution_note?}`) closes one: `404` when it does not exist, `409` when
somebody already resolved it — the transition is guarded, so a second admin
never overwrites who actually fixed it.

With metric governance on, a report about a metric that has an owner goes to
that owner, not the admin queue. `POST /api/semantic-feedback/{id}/resolution`
(`{resolution_note?}`) is the same close for the metric's owner or an admin:
`404` for anyone else, so a report's existence never leaks, and `409` when it
was already resolved. `GET /api/metric-catalog/{metric_id}/waiting` lists what
waits on the owner: open organisation-wide semantic-layer findings about the
metric (`findings`: id, title, address, created) and open reports
(`reports`: id, question, comment, created). It answers the owner or an admin,
and `404` for anyone else and while metric governance is off. The owner decides
a finding through `PATCH /api/memory/proposals/{id}` and sees an evidence
summary in place of the evidence (`evidence_withheld`, `evidence_summary`).

**Postgres-only.** All these routes read `semantic_feedback`, which exists on
Postgres only (see `docs/migrations.md` → "Adding a PG-only feature"); on an
instance still running the frozen DuckDB app-state backend they answer `501`
with `error: "requires_postgres_backend"`.

CLI: `agnes semantic-model feedback submit "<question>" [--sql …] [--metric …]
[--comment …]` (any signed-in caller), `agnes admin semantic feedback list
[--status open] [--json]` and `agnes admin semantic feedback resolve <id>
[--note …]` (admin — the queue follows the endpoint's authority), `agnes metrics waiting
<metric_id>` and `agnes metrics reports resolve <id> [--note …]` (metric owner or admin; no
MCP tool, deciding is a person's). MCP: `flag_semantic_issue` (the tool a
chat agent offers to call when it cannot support its own answer),
`semantic_feedback_list`, `semantic_feedback_resolve`. UI:
`/admin/semantic-layer?tab=feedback`.

### `/api/issues` — "Report a problem" (issue reporting, step 1)

- /api/issues
- /api/issues/{issue_id}
- /api/issues/{issue_id}/screenshot
- /api/issues/{issue_id}/attachments/{attachment_id}
- /api/issues/{issue_id}/uploads/{upload_id}
- /api/issues/{issue_id}/comments
- /api/issues/{issue_id}/comments/{comment_id}/uploads
- /api/issues/mine
- /api/admin/issues
- /api/admin/issues/{issue_id}/resolve
- /api/admin/issues/{issue_id}/unlink-external

A single gesture on every surface (web rail, `agnes issue …`, MCP) that files
a report with page/session/version context attached automatically, keeps the
record in the instance, and mirrors a text summary to the operator's chat
webhook.

`POST /api/issues` (**any signed-in caller**, deliberately not admin) files
one: `{title, body?, kind?, page_url?, context?}`. Only `title` is required.
`kind` is one of `bug | wrong_answer | request | question | other`, default
`bug` — **nothing sends it**: the web dialog, `agnes issue report` and the
`report_issue` MCP tool have no picker, and the outbound support-tracker
payload no longer carries it either, because reporters chose it unreliably
and the classification that matters is the one triage applies in the tracker
(`external_category`). It stays on the model, and the column stays
`NOT NULL`, for programmatic callers that set it deliberately.
`page_url` is validated on the way in: http, https, mailto, or a path
relative to this instance, with anything else (a script scheme, a
protocol-relative `//host` and its backslash spellings) refused as
`400 invalid_page_url`. It is rendered as a link in the issue drawer — the
admin queue and the reporter's own `/me/issues` alike — and the field is
client-supplied on every write path, so a destination that cannot be a link
is not stored.
`context` is free-form JSON the client captured (browser, chat
session id, recent client-side errors) — every string leaf is capped at 300
chars and the whole payload at 32 KB server-side; the server merges in its
own `app_version` / `app_commit` / `request_id`. `source_surface` (`web` /
`cli` / `mcp`) is derived server-side from the `X-Agnes-Client` header, never
client-supplied. A 201 triggers a `BackgroundTasks` post of a `{"text": …}`
summary to `issues.webhook_url` (env `AGNES_ISSUES_WEBHOOK_URL`) when one is
configured; `webhook_delivered_at` on the row records whether it landed.

`screenshot_file` attaches a file from a chat conversation's workspace as the
report's screenshot, named as the conversation sees it (`uploads/<name>` for
a file the user added, `outputs/<name>` for one the agent wrote). It is how
the chat agent files a pasted screenshot without the image passing through
the model. The conversation is the one the caller's token belongs to, and it
must be the reporter's own: a call from outside a chat answers
`400 not_in_a_chat`, a file the conversation does not hold (or a conversation
that is not the reporter's) `404 chat_file_not_found`, and a malformed path
`400 invalid_chat_file`. PNG, JPEG, WebP and GIF are accepted and stored as a
PNG of at most 3 MiB (`413 screenshot_too_large`, `400 screenshot_not_image`).
The file is read before the report is created, so a refused file files
nothing, and the screenshot is on the row before the operator and support
mirrors run.

`GET /api/issues/mine[?status=active|open|awaiting_customer|resolved|all&limit=]`
lists the caller's own reports, newest activity first. `status` filters on
exact equality except for the two tokens that are not stored values: `all` is
no filter, and `active` is everything not `resolved`, which is what the web
page's Open tab and the CLI default send so a report the support tracker moved
to `awaiting_customer` cannot drop out of the view its reporter reads. Anything
else answers `400 invalid_status`. Response: `{"data": [...], "count": n, "truncated":
{"limit", "total"} | null}`. `GET /api/issues/{issue_id}` returns one report
plus its comment thread (`{...row, "comments": [...]}`); `issue_id` accepts
the `iss_…` id or the bare/`#`-prefixed number. Someone else's report answers
`404 issue_not_found`, never `403` — ids must not be probeable.
`POST /api/issues/{issue_id}/comments` (`{body}`) adds a follow-up; the
reporter's own comment is stamped `author_kind: "reporter"`, an admin's
`"admin"`. A third value, `"support"`, is written only by the inbound tracker
push and means the comment was written on the support tracker rather than on
this instance: `admin` is an administrator HERE, who on a customer-run
instance is the customer's own staff, and one word for both named the wrong
organisation. Both of the first two reach the tracker; `support` never goes
back to it.

`PUT /api/issues/{issue_id}/screenshot` (raw `image/png` body, owner only)
attaches one PNG (magic-byte checked, 3 MiB cap) under
`{DATA_DIR}/issues/{id}/screenshot.png`; `GET .../screenshot` streams it back
(reporter or admin) with a `frame-ancestors 'self'` CSP header.

`GET /api/issues/{issue_id}/attachments/{attachment_id}` (reporter or admin)
streams a file that came with a comment synced from the external support
tracker. The push names each file as a ref and this instance fetches the
bytes once, in pieces, for a file of up to 50,000,000 bytes, storing them under
`{DATA_DIR}/issues/{id}/attachments/{attachment_id}`; the route answers `404`
for a file that does not exist, one whose bytes have not been fetched yet and
one that could not be fetched at all, because they are one answer to a reader
and the thread says which by naming the file in the picture's place. Only
allowlisted image types are served with their own media type and shown
inline — everything else, `image/svg+xml` included, is handed back as
`application/octet-stream` with a download disposition.

`POST /api/issues/{issue_id}/comments/{comment_id}/uploads?filename=&media_type=`
(reporter or admin, on a comment they wrote themselves) attaches one file to
a comment that already exists. The body is the raw file and the
`Content-Type` must be `application/octet-stream` — not
`multipart/form-data`, and that is what stands in for a CSRF token: a
cross-origin HTML form cannot set that type or send a raw binary body, so the
request is preflighted rather than simple. The file's own type travels as the
`media_type` query parameter, where it is data rather than a transport
instruction. Caps: 50,000,000 bytes per file when the instance has an
`https` public URL to build download links from, 3,500,000 bytes otherwise
(`GET /api/issues/{issue_id}` reports the current one as `max_upload_bytes`),
and 5 files per comment; no type allowlist on the way in (a log or a zip is
the commonest attachment after a screenshot). `413 upload_too_large` for
anything over, naming the limit (`that file is over 50 MB, too large to
attach here`) with no hint. A file up to 3,500,000 bytes crosses to the
support tracker as an attachment; a larger one is linked from the outbound
copy of its comment instead (see the next route and
[`issue-reporting.md`](issue-reporting.md)).
`GET /api/issue-file-links/{issue_id}/{upload_id}/{expires}/{signature}`
(**no authentication**) downloads such a file through the link the comment
carried. `expires` is a Unix time 30 days after the send and `signature` an
HMAC-SHA256 over the report, the upload and the expiry; a bad signature, an
expired link, a deleted upload and missing bytes all answer the same `404`.
Always `application/octet-stream` with `Content-Disposition: attachment`,
`nosniff`, a sandboxing CSP and `Cache-Control: private, no-store`; every
download writes an `issue.file_link_download` audit row.
`GET /api/issue-screenshot-links/{issue_id}/{expires}/{signature}`
(**no authentication**) shows a report's screenshot through the link the
Google Chat operator mirror put on the card's **Screenshot** button (see
[`issue-reporting.md`](issue-reporting.md)). `expires` is a Unix time 30 days
after the report was mirrored and `signature` an HMAC-SHA256 over the report
and the expiry, under a key separate from the file links above; a bad
signature, an expired link, a deleted report and a report with no screenshot
all answer the same `404`. Always the stored PNG as `image/png`, inline, with
`nosniff`, a sandboxing CSP and `Cache-Control: private, no-store`; every view
writes an `issue.screenshot_link_view` audit row.
`GET /api/issues/{issue_id}/uploads/{upload_id}` (reporter or admin) streams
one back with the same allowlist, headers and 404 posture as the inbound
attachment route above. **A separate route segment from `/attachments/` on
purpose**: the two read different tables, and an id minted here may equal a
tracker's, so one route trying both would authorize a file with the other
direction's rules.

`DELETE /api/issues/{issue_id}/uploads/{upload_id}` (the comment's author
only; an admin reading the thread may not) deletes a file that has not left
this instance: the bytes are unlinked, the row is kept and the thread stops
listing it. `204` on success; `409 already_sent` once the file may have
reached the support tracker (it holds an id, a send was attempted and its
answer lost, or its comment went with a download link to it), with a hint to
ask support to remove it there (which reaches
this instance as a tombstone, below); `409 upload_in_flight` while the file
is being sent; `503 delete_failed` when the bytes could not be removed (nothing changed; retry); `404` for anything that is not the caller's own live upload.
`DELETE` is outside what a cross-origin form can send, which is the same
CSRF reasoning as the upload's fixed content type.

**Files support removed.** A push may name tracker attachment ids in
`removed_attachments` (see `/api/support/changes`). For each one, on that
report only and in both directions, the bytes are unlinked and the row is
stamped `removed_at` and kept: both serve routes answer 404, an inbound file
not fetched yet leaves the fetch queue, and `GET /api/issues/{issue_id}`
carries the gap for the thread to draw "Removed by support" with the
filename. Each comment carries the thread's `removed_attachments: [{id, filename}]`
(inbound files support removed, which a body may still link to, from any
comment), and each upload `sent` (it may have reached the tracker),
`removed` and `deletable` (whether the caller may delete it now).

**Files support attached that are not here.** Each comment also carries the
thread's `unavailable_attachments` and `pending_attachments`, both
`[{id, filename}]`, for the inbound files a body may link that the attachment
route cannot serve. `unavailable_attachments` holds a file the instance
stopped fetching (every copy of it is stamped `fetch_error`);
`pending_attachments` holds one not fetched yet. A file is in at most one of
the three lists, and a removed one is only in `removed_attachments`. The
`fetch_error` text itself is never returned. The thread draws "Not available"
and "On its way" with the filename, and an open report refreshes every 10
seconds, so a pending file shows once it lands.

`POST /api/issues/{issue_id}/comments` takes an optional `attachment_count`
(default `0`) saying how many uploads are coming on follow-up requests. It is
what stops the outbound mirror sending the comment before its files exist —
the same deferral, and the same deadline, as `expect_screenshot` on the
report. With `attachment_count` of at least `1` the `body` may be empty: a
comment can be only files. It is stored as `""`, and if none of its files
reaches the tracker it is not sent at all. Blank text with no files announced
is `400 missing_body`. `attachment_file` attaches one file from the caller's
chat conversation to the comment in the same request, with the same rules and
refusals as `screenshot_file` on the report and the comment upload's size cap
(`413 upload_too_large`); it counts toward the five files a comment may carry.

Once the support tracker has closed a report's ticket
(`external_replies_closed`, set only by `/api/support/changes` below), both
`POST /api/issues/{issue_id}/comments` and the comment upload route answer
`409 replies_closed` with the message "This report is closed. If you still
need help, report a new problem.", for the reporter and an admin alike, unless
the rollout switch `issue_reply_follow_up` is on and the report has a ticket.
Then the reply is accepted and, before it is delivered, the outbound sender
moves the report to a follow-up ticket (`op: "rebind"`, see
[`issue-reporting.md`](issue-reporting.md)); the earlier keys are kept in
`external_key_history`. The refusal is decided under the report's row lock in
the same transaction as the insert. Every issue row carries
`external_replies_closed` (`false` unless a push set it) and
`external_key_history` (oldest first, empty unless the report moved), and
`GET /api/issues/{issue_id}` carries `replies_open`, whether a reply is
accepted now.

`GET /api/admin/issues[?status=&limit=]` (admin) is the full queue across
every reporter, same envelope as `/mine`. `POST
/api/admin/issues/{issue_id}/resolve` (admin, `{resolution_note?}`) closes
one: `404` when it does not exist, `409 already_resolved` when somebody
already closed it — the transition is guarded, so a second admin never
overwrites who actually fixed it.

`POST /api/admin/issues/{issue_id}/unlink-external` (admin, `{reason}`)
releases a report from the external support tracker that owns its status —
the recovery for `409 externally_managed` (see the section below). Setting
`external_key` hands a report's status to the tracker; without this route a
key set wrongly — a sender pushing the wrong `issue_id`, or a tracker that
was decommissioned — left the report unresolvable on every surface, with SQL
against the database as the only way out. It clears the whole external
linkage on the report (`external_key`, `external_filed_at`,
`external_updated_at`, `external_error`, `external_category`, and
`external_replies_closed` back to `false`, `external_key_history`) and answers the
refreshed row plus `cleared_external_key`; `issue_comments.external_comment_id`
is deliberately untouched, and `external_key_history` is cleared with the rest. `reason` is required and recorded on the audit
trail (`issue.external_unlinked`) — clearing the key is a deliberate act, not
a convenience.

`/admin/issues` offers it, in the detail drawer's **External tracker** panel,
and the required reason is what keeps it deliberate: the Clear button ships
disabled, nothing prefills or defaults the reason, and it arms only from what
an admin has typed. The page named the CLI command in its banner instead
until then. A report parked by `external_error` usually still resolves
locally, because `resolve()` guards on `external_key` and `mark_external_error`
refuses to stamp a row that has one — but nothing else shows a web-only admin
that it never reached support, or returns it to the send queue once the cause
is fixed. "Usually" is exact: `apply_external_change` COALESCEs an inbound
`issue_key` onto whatever row it names and never touches `external_error`, so
a parked report can end up holding both, and there Resolve is refused as well.
The clear is the one route out of either state.

It **releases rather than severs**: a tracker that still holds the item
re-asserts ownership on its next push (`apply_external_change` restores the
key), so an unnecessary unlink undoes itself and nothing tombstones the
report against a re-link. The exception is a report an admin resolves here
while it is unlinked: the tracker's pushes for it are then ignored (see
`POST /api/support/changes`).

**Since the outbound sender exists, that re-link also happens from this side**,
and usually within one retry interval: clearing the key returns an open
post-cutover report to the send queue, and the next tick files it. That is the
same "undoes itself", arriving by the other direction — the tracker keys
idempotency on the Agnes issue id, which the unlink does not change, so the
send is answered as a REPLAY carrying the original key rather than raising a
second ticket. The report ends up linked to the ticket it was unlinked from.

The exception is a tracker that no longer holds that idempotency record — a
decommissioned instance, or a ticket deleted along with it. There the refile
is a genuine new ticket. If that is the situation, turn the mirror off for the
instance (unset `AGNES_SUPPORT_INTAKE_URL`) before unlinking; the unlink alone
is a release, deliberately, and is not a way to keep a report away from a
tracker that is still configured. `409 not_externally_managed` when there was no link
(no key, no send failure and replies not closed)
— never a silent `200`, which would put an audit row on the record for an
unlink that released nothing.

It also releases a report the OUTBOUND sender stamped with a permanent
failure (`external_error` set, no `external_key`). `/admin/issues` marks such
a report **Parked** in its Status column (the stamp's own text on the chip's
tooltip) and shows the tracker's refusal verbatim in the drawer, since a
paraphrase of a refusal is how an operator ends up fixing the wrong thing.
That stamp takes a report
out of the send queue until a human clears it, and a report the SENDER
stamped never got a key (`mark_external_error` refuses a row that has one)
— so keying the release on `external_key` alone would refuse exactly the
rows that most need it, which is this feature's own trap one column over. The
ordinary case is a mistyped intake URL stamping a backlog: the operator fixes
the URL, and this is the route back into the queue that is not raw SQL. A
report holding neither a key nor an error is still `409` —
"nothing is holding this report" is unchanged.

It releases the report's **comments** from their own send failures at the same
time, and answers how many in `released_comments`. The operator is here
because the link was wrong, and the failures recorded against that thread were
recorded through the same wrong link — a tracker answering 404 for the report
answered 404 for every reply on it. `issue_comments.external_comment_id` is
still untouched: that is the echo guard, and clearing it would re-send
comments the tracker already holds. The fence (`external_updated_at`) is cleared
with the rest for a reason of its own: left behind it would refuse every
later snapshot that is not newer than it, which is the same "stuck for ever"
failure one layer down.

Error bodies follow the standard `{"detail": {"error": "<code>", "message":
"...", "hint"?: "..."}}` shape, with codes `missing_title`,
`context_too_large`, `screenshot_too_large`, `screenshot_not_png`,
`already_resolved`, `missing_reason`, `not_externally_managed`,
`issue_not_found`.

**Postgres-only.** All eight routes read `issue_reports` / `issue_comments`,
which exist on Postgres only (see `docs/migrations.md` → "Adding a PG-only
feature"); on an instance still running the frozen DuckDB app-state backend
they answer `501` with `error: "requires_postgres_backend"`.

CLI: `agnes issue report "<title>" [-m …] [--url …]
[--screenshot <path>]`, `agnes issue list [--status open] [--json]`, `agnes
issue show <id>`, `agnes issue comment <id> "<text>"` (any signed-in caller
— placement follows authority, same split as `semantic-model feedback
submit` vs `admin semantic feedback`); `agnes admin issue list|show|reply
<id> "<text>"|resolve <id> [--note …]|unlink <id> --reason "<why>"`
(admin). MCP: `report_issue`, `list_my_issues`, `get_issue`, `issue_comment`
(any signed-in caller, also registered on the sandboxed stdio server),
`issue_queue_list`, `issue_reply`, `issue_resolve`, `issue_unlink_external`
(admin, HTTP transport only). UI: rail-foot button + user-menu item, every
page.

### `/api/ui-previews` — opt-in UI previews (visits and thumbs feedback)

- /api/ui-previews/{key}
- /api/ui-previews/{key}/feedback
- /api/ui-previews/{key}/visit
- /api/admin/ui-previews/{key}/feedback

Postgres-only (typed `501 requires_postgres_backend` on DuckDB), person-only
(`403 person_required` for an agent or co-session credential), gated by the
switch its key names in `app/api/ui_previews.py` `PREVIEW_SWITCHES`
(`404 preview_disabled`; an unknown key is `404 unknown_preview` and wins). No
preview is registered at the moment, so every key answers `404 unknown_preview`.

`GET /api/ui-previews/{key}` is read-only and returns
`{key, enabled, my_feedback}`. `POST /api/ui-previews/{key}/visit` records the
caller's visit (one more `visit_days` only when the UTC date changed) and
returns the same shape. `PUT /api/ui-previews/{key}/feedback`
`{vote: -1|1, comment?: ≤ 2000 chars}` stores the caller's single vote for the
key (a second PUT replaces it). `GET /api/admin/ui-previews/{key}/feedback?limit=`
(admin) returns `{visitors, returning, up, down, comments[]}`. CLI:
`agnes admin ui-preview feedback <key> [--json]`.

### `/api/support/changes` — external support-tracker receiver

- /api/support/changes

Inbound half of the optional support mirror: an instance mirrors its issue
reports to a configured external tracker, and that tracker pushes status,
category and public-comment changes back here. Vendor-neutral by
requirement — Agnes talks to a configured endpoint and knows nothing about
what is behind it.

`POST /api/support/changes` takes `{"contract_version": 1, "changes": [...]}`,
each change carrying `issue_id`, `issue_key`, `status`, `category`,
`updated_at` and the **full** public comment thread. It answers `200` only
once every change it applies is durable, and (with per-change results, below)
names every change it did not apply: a non-2xx costs the sender nothing
because its sweep re-pushes, while a premature `200` would lose the change
in silence.

`status` is one of `open`, `awaiting_customer` or `resolved`, and
`awaiting_customer` means the tracker has put the ball back in the reporter's
court. **The whole batch is validated before the first write**, so a sender
that pushes a status this version does not know refuses every change in the
payload, comments included, rather than degrading the one ticket. A sender
adding a status value therefore ships after the Agnes version that accepts it,
never before. A sender that asks for per-change results (below) gets that
ticket reported instead, and the rest of the batch applied.

**Authenticated by `AGNES_SUPPORT_PUSH_SECRET` alone — never a session or
PAT.** The caller is a machine, so there is no user identity to require; the
bearer token is compared in constant time on the request headers, before the
body is read and before any repository is resolved. The secret must be at
least 32 characters, and a shorter one is treated as unset. Same webhook
carve-out class as `/api/webhooks/sharepoint/{connection_id}` and
`/webhooks/jira`, which is why there is no CLI or MCP analogue: what it
writes is already readable through `agnes issue show` and the issue MCP
tools.

Three behaviours a caller depends on. A change whose `updated_at` is not
**strictly** newer than the one already applied is ignored whole, so two
snapshots racing on one ticket cannot walk `status` backwards. Comments
deduplicate on the tracker's own comment id, so a re-pushed thread inserts
nothing and a comment Agnes itself sent is never re-imported. `author_kind`
comes from the sender and an unrecognised value is refused rather than
defaulted. The sender's `"admin"` is stored as `"support"`, the vocabulary this
side keeps, because its `admin` is a tracker-side agent while ours is an
administrator of this instance. `"support"` is accepted as itself too: no
sender says it today, and accepting it is what lets the translation be
retired rather than making one wire word mean opposite parties by direction.

A change may carry `replies_closed`, a JSON boolean: `true` when the ticket
is closed in the tracker and takes no more replies. It is applied with
`status` inside the same ordering fence, so a stale change sets or clears
nothing, and a later change with `false` (or without the key, which an older
sender omits) clears it. `status` is not derived from it: the sender pairs
`true` with `resolved`, and this receiver stores both as sent. Any value
that is not a boolean, `null` included, refuses the batch with `400
invalid_payload` (or, with per-change results, that change). While it is
set, replies to the report are refused (see `/api/issues` above). An instance older than this field ignores
it, so the sender should only rely on it once the instance has it: a closed
ticket does not change again, so nothing re-sends it.

A change may carry `removed_attachments`: tracker attachment ids support
removed from that ticket (1 to 128 ASCII digits each, strings, at most 500).
Absent or empty means none; an id this instance does not hold is a no-op,
never a refusal, because the sender repeats a ticket's whole removal history
on every push. A malformed id refuses the batch (or that change) like any
other bad field. Removals apply even when the change itself is out of date
(but not to a change ignored for its key or its resolution, below): a tracker
never gives a deleted id back, so there is no ordering to protect. What a removal does to
the thread is described under `/api/issues` above.

A comment `body` may hold up to 65,536 characters, and a longer one refuses
the batch with `400 invalid_payload` (or, with per-change results, that
change). That is deliberately wider than the
8,000 a person can type into the reply box here: a support agent's reply in
the tracker can run longer, and since the sender re-sends the whole thread
on every push, one refused comment would block its ticket, and every ticket
batched with it, for good. The cap only bounds a misconfigured sender; the
5 MiB request cap is the real ceiling. A sender holds its bodies to the same
number, and cuts on a character boundary: a body holding half of a split
character is refused the same way.

Responses: `200` with `{ok, applied, stale, unknown, conflicts,
comments_added, attachments_added, attachments_removed}`; `401 unauthorized`; `400 invalid_payload` /
`unsupported_version`; `409 apply_conflict` when this instance recorded a
pushed comment's id on a comment it sent, between the push's deduplication
read and its insert (retryable: re-push); `413` past 5 MiB; and `503
not_configured` when no push secret is set, which is also what an instance
with the feature switched off always answers.

**Per-change results (opt-in).** By default one change that fails
validation refuses the whole batch with `400 invalid_payload`, so one bad
ticket blocks every ticket batched with it until it is fixed at the source.
A sender that sets `"per_change_results": true` in the envelope instead gets
every valid change applied exactly as above, and every invalid one skipped
and listed:

```json
{
  "ok": false,
  "applied": 2, "stale": 0, "unknown": 0, "conflicts": 0,
  "comments_added": 1, "attachments_added": 0, "attachments_removed": 0,
  "rejected": 1,
  "ignored_changes": [],
  "rejected_changes": [
    {
      "index": 1,
      "issue_id": "6f1c0f0e-0000-4000-8000-000000000000",
      "issue_key": "EXT-9",
      "error": "comment_body_too_long",
      "message": "comment body must be at most 65536 characters"
    }
  ]
}
```

- `index` is the change's position in `changes` and is always present.
  `issue_id` and `issue_key` echo what the sender sent, or `null` when the
  value is missing, not a string, or longer than 128 characters. `message`
  never quotes the payload.
- Validation stops at a change's first problem, and a bad comment rejects its
  whole change: nothing of that ticket is written, so the sender keeps it
  retryable and the next push sends it whole again.
- `error` is one of `comment_body_too_long`, `id_too_long` (an issue,
  comment or attachment id, or the issue key, over 128 characters),
  `name_too_long` (category, author display name, attachment filename or
  media type), `too_many_attachments` (over 25 on one comment),
  `too_many_removed_attachments` (over 500), `invalid_status`,
  `invalid_timestamp` (unparseable, or without a UTC offset),
  `invalid_author_kind`, or `invalid_value` (anything else: a wrong type, a
  missing required field, a malformed or duplicated attachment, text that is
  not valid UTF-8 or carries a NUL character). A sender should treat an unknown code like
  `invalid_value`.
- `ok` is `false` whenever `rejected_changes` is not empty. The status is
  `200` even when every change was rejected: the request itself was
  understood and nothing that could be applied was left unapplied, so a
  sender reads one shape for every per-change outcome and keeps non-2xx for
  "retry the whole batch".
- Everything that refuses the request today still refuses it whole, with the
  flag or without: bad JSON, a wrong or missing `contract_version`,
  `changes` not a list, `per_change_results` not a JSON boolean (`400
  invalid_payload`), auth (`401`/`503`) and size (`413`). `409
  apply_conflict` is unchanged and carries `rejected`,
  `rejected_changes` and `ignored_changes` too.
- The same answer carries `ignored_changes`: every valid change that applied
  nothing because the report would not take it (below). Each entry has
  `index`, the change's `issue_id`, its `issue_key` as received, trimmed
  (`null` when the change had none), `reason` and `linked_key`. `reason` is
  `other_ticket` (the report is linked to the key in `linked_key`) or
  `resolved_unlinked` (the report was resolved here while it had no key;
  `linked_key` is `null`). Such a change is also counted in `stale` and
  leaves `ok` alone. Re-sending it changes nothing while the report stays as
  it is, so a sender should surface it to a person rather than retry, and
  treat an unknown `reason` the same way. For `other_ticket`, an unlink lets
  the next filing or push link the report again; a `resolved_unlinked` report
  has no way back. An instance older than this list does not send it.
- Deploy order does not matter. An instance older than the flag ignores an
  envelope key it does not know and answers `400` for the whole batch as
  before, which the sender already treats as "nothing landed". A sender that
  does not set the flag never sees a `200` for a change that was not
  applied.

A report the tracker owns (`external_key` set) can no longer be resolved
locally: `POST /api/admin/issues/{id}/resolve`, `agnes admin issue resolve`
and the `issue_resolve` MCP tool answer `409 externally_managed`, because a
local resolution is reverted by the tracker's next snapshot. Reports with no
`external_key` resolve exactly as before.

The first key a report is linked to stays its key. A change whose `issue_key`
differs from the report's `external_key` applies nothing, removals included,
and is counted `stale`, so a second ticket raised for the same report (a
duplicate filing) cannot take it over while replies keep going to the first.
Each such change is logged with the issue id and both keys, and, with
per-change results, listed in `ignored_changes` as `other_ticket`. A change without
`issue_key`, or for a report with no key, behaves as before, and an unlink
clears the key so that the next filing or push links the report again. The
same applies when the tracker changes a ticket's key (a project key rename,
or a ticket moved to another project): its pushes are ignored until the
report is unlinked, and the next push then links the new key.

A change for a report resolved here while it had no `external_key` applies
nothing, removals included, and is counted `stale`: the report is not linked,
reopened or stripped of its note, and the ticket's later replies do not
reach it. The usual case is an admin resolving a report while it was being
filed, but a lost filing answer or a resolve after an unlink ends the same
way. Each such change is logged with the issue id, and, with per-change
results, listed in `ignored_changes` as `resolved_unlinked`. A report with no key that
is still open is linked by the change as before.

The way back is `POST /api/admin/issues/{id}/unlink-external` (`agnes admin
issue unlink <id> --reason "<why>"`, MCP `issue_unlink_external`), documented
with the issue routes above. It exists because this endpoint can set
`external_key` on a report that has none (an inbound `issue_key` is enough),
so a sender pushing the wrong `issue_id`, or a tracker that is decommissioned,
would otherwise leave a report unresolvable for ever.

**Postgres-only**, like the issue routes above: `501
requires_postgres_backend` on a DuckDB-backed instance, though only once a
caller has authenticated.

Config: `support.intake_url`, `support.cutover_at`,
`support.retry_interval` in `instance.yaml`, editable in `/admin/server-config`
(each overridden by its `AGNES_SUPPORT_*` variable, which renders the field
read-only; the editor refuses a `retry_interval` that is not a multiple of 60,
since the scheduler runs on whole minutes). `AGNES_SUPPORT_INTAKE_SECRET` and
`AGNES_SUPPORT_PUSH_SECRET` resolve from the environment, then the vault (`/api/admin/support-secrets`
below), and never from `instance.yaml`. All five are read per call, so a
change needs no restart. The scheduler re-derives its rows every minute, so
the `support-sync` retry row appears, changes cadence or goes away within about
a minute of the change (it is dropped only after two consecutive checks find it
unconfigured, so a brief vault or database error does not unregister it).

### `/api/artifacts` — Artifacts (spec 2026-09-15)

Self-contained HTML/Markdown documents published at a stable link on a
dedicated reader host, with versions, comments (passage and document),
Reader/Commenter/Editor roles and passwords. `app/api/artifacts.py`
(collection + version routes), `app/api/artifact_comments.py` (comment
threads and their status),
`app/api/artifacts_admin.py` (usage + ownership transfer + GC trigger). The
reader host itself (`/p/{share_id}`, `/ds`, password unlock, review page) is a
separate surface — see `docs/artifacts.md`.

Every route below that backs a web-UI action is also reachable from the CLI
(`agnes artifact …`, `agnes design-system …`, `agnes admin artifacts …`) and
from MCP (`artifact_*`, `design_system_*`, `admin_artifacts_*`) — see the
CLI cheat sheet and MCP tool table in `docs/artifacts.md`. The
browser-only routes are `embed-codes` (the compare modal's visual side-by-side and the chat's docked artifact frame) and `people` (the "Add person" sharing picker's type-ahead).

- /api/artifacts — `GET` lists one page for the caller: `view=mine|shared|all|instance` (default `all`; `instance` is admin-only, and super-admin-only while super admin mode is on: `403 super_admin_required` for a Content admin, with a `message` and a `hint` pointing to `GET /api/me/super-admins`; `403 admin_required` for anyone else), `q` (title, owner name/email, the caller's own tags, the head version's summary and keywords, the text of the head document and the artifact's recorded decisions (title, statement, rationale); ranked, with a `search_snippet` per row), `tag` (one of the caller's tags), `keyword` (one keyword of the head version, exact; `400 invalid_content` when over 40 characters), `owner` (exact `owner_user_id` — unlike `q`, never a name/email substring; an unknown id or one with nothing visible to the caller returns the same empty page, never `404`), `status`, `has_live_data`, `include_trashed`, `sort=updated|created|opens|title|relevance` (default `relevance` with `q`), `limit`/`offset`. Returns `{data, total, limit, offset, view}`; each row adds `owner_name`, `owner_email`, `via_group_ids` (the caller's groups it is reachable through, `everyone` for everyone-scoped/instance-wide), `open_comments`, `open_proposals`, `opens_total`/`opens_unique` (`null` unless readership is on and the caller is owner, manager or admin; with the rollout switch `open_counts` on, set on every row for every caller), `my_tags` and `head_summary`/`head_keywords`/`head_summary_source` (the head version's summary). `POST` creates; it and the version submit below accept optional `summary` (≤2000 characters) and `keywords` (≤20, each ≤40; trimmed, lower-cased, de-duplicated) for the new version — `400 invalid_content` over a bound. `GET /api/artifacts/{artifact_id}` adds the same three `head_*` fields. Also `id` (one exact artifact id, still subject to the caller's visibility), `agent` (exact creating-agent id), `made_by_agents` (the caller's own artifacts made by an agent) and `watching` (artifacts the caller watches) and `report` (only reports: artifacts whose current version holds at least one query bound to an approved metric or certified query; ignored while metric governance is off); `keyword` matches the normalized topic. Each row adds `head_topics` (up to two), `access_label` (`only_owner`, `selected`, `everyone`, `public`) and `created_by_agent_name`, `verifiable_numbers` (the count of the current version's bound queries; `0` while metric governance is off), and `capabilities` (`{edit, share, ask_agnes}`: the caller may change the artifact's settings, may change who can open it, and the instance allows Ask Agnes in artifacts). An agent or shared-session credential gets `400 person_only_filter` for `tag`, `watching` and `made_by_agents`.
- /api/artifacts/facets — `GET` the counts behind the list sidebar, under the same filters as `GET /api/artifacts`, including `report` (`view=instance` stays admin-only, and super-admin-only while super admin mode is on: `403 super_admin_required` for a Content admin, `403 admin_required` for anyone else): `{status: {draft, final, trashed}, topics: [{topic, count}] (top 20, per distinct artifact), owners: [{user_id, name, count}], agents: [{agent_id, name, count}], made_by_my_agents, my_labels: [{tag, count}] | null, total}`. The `status` counts ignore `status` and `include_trashed`; every other count honours all filters, so a count equals the total paging returns with that value added as a filter. `my_labels` is the caller's private labels over the visible, filtered rows and is `null` for an agent or shared-session credential. CLI `agnes artifact facets [--json]`, MCP `artifact_facets`.
- /api/artifacts/tags — `GET` the caller's own private tags with artifact counts.
- /api/artifacts/people — `GET` type-ahead search for the "Add person" sharing picker: `q` (2-64 characters, trimmed, else `422 invalid_query`), `limit` (default and cap 10). Any signed-in human; 30 requests/minute/user (`429 rate_limited`). Returns `{data: [{user_id, email, name}]}`, restricted to active, non-service users and excluding the caller. Browser-only alongside `embed-codes` above — CLI/MCP grant flows take an email directly.
- /api/artifacts/by-share/{share_id} — `GET` the artifact behind a reader link (`https://<reader host>/p/{share_id}`): `{id, share_id, title, status, head_version, url}`, read-gated like `GET /api/artifacts/{id}` (`404 artifact_not_found` for an unknown share id and for one the caller cannot read alike). What the CLI and MCP tools call to accept a link wherever they take an artifact id.
- /api/artifacts/{artifact_id} — expiry-reminder settings on `PATCH` (Editor): `expiry_reminder_days` (1-365, `0` off, `null` the instance default; `409 expiry_reminder_enforced` while `artifacts.expiry_reminders.enforce` is on, `422 invalid_reminder_days` out of range), `expiry_remind_editors` (bool) and `expiry_reminder_agent_id` (an agent the owner may run, `null` none); the artifact row adds `effective_expiry_reminder_days` and `expiry_reminder_enforced`.
- /api/artifacts/{artifact_id} — "Ask Agnes" settings on `PATCH` (Editor): `chat_enabled` (bool, the artifact's opt-in) and `chat_agent_id` (slug or id of an agent the SETTING user owns, whose instructions the companion adopts; explicit `null` clears the pin, an omitted key leaves it). Both answer `409 artifact_chat_disabled` while the instance switch `artifacts.chat.enabled` is off; the pin also `403 chat_agent_not_owned` (someone else's agent, or a restricted principal) and `422 invalid_chat_agent` (no live agent by that slug or id). Every artifact row carries `chat_enabled` and `chat_available` (the instance switch AND the opt-in — what the reader menu's "Ask Agnes" item and the detail page's Ask button show on); `chat_agent_id` and `chat_agent_name` (resolved server-side, `null` when unpinned or the agent is gone) are manager-only and omitted for a Reader.
- /api/artifacts/{artifact_id} — suggested questions on `PATCH` (Editor): `chat_suggested_questions`, a list of at most 5 one-line questions of at most 200 characters each (trimmed, blank and duplicate items dropped; `422 invalid_chat_questions` otherwise; `[]` or an explicit `null` clears, an omitted key leaves them; setting a non-empty list answers `409 artifact_chat_disabled` while `artifacts.chat.enabled` is off, clearing is allowed). Every artifact row carries `chat_suggested_questions` (a list, possibly empty; empty for every reader while `artifacts.chat.enabled` is off, the stored list kept) for every reader — the artifact's conversation in the chat offers them as chips that put the question in the composer for the reader to send, until the conversation has a message; returned regardless of the instance switch (only the writes are gated). Mirrors MCP `artifact_settings(chat_suggested_questions=[...])` and `agnes artifact settings --chat-question … / --no-chat-questions`.
- /api/artifacts/{artifact_id}/tags — `PUT {tags?, add?, remove?}` sets the caller's private tags on an artifact they can read (`404 artifact_not_found` otherwise); tags are trimmed, lower-cased, 1-40 characters, at most 20 per artifact (`400 invalid_tag`). Returns `{artifact_id, tags}`.
- /api/artifacts/access-requests — `POST {share_id, message?}` asks the owner of the artifact behind a share link for Reader access (any signed-in person; an agent or other restricted credential gets `403`, a view-as session `404`): `{id, status, created_at}` with `201`, or `200` and the existing request when one from the caller is already pending. `404 not_found` when the link is not the artifact's current one, the artifact is in the bin, or the caller may not ask, so nothing about the artifact is revealed; `409 request_declined_recently` inside 7 days of a decline; `422 message_too_long` past 1000 characters; `429 quota_exceeded` past 150 requests a day. The owner is notified by email and chat after the response. `GET ?artifact_id=&status=pending&limit=&offset=` lists the requests for artifacts the caller owns (an Admin sees all): `{items: [{id, artifact_id, artifact_title, requester: {id, name, email}, message, status, created_at, decided_at}]}`; a pending request whose requester already has access, was deactivated, or whose artifact is in the bin is left out; `status` is `pending|approved|declined|resolved|cancelled`; the read is audited. CLI `agnes artifact access-requests list`, MCP `artifact_access_requests`.
- /api/artifacts/access-requests/mine — `GET ?share_id=` the caller's own state for a share link: `{state: form|pending|declined|has_access, request: {id, created_at} | null}`, sent with `Cache-Control: no-store`. `404 not_found` when the link is not current or the caller may not ask. Backs the request page; no CLI or MCP tool.
- /api/artifacts/access-requests/{request_id}/decision — `POST {decision: "approve" | "decline"}` (any other value is `422`), artifact owner or Admin. `approve` grants the requester Reader access: adds one grant, keeps every other, and tells the requester through the usual "shared with you" notice. Returns `{id, artifact_id, status, created_at, decided_at, granted_level}`; `status` is `resolved` and nothing is added when the requester already had access. `404 not_found` for anyone who may not decide, `403` in a view-as session, `409 request_closed` when the request was already answered or is no longer open (artifact in the bin, requester deactivated), `409 audience_exceeded` when the artifact's audience rule forbids the grant. `decline` closes the request; the requester gets one neutral notice with no reviewer or reason, and may ask again after 7 days. CLI `agnes artifact access-requests approve|decline`, MCP `artifact_access_request_decide`.
- /api/artifacts/{artifact_id}/actions — `GET` the report actions the artifact's head version declares: `{version, actions: [{id, label, inputs}]}`; any reader may list them. `409 feature_disabled` while the `report_actions` switch is off. Declarations are published with the version (`actions` on `POST /api/artifacts` and `POST /api/artifacts/{id}/versions`: `[{id, label, agent_id, task, inputs}]`, `task` holding `{alias}` placeholders and `inputs` mapping each alias to a query name of the same version; omitted keeps the base version's actions, `[]` removes them; `422 invalid_actions` for a bad declaration). CLI `agnes artifact actions`, MCP `artifact_actions`.
- /api/artifacts/{artifact_id}/actions/{action_id}/prepare — `POST {expected_version?, results?: {alias: result_id}}` resolves each input on the server from the caller's own results (the report's current numbers when an alias is not mapped), renders the task and returns the private preview `{id, artifact_id, share_id, version, action_id, action_label, task, inputs, agent, expires_at}`: the exact `task`, per-input row counts, truncation and computed time. Nothing is sent or run. A newer prepare of the same action replaces the open preview; a preview lives 10 minutes. Browser session only (a PAT, an agent session or view-as is refused); `409 action_version_changed` when `expected_version` is not the head, `409 action_input_unavailable` for a withheld, expired or missing result, `403 agent_not_runnable`.
- /api/artifacts/{artifact_id}/actions/{action_id}/previews/{preview_id} — `GET` the stored preview of the caller's own prepare, exactly as prepared (`Cache-Control: no-store`, never re-runs a query). `404 action_preview_not_found` for another reader's preview or another action, `409 action_preview_expired`, `409 action_version_changed` after a republish, `409 action_input_unavailable` once the caller lost access to the numbers, `403 agent_not_runnable`. The chat opens it with `POST /api/chat/sessions {action_preview: {artifact, action, preview}}`: the server revalidates the preview, derives the agent from it and creates an ordinary web session as that agent (no profile, nothing sent, the task is not part of the session's context); the browser then pre-fills the composer from this route. Refused with `400 action_preview_conflict` together with `profile`, `profile_context`, `agent_slug` or `preview_skill`. No CLI command or MCP tool by design.
- /api/artifacts/{artifact_id}/action-runs/{run_id}/confirm and /api/artifacts/{artifact_id}/action-runs/{run_id}/approval — `POST` retired: always `410 report_action_execution_retired` with a hint to prepare the action and open it in chat, whatever the `report_actions` switch says. Queued `report-action-start` jobs only mark their run failed (`execution_retired`) and start nothing.
- /api/artifacts/{artifact_id}/action-runs/{run_id} — `GET` one earlier action run (kept as history): `status` (`prepared`, `running`, `succeeded`, `failed`, `unknown`, `cancelled`, `expired`), `external_link`, and for the reader who confirmed it the frozen `task`, `inputs` and `session_id`. Another reader sees a shared-context run's status only. CLI `agnes artifact actions --run`, MCP `artifact_actions`.
- /api/artifacts/{artifact_id}/decisions — `GET` the decisions recorded on the artifact, newest first: `{data, may_manage, artifact_status}`; every reader may list them. `POST {title, statement?, rationale?, outcome?, decided_by_name?, decided_by_user_id?, decided_at?, version_number?, source_thread_ids?, supersedes_id?}` records one (Editor, `403 insufficient_level` otherwise), also while the artifact is `final`, refused only in the bin. `outcome` is `accepted` (default), `rejected` or `deferred`; `supersedes_id` names an accepted, not yet superseded decision of the same artifact, which then reads `superseded: true` (derived, never stored; deleting the newer decision frees it again). Each row carries `source_threads`: `{available, id, kind, label, url, version_number}` for a comment thread the caller may see and `{available: false}` for one they may not (or one that is gone), so a private comment's existence is not revealed. `400 invalid_content` for a bad field, `429 quota_exceeded` past 500 decisions. CLI `agnes artifact decision list|add`, MCP `artifact_decisions`, `artifact_decision_add`.
- /api/artifacts/{artifact_id}/decisions/{decision_id} — `GET` one decision (`404 not_found` for an unknown id); `PATCH` changes only the fields sent (Editor; an explicit `null` clears an optional one; `supersedes_id` supersedes an older decision); `DELETE` removes it (Editor, `204`). CLI `agnes artifact decision update|delete`, MCP `artifact_decision_update`, `artifact_decision_delete`.
- /api/workflows/dsl — `GET` the workflow language: `{dsl_version, json_schema, contracts}`, the JSON Schema of a definition and every action contract a `call` step may use (effect, retry class, destination fields, input, fingerprint). Behind the `agent_workflows` switch: `404 feature_disabled` while it is off. CLI `agnes workflow dsl`, MCP `workflow_dsl`.
- /api/workflows/validate — `POST {definition?, yaml?}` (exactly one) checks a definition and saves nothing: `{valid, errors: [{code, path, message}], warnings, digest, contracts, nested, disclosure, normalized}`. `400 invalid_content` when neither or both of `definition` and `yaml` are sent, or the YAML does not parse. CLI `agnes workflow validate`, MCP `workflow_validate`.
- /api/workflows/bpmn-drafts — `POST {xml, process?}` converts a BPMN 2.0 file (at most 1 MB; DTDs, entities and external references are refused) into a workflow draft and saves nothing: `{draft, yaml, report: {process, summary, elements: [{id, type, name, outcome, became, reason, step, needs_binding}], bindings_to_fill: [{name, kind, placeholder, lane, used_by, hints}], notes}, validation}` (`yaml` is null when the draft is not valid). `outcome` is `mapped`, `approximated`, `not_carried` or `ignored`; every binding in `bindings_to_fill` holds a placeholder the owner replaces before saving. `400 invalid_bpmn` for a file that is not readable BPMN. Save the draft with `POST /api/workflows`. CLI `agnes workflow import-bpmn`, MCP `workflow_import_bpmn`.
- /api/workflows — `GET` the workflows the caller can open, newest change first: `{data: [{artifact_id, title, owner_user_id, owner_name, owner_email, latest_version, active_version, paused_reason, updated_at}]}` (`?limit=`, 1 to 10000, default 10000, one pass over the workflows; `truncated` is true when the list may be incomplete (the limit or the scan budget was reached); the owner's name and email are for display and may be null). `POST {definition?, yaml?, title?}` validates and saves a new workflow as an Artifact owned by the caller (a person or their agent): `201 {artifact_id, version_number, digest, warnings}`, or `422 invalid_definition` with every problem. Nothing is activated. CLI `agnes workflow list|create`, MCP `workflow_list`, `workflow_create`.
- /api/workflows/{artifact_id} — `GET` one workflow (Reader): `{artifact_id, title, owner_user_id, owner_name, owner_email, authority_epoch, paused, active_version, active_authority_epoch, needs_reactivation, deputy_view, versions, version}` (`needs_reactivation` is true when the authority changed under the active version; `deputy_view` is true when the caller is an active deputy who cannot open the Artifact, and then `versions` is empty and `version` is null); `?version=` picks the version whose `definition` and `yaml` are returned (the latest by default); each version lists `contract_drift` when an action contract changed or disappeared since it was saved. `404 not_a_workflow` for an artifact that is not one. CLI `agnes workflow show`, MCP `workflow_show`.
- /api/workflows/{artifact_id}/runs — `POST {idempotency_key?}` starts a live run of the active version with the owner's authority (only the owner; `409 not_activated`, `409 workflow_paused`, `409 form_required` when the active version starts from a form); `GET` lists the workflow's runs, newest first (Editor; `?limit=`, `?before=<run id>` for the next older page). Starting needs the `agent_workflows` switch (`404 feature_disabled` while off); listing stays available. CLI `agnes workflow run|runs`, MCP `workflow_run`, `workflow_runs`. The list also takes `?since=` and `?until=` (timezone-aware instants on a run's creation time, half-open, at most 366 days apart), `?status=` (repeatable: `running` including stopping, `needs_you`, `failed`, `stopped`, `finished`) and `?mode=live|test`; without `since`/`until` it is not limited by date. `422 invalid_filter` for a naive, reversed or too long range.
- /api/workflows/{artifact_id}/runs/summary — `GET` (Editor; same `since`, `until`, `status`, `mode`; the window defaults to the 30 days (30 x 24 hours, rolling) before `until`, `until` to now) counts the root runs created in the window: `{runs, steps_executed, total_usd, average_usd, includes_reserved, has_runs, since, until}`. `steps_executed` counts steps that really ran in the run and its nested runs (not skipped, not replayed from a saved run). `total_usd` is the lifetime cost of those runs, reserved amounts included (`includes_reserved`); `average_usd` is null without runs; `has_runs` is true when the workflow has any run at all. `503 summary_timeout` when the period is too large to sum in time. `404 feature_disabled` while the `agent_workflows` switch is off (the run list stays readable). CLI `agnes workflow runs-summary`, MCP `workflow_runs_summary`.
- /api/workflows/{artifact_id}/test-runs — `POST {from_step?, seed_run_id?, idempotency_key?, input?}` starts a test run: reads run live, writes are simulated with labelled receipts. For a workflow that starts from a form `input` is required and checked like a submission (`422 input_required`, `422 invalid_input`); with `seed_run_id` it is refused (`422`) because the run keeps the saved run's input. `from_step` with `seed_run_id` starts at that step with the earlier steps' saved outputs (same version, `409 seed_version_mismatch` otherwise). Only the owner. CLI `agnes workflow test-run`, MCP `workflow_test_run`.
- /api/workflows/{artifact_id}/form — `GET` the form that starts the workflow: `{artifact_id, title, workflow, goal, activation_id, schema_digest, fields, can_submit}`, where `fields` is a JSON Schema object of flat properties (string with `maxLength`, number, integer, boolean, or a string enum). For the workflow's owner and the people the active activation names to submit it; anyone else, an unknown workflow and a workflow whose active version has no form all answer `404` (`form_not_found`, `form_not_available`), the owner of an inactive workflow `409 not_activated`. A person's own credential only (`403 principal_not_supported` for an agent or shared-session credential); `404 feature_disabled` while `agent_workflows` is off. CLI `agnes workflow form show`, MCP `workflow_form`.
- /api/workflows/{artifact_id}/form-runs — `POST {activation_id, input, idempotency_key}` submits the form and starts a live run with the owner's authority: `201 {run_id, created, state, submitted_at, started_at, finished_at}` (`200` with `created: false` for a retry with the same key and input). `input` is an object checked against the form (no unknown keys, required fields present, bool is not a number, strings at most 4000 characters, at most 16 KB; an empty string for an optional field is dropped, for a required one refused): `422 invalid_input`. `409 form_changed` when `activation_id` is no longer the active activation (read the form again), `409 idempotency_conflict` for the same key with other input, `409 workflow_paused`, `429 too_many_open_runs` (3 open per person, 10 per workflow) and `429 form_rate_limited` (20 an hour per person, 60 per workflow) with `Retry-After`; a retry of an accepted submission is never refused for a limit. The caller is always the authenticated person, never the body; a person who is neither the owner nor named to submit gets `404`. A person's own credential only. `GET` lists the caller's own submissions as receipts `{data: [{run_id, state, submitted_at, started_at, finished_at}]}` (the owner sees everyone's, `?limit=` 1 to 200); a submitter never sees the run's steps, outputs or console and cannot cancel it. CLI `agnes workflow form submit|list`, MCP `workflow_form_submit`, `workflow_form_runs`.
- /api/workflow-runs/{run_id} — `GET` one run for an Editor or the person who started it: `{run, runs, steps, invocations, paths}` with every attempt and receipt, the nested runs and the paths exercised, not exercised, simulated and seeded. Stays available when the switch is turned off. CLI `agnes workflow run-show`, MCP `workflow_run_show`.
- /api/workflow-runs/{run_id}/cancel — `POST` stops the run and every run nested in it; an attempt in flight becomes outcome-unknown and is never retried. Idempotent; stays available when the switch is turned off. CLI `agnes workflow cancel`, MCP `workflow_cancel_run`.
- /api/workflow-runs/{run_id}/invocations/{invocation_id}/reconcile — `POST {outcome: accepted|not_sent, note?}` settles an action whose outcome is unknown (invocation state `outcome_unknown`; `GET /api/workflow-runs/{run_id}` marks the ones you may settle with `can_reconcile`). Only the workflow's owner, an active deputy or the person whose connection made the send; a person's session or own PAT, never an agent or chat credential (`403`). Returns `{run_id, invocation_id, state, receipt_state, already_decided}` and wakes the run, which then carries on exactly as after any reconciliation. The same answer sent again returns `200` with `already_decided: true`; the opposite answer is `409 already_decided_differently`; an action that is not waiting is `409 not_unknown`. A stranger gets `404`, an Editor who is not allowed `403 not_allowed`. A deputy's answer is recorded and the owner notified. `not_sent` is final for that action: the step fails with "a person marked it as not sent" and the run never resends it (a later run may). `run_id` may be the root run or the run the action belongs to. Someone who may settle an action but is not an Editor gets `GET /api/workflow-runs/{run_id}` with `reduced: true` and only those actions (contract, digests, state, receipts). Stays available when the switch is turned off. CLI `agnes workflow reconcile`, MCP `workflow_reconcile`.
- /api/workflows/{artifact_id}/versions — `POST {definition?, yaml?, base_version, note?}` saves a new version (Editor; `403 insufficient_level` otherwise). `409 base_not_head` when a newer version exists, `422 invalid_definition` for a definition with problems; a trashed artifact is refused. Saving never activates a version. CLI `agnes workflow update`, MCP `workflow_update`.
- /api/workflows/{artifact_id}/versions/{version}/restore — `POST {base_version}` saves version `version`'s definition as a new version, after validating it again under the current rules (Editor; `403 insufficient_level` otherwise). `404 version_not_found` for a version this workflow does not have, `409 base_not_head` when `base_version` is no longer the head (never retried), `422 invalid_definition` when the old definition no longer passes (nothing is saved); a trashed artifact is refused. Returns `{artifact_id, version_number, digest, warnings, restored_from}`. The active version does not change. `GET /api/workflows/{artifact_id}` returns `undo_target` (the version "back" goes to, or null) and `restored_from` on each version. CLI `agnes workflow restore`, MCP `workflow_restore`.
- /api/workflow-approvals — `GET` the workflow actions waiting for the caller: `{data: [{id, artifact_id, run_id, step, contract, stage, policy, owner_routed, payload_hash, evidence_digest, policy_digest, reason_required, expires_at, created_at, content}]}` (`?limit=`, 1 to 200; `?artifact_id=` keeps one workflow's, applied before the limit). The caller is the named approver, or the owner or an active deputy for an owner-routed approval. `content` (destination, payload, evidence digests) is untrusted text and is null when it cannot be verified against `payload_hash`. Behind the `agent_workflows` switch. CLI `agnes workflow approvals`, MCP `workflow_approvals`.
- /api/workflow-approvals/{approval_id} — `GET` one approval for the person it was asked of: the same fields as the list plus `state` (`pending`, `approved`, `consumed`, `denied`, `expired` or `cancelled`; a pending approval past its deadline reads `expired`), `workflow_title` and `workflow_url` (the workflow's approvals tab, or null when the reader cannot open the workflow). `content` is returned only while the state is `pending`. It needs no access to the workflow itself. Visible to the named approver, or for an owner-routed approval to the owner or an active deputy; anyone else, and a missing id, get the same `404`. The Inbox item links to the web page that uses it, `/workflow-approvals/<id>`. Behind the `agent_workflows` switch. No CLI or MCP equivalent by design (`agnes workflow approvals` and `workflow_approvals` list what is waiting).
- /api/workflow-approvals/{approval_id}/decision — `POST {decision: approve|reject, payload_hash, reason?}` decides one approval (`reason`, up to 2,000 characters, is stored; rejecting an item with `reason_required: true`, one inside a rework block, without a reason is `400 reason_required`). Interactive web session only (a PAT, agent or chat credential gets `403`); `409` when the approval is closed, expired or the `payload_hash` no longer matches what was reviewed; `403 not_eligible` for anyone but the named approver, the owner or an active deputy. A deputy's answer is recorded and the owner notified. No CLI or MCP equivalent by design.
- /api/workflow-tasks — `GET` the workflow steps waiting for the caller's answer: `{data: [{id, artifact_id, run_id, step, task, answer_schema, test_run, expires_at, created_at}]}` (`?limit=`, 1 to 200; `?artifact_id=` keeps one workflow's, applied before the limit; `?q=` keeps the tasks whose step name or question holds every word, any case, also before the limit). A task belongs to the person a `human` step names in its bindings, and to nobody else: not the owner, not a deputy. `answer_schema` is the JSON Schema the answer must fit (always an object); `task` is untrusted text written by the workflow's author. A test run gives the task to the person who started the test (`test_run` is true). Needs the `agent_workflows` switch. CLI `agnes workflow tasks`, MCP `workflow_tasks`.
- /api/workflow-tasks/{task_id} — `GET` one task for the person it was given to, with the workflow's title: the same fields as the list plus `workflow_title` and `state`. It needs no access to the workflow itself; anyone else gets `404`. The Inbox item links to the web page that uses it, `/workflow-tasks/<id>`.
- /api/workflow-tasks/{task_id}/answer — `POST {answer: {...}}` answers one task. Interactive web session only (a PAT, agent or chat credential gets `403`); `403 not_eligible` for anyone but the named person; `409 task_closed` when the task was already answered, expired or cancelled; `422 invalid_answer` when the answer does not fit `answer_schema` (the task stays open). The run continues within a moment. Audited as `workflow.task.answer`; the answer itself is not recorded in the audit log. No CLI command or MCP tool answers.
- /api/workflows/{artifact_id}/readiness — `GET ?version=&probe=&acknowledged=` (owner or an active deputy; `404` for anyone else who cannot open the workflow): the readiness check, `{ready, version_number, digest, authority_epoch, checks: [{code, status, kind, message, path, subject}], disclosure: {acknowledgements_required, blocked}, duration_ms, probed_connections}`. `status` is `ok`, `red` or `unknown`; only an all-`ok` report is ready. Local checks (definition valid, bindings resolve, agents ready, contracts current, dollar cap present, step profiles enforceable, consents given, disclosures acknowledged, nested workflows active) plus a bounded live check of each connection (a recent healthy observation is reused). Costs no model tokens. CLI `agnes workflow readiness`, MCP `workflow_readiness`.
- /api/workflows/{artifact_id}/activation — `POST {version?, acknowledged?}` (owner only, a person, never an agent): `200` with the activation `{id, version_number, definition_digest, authority_epoch, state, acknowledgements}`, or `422 not_ready` carrying the readiness report. `acknowledged` lists the `pair_id` of every disclosure the owner accepts. `409` when the active activation, the digest or the authority epoch moved since the check, or the workflow is paused. CLI `agnes workflow activate`, MCP `workflow_activate`.
  `DELETE` (owner only) retires the active activation, `204`; a saved version is kept as evidence. CLI `agnes workflow deactivate`, MCP `workflow_deactivate`.
- /api/workflows/{artifact_id}/pause — `POST` (owner or an active deputy): `{paused, changed, by, paused_reason}`. A deputy's pause is stored under the deputy's identity and the owner is notified. CLI `agnes workflow pause`, MCP `workflow_pause`.
- /api/workflows/{artifact_id}/resume — `POST` (owner; a deputy only after a pause the owner or a failure limit set; `403 not_eligible` otherwise, `403` while the artifact is in the bin): `{paused, changed, by}`. CLI `agnes workflow resume`, MCP `workflow_resume`.
- /api/workflows/{artifact_id}/consents — `GET` the consents (owner or deputy): `{data: [{id, person_user_id, person_name, person_email, connection_ref, scope, succession_allowed, expires_at, revoked_at, live}]}`. `POST {connection, operations, resources?, outputs?, expires_at?, succession_allowed?}` lends the caller's own connection to a workflow whose definition asks for it; with `connection: agent:<slug>` and operations `run:<step>` or `approve:<step>` it lends one of the caller's agents to run or approve those steps instead (the workflow's owner then runs a copy under their own account), behind the `workflow_shared_agents` switch (`403 consent_not_requested` otherwise, `422` for a wider scope than the workflow asks, `409 consent_exists`): `201`, the authority epoch moves and the owner is notified. CLI `agnes workflow consent list|grant`, MCP `workflow_consents`, `workflow_consent_grant`.
- /api/workflows/{artifact_id}/consents/{consent_id} — `DELETE` (the person who gave it or the owner): `204`; the epoch moves and an active workflow is paused. CLI `agnes workflow consent revoke`, MCP `workflow_consent_revoke`.
- /api/workflows/{artifact_id}/deputies — `GET` the active deputies and their recorded operations (owner or deputy): `{deputies, events}`; each deputy carries `deputy_name` and `deputy_email` for display. CLI `agnes workflow deputy list`, MCP `workflow_deputies`.
- /api/workflows/{artifact_id}/deputies/{deputy_user_id} — `PUT {ends_at}` names a deputy (owner only; `ends_at` is required, in the future and at most 366 days ahead). `DELETE` ends the grant. A deputy can see runs and readiness, pause, resume, rerun a failed run, settle an unknown outcome and answer approvals routed to the owner, nothing else. CLI `agnes workflow deputy add|remove`, MCP `workflow_deputy_set`, `workflow_deputy_remove`.
- /api/workflows/{artifact_id}/event-webhook — `GET` (owner only, a person) the one HTTPS address that receives the workflow's run events and how its deliveries go: `{configured, url, enabled, consecutive_failures, disabled_at, last_attempt_at, last_success_at, last_status, last_error, queued, delivered, dead, dropped}`; the secret is never returned. `PUT {url}` sets it (`400 webhook_url_forbidden` when it is not HTTPS or resolves to a private, loopback, link-local or metadata address, checked again before every delivery) and returns the same shape plus a new `secret`, shown once; events still queued for the old address are dropped (`409 vault_key_not_configured` when the server has no `AGNES_VAULT_KEY`; the secret is stored encrypted). A handover removes the address, so the new owner sets it again. `DELETE` removes it, `204`, and drops what is queued. CLI `agnes workflow event-webhook show|set|remove`; no MCP tool. Events: `workflow_run.started`, `workflow_run.waiting`, `workflow_run.finished`, for root runs only; the body is `{event_id, sequence, type, occurred_at, workflow_artifact_id, version, run_id, state, trigger_kind, mode, started_at, finished_at, counts: {steps_finished, waiting}}` signed with `x-agnes-signature: sha256=<hex HMAC-SHA256(secret, raw body)>`. Delivery is at least once with up to eight attempts, so a receiver dedupes on `event_id` and orders by `sequence`; the address is switched off after `agent_api.webhook_max_failures` failures in a row (default 5). Needs `agent_workflows`.
- /api/workflows/{artifact_id}/event-webhook/rotate-secret — `POST` (owner only): replaces the signing secret and returns it once, in the same shape as `PUT`. CLI `agnes workflow event-webhook rotate`.
- /api/workflows/{artifact_id}/event-webhook/reenable — `POST` (owner only): turns deliveries back on after failures stopped them; returns the `GET` shape. CLI `agnes workflow event-webhook reenable`.
- /api/workflows/{artifact_id}/webhook-trigger — `GET` (owner only, a person) whether the workflow can be started by a signed webhook: `{armed, declared, fire_url, provider, rate_limit_per_hour, max_concurrent_runs, armed_at, accepted_24h, ignored_24h, rate_limited_24h, rejected_24h, last_delivery_at}`; the secret is never returned. `PUT {provider?, secret?, rate_limit_per_hour?, max_concurrent_runs?}` arms it (owner only, interactive session token, never a PAT or a chat session) and returns the same shape plus a `secret`, shown once; `provider` is `agnes` (default), `github` or `linear` for a `webhook: true` workflow and `jira` for a workflow whose latest version declares `trigger: {event: {jira: issue_created, site, project}}` (the `declared` and `declared_event` fields of the `GET` shape say which), `secret` may be supplied for github, linear and jira only (16 to 512 characters), the limits default to 60 an hour and 3 open runs and are bounded at 10000 and 50. `409 trigger_not_declared` when the latest version lacks `trigger: {webhook: true}` (or the Jira event trigger for `jira`); `409 vault_key_not_configured` without `AGNES_VAULT_KEY` (the secret is stored encrypted). Arming again replaces the secret. A handover removes the trigger. `DELETE` disarms it, `204`. `POST .../rotate-secret` (optional `{secret}` for github, linear and jira) replaces the secret and returns it once. CLI `agnes workflow webhook-trigger show|arm|rotate|disarm`; no MCP tool. Needs `agent_workflows`.
- /api/workflows/{artifact_id}/webhook-trigger/rotate-secret — `POST` (owner only, interactive session token): replaces the signing secret and returns it once, in the same shape as `PUT`; optional `{secret}` for github, linear and jira. CLI `agnes workflow webhook-trigger rotate`.
- /api/v1/workflow-triggers/{artifact_id}/fire — `POST`, public: the sender is an outside system, admitted by the signature under that workflow's own secret. Order: `agent_workflows` off, no armed and enabled trigger, or an unknown workflow answer the same `404 trigger_not_found` before anything else; body over 256 KB `413 payload_too_large` (while streaming); signature `401 bad_signature`; timestamp (agnes: `X-Agnes-Timestamp`, linear: body `webhookTimestamp`, within 300 s) `401 stale_timestamp`; a body that is not a JSON object, nests deeper than 20 levels, holds more than 10000 values or contains a null character `400 invalid_payload`; then, under the workflow lock and in one transaction: a repeat `202 {"status": "duplicate", "run_id"}`, a paused or inactive workflow `202 {"status": "ignored"}` (recorded, never run later), the hourly cap `429 rate_limited`, the open-run cap (live root runs only) `429 too_many_open_runs`, else the run is created and recorded as a delivery together, `202 {"status": "accepted", "run_id"}`. A `jira` trigger verifies `X-Hub-Signature: sha256=<hex HMAC-SHA256(secret, raw body)>` over the raw body before parsing, requires an integer millisecond body `timestamp` within 24 hours back and 5 minutes ahead (`401 stale_timestamp`), and ignores (recorded without a dedupe key) any event other than `jira:issue_created`, or one whose `issue.self` host or project key differs from the active definition, read under the workflow lock; its identity `jira:<site>:<issue id>` is kept across activations and its run input is a bounded projection of the issue, not the raw body. Repeats are keyed on the authenticated content, never on an unsigned header: agnes `sha256(timestamp + "." + body)`, github and linear an `delivery_id` or `event_id` field inside the signed body when it has one, else `sha256(body)`; the key is per workflow, so it survives a new activation, and is kept 30 days. The run is `trigger_kind: webhook`, live, owner authority, no initiator; the body is stored as the run's input and reaches the workflow only as `$run.input`, which agent steps receive as content, never as instructions. Audit: `workflow_trigger.fire` and `workflow_trigger.rejected` (provider, outcome, run id and size only).
- /api/workflows/{artifact_id}/handover — `POST {new_owner_user_id}` (owner only): hands the workflow over. It is paused (`ownership_transfer`), the authority epoch moves, pending approvals are voided, deputies are removed and consents that do not allow succession lapse. CLI `agnes workflow handover`, MCP `workflow_handover`.
- /api/artifacts/{artifact_id}/versions/{number}/decision-suggestions — `POST` (no body, Editor): the instance's server-side model drafts candidate decisions for that version from the diff to the previous live version, the version note and the comment threads addressed in it (or dismissed on it), and they are RETURNED, not saved: `{version, drafts: [{title, statement, rationale, outcome, source_thread_ids}]}`; every cited thread id is one the model was shown. `409 llm_not_configured`, `409 nothing_to_suggest` when the version has no note, change or resolved comment, `502 llm_failed` on a provider error or past `artifacts.summaries.suggest_timeout_seconds`, `429 rate_limited` past `artifacts.summaries.suggest_per_minute`. Recorded in the `llm_calls` ledger as workload `artifacts`, purpose `artifact_decision_suggest`. CLI `agnes artifact decision suggest`, MCP `artifact_decision_suggest`.
- /api/artifacts/{artifact_id}/visibility — `PUT {visibility, password?}` (owner): `instance` or `public`. An optional `password` is set in the same write as the switch to `public`, so a refused password (`400 invalid_content` for an empty one) leaves the visibility unchanged; `409 password_requires_public_link` with `instance`.
- /api/artifacts/{artifact_id}/password
- /api/artifacts/{artifact_id}/rotate-link
- /api/artifacts/{artifact_id}/cover — the artifact's cover image, always 1200x630. `GET` (read level) returns the image bytes: the uploaded cover, else the one extracted from the head version's `og:image` `data:` URI, else a generated card; `Cache-Control: private, max-age=300`, and `cover_url` on every artifact row carries an `h` parameter that changes with the image. `PUT {image}` (Editor) sets the uploaded cover from a base64 data URL (PNG, JPEG, WebP or GIF, at most 2 MB, 6000 px per side, 25 megapixels; SVG refused) and returns `{cover_source, cover_url}`; it publishes no version. `DELETE` (Editor) removes it and answers `204`. `400 cover_image_invalid` (with `reason`: `not_a_data_url`, `not_base64`, `svg_refused`, `unsupported_format`, `undecodable`, `dimensions_too_large`, `decompression_bomb`) and `413 cover_image_too_large`. `POST /api/artifacts` accepts the same data URL as optional `cover`. `GET /api/artifacts` rows and `GET /api/artifacts/{id}` carry `cover_source` (`author` | `extracted` | `generated`) and `cover_url`.
- /api/artifacts/{artifact_id}/restore
- /api/artifacts/{artifact_id}/purge
- /api/artifacts/{artifact_id}/versions
- /api/artifacts/{artifact_id}/versions/{number}
- /api/artifacts/{artifact_id}/versions/{number}/summary — `PATCH {summary?, keywords?}` edits one version's summary and keywords; only the fields sent change, `summary: null` clears it. For the version's author or an Editor (`403 insufficient_level` otherwise; `404` when the artifact or version is not visible). Returns the version row with `summary`, `keywords`, `summary_source` (`author` | `llm`). A new version inherits no summary. With `artifacts.summaries.llm_enabled` on, a version published without one gets an LLM summary via the `artifacts-summarize` worker job, never overwriting an author's. An optional `suggestion_token` (from `…/summary/suggest`) stores the text as `summary_source: llm` when it is saved exactly as suggested; edited text is the author's.
- /api/artifacts/{artifact_id}/versions/{number}/summary/suggest — `POST` (no body): the instance's server-side model writes a summary + keywords for that version and they are RETURNED, not saved: `{summary, keywords, suggestion_token}`. Same permission as editing the summary, independent of `artifacts.summaries.llm_enabled`. `409 llm_not_configured` when no server-side model is configured, `409 empty_document` when the version has no text, `502 llm_failed` on a provider error or past `artifacts.summaries.suggest_timeout_seconds` (default 60), `429 rate_limited` past `artifacts.summaries.suggest_per_minute` per user (default 10). Recorded in the `llm_calls` ledger as workload `artifacts`, purpose `artifact_summary_suggest`. CLI `agnes artifact summary <id> --suggest [--apply]`, MCP `artifact_suggest_summary`.
- /api/artifacts/{artifact_id}/head
- /api/artifacts/{artifact_id}/diff/{spec}
- /api/artifacts/working-copies — `POST {artifact_id?, title?, mode?: "document" | "slides"}` → `201` with the working copy (`id, artifact_id, title, markdown, mode, revision, base_version, published_revision, published_version, created_at, updated_at`) plus `pinned`; `GET ?limit=&cursor=` → `{data: [...], has_more, next_cursor}` (the caller's own, newest first, without the Markdown body and with `size_bytes` instead; `limit` 1-100, default 50; copies of an artifact the caller can no longer read are left out; read the body with `GET` of one). A working copy is the person's private Markdown draft of the web editor (needs the `artifact_web_editor` switch, else `404 artifact_web_editor_disabled`, except the two reads). Without `artifact_id` it starts an empty document (a Slides one carries the `agnes: {mode: slides}` front matter); with it, the text is the Markdown source of the artifact's head version (`409 source_not_markdown` when the head is HTML) and `base_version` is that version; a second `POST` for the same artifact returns the existing copy with `200`. A publish that committed but lost its receipt is reconciled before the next one (the newest live version carrying one of the copy's publish tokens becomes the base), so the next publish continues the same artifact. When the artifact's link serves a pinned version the text comes from the newest live one and `pinned` is true. Editor level on the artifact is required; a Final artifact answers `409 finalized` and a trashed one `409 invalid_state`. A person's own credential only: an agent or shared-session credential answers `403 principal_not_supported`. Browser-only. Copies whose artifact the caller can no longer open are listed as minimal entries (`access_lost: true`, no title or text) that can only be deleted; they still count towards `artifacts.limits.max_working_copies_per_user`. The cap counts only copies with unpublished changes (never published, or saved after the last publish), so a published and untouched copy never uses it up.
- /api/artifacts/working-copies/{working_copy_id} — `GET` the caller's working copy (`404 working_copy_not_found` for anyone else's); `PUT {markdown, title, expected_revision}` autosaves it and answers the new revision (`409 stale_revision` with `current_revision` when `expected_revision` is not the current one; the check and the write are one atomic statement; `413 too_large` over `artifacts.limits.max_html_bytes`; the answer carries the `mode` derived from the front matter (a `mode` in the request is ignored)); `DELETE` removes it (`204`); with `?expected_revision=N` it removes the copy only while it is still at revision `N` and was never published, otherwise `409 stale_revision` with `current_revision` and the copy is kept (the editor uses this to drop an untouched copy it refused to open). Browser-only.
- /api/artifacts/working-copies/{working_copy_id}/publish — `POST {revision, summary?, keywords?}` publishes that revision (`409 stale_revision` unless it is the current one) as a new artifact (instance defaults, the editor's first version) or, for a copy taken from an artifact, as a new version against its `base_version` (`409 base_not_head` with `head_version` when a newer version exists; the working copy is kept). `summary`/`keywords` omitted are copied from the base version; an empty value clears them. → `{artifact_id, version, url, share_id, head_version, pinned}`. Retry-safe: the version carries the publish token `wc:<id>:<revision>`, so a retry returns the version already made (also after later revisions) and `409 publish_in_progress` answers while an earlier attempt has not finished. Changing between Document and Slides also sets the artifact's presentation setting (`start` / `available`) when the new version becomes the served head (not under a pinned head). Browser-only.
- /api/artifacts/working-copies/{working_copy_id}/rebase — `POST {to_version, expected_revision, markdown?, title?}` moves the working copy onto the artifact's newest live version so it can be published on top: `to_version` must be that version (`409 base_not_head` with `head_version` otherwise), `markdown` replaces the text (the mode then follows its front matter), `title` replaces the title, and the revision is bumped by a compare-and-set (`409 stale_revision` with `current_revision`). `409 invalid_state` for a copy that has no artifact yet, `403 insufficient_level` below Editor, `409 finalized` for a Final artifact. → the working copy without its text (`id, artifact_id, title, mode, revision, base_version, published_revision, published_version, created_at, updated_at`). Browser-only.
- /api/artifacts/working-copies/{working_copy_id}/assist — `POST {action?: "rewrite" | "shorten" | "formal", message?, selection: {markdown, context?}, base_revision, history?: [{instruction, reply, proposal_markdown}]}` (exactly one of `action` and `message`; `history` holds up to 6 earlier turns, 12000 characters, when refining a proposal, else `400 assist_history_invalid`; web only) asks the editor assistant for a proposal for the selected text and returns `{turn_id, reply, operation: {kind: "replace", markdown} | null, base_revision, charged: "settled" | "unknown"}`; nothing is written. Needs the `artifact_web_editor` switch. `404 artifact_web_editor_disabled` (or `working_copy_not_found`), `409 llm_not_configured`, `409 stale_revision` (the revision is checked when the request arrives only), `409 assist_in_progress`, `429 daily_limit` (`remaining_usd`, `limit_usd`, `resets_at`; `artifacts.editor_assistant.daily_limit_usd`, per person per UTC day), `422 proposal_rejected` and `502 llm_failed` (both with `turn_id` and `charged`). Audit `artifact.working_copy.assist`.
- /api/artifacts/working-copies/{working_copy_id}/assist/slides — `POST {blocks: [{type, text}], base_revision}` (2-300 top-level blocks, `text` at most 120 characters; web only) asks the editor assistant where the document should be split into slides and returns `{turn_id, reply, breaks: [int], slides, base_revision, charged: "settled" | "unknown"}`; `breaks` are zero-based indices into `blocks` where a new slide starts (validated: whole numbers, ascending, `1..n-1`, none next to a `rule` block, at most 60 slides in total); nothing is written. Same switches, daily limit and errors as `/assist`, plus `400 invalid_content` when the outline would cost more than $1.00 at the worst case. Audit `artifact.working_copy.assist` (`action: "slides"`).
- /api/artifacts/working-copies/{working_copy_id}/assist/diagram — `POST {instruction, selection_markdown?, context_markdown?, base_revision}` (`instruction` at most 500 characters and may be empty only with `selection_markdown`, at most 6000 characters; `context_markdown` at most 2000 characters; web only) asks the editor assistant to draw a diagram and returns `{turn_id, reply, figure_html, base_revision, charged: "settled" | "unknown"}`; `figure_html` is the sanitised `<figure class="agnes-diagram">` block to insert, empty when the model only answered. Nothing is written. Needs the `artifact_web_editor` switch (rechecked before every provider attempt and after the model answered). `404 artifact_web_editor_disabled` (or `working_copy_not_found`), `409 llm_not_configured`, `409 stale_revision`, `409 assist_in_progress`, `429 daily_limit`, `422 proposal_rejected` (the drawing failed the server check; charged) and `502 llm_failed` (both with `turn_id` and `charged`). Audit `artifact.working_copy.assist` with `action: "diagram"`.
- /api/artifacts/working-copies/{working_copy_id}/assist/message — `POST {message, selection?: {markdown, context?}, document_snapshot?: {markdown, excluded?}, blocks?: [{type, replaceable, markdown?, label?}], anchor_kind: "after_selection" | "after_cursor" | "end", base_revision, history?, summary_history?: [{instruction, reply, proposal_markdown}]}` (`history` goes with the original `selection` when a rewrite proposal is open and `kind: "rewrite"` then refines it; `summary_history` goes with an open summary and `kind: "summary"` then returns the refined paragraph in `summary`; never both, at most 6 turns and 12000 characters; `message` 1-500 characters; send exactly one of `document_snapshot` and `blocks`; `document_snapshot.markdown` at most 16000 characters, `excluded` any of `code`, `diagrams`, `images`, `link_targets`, `embedded`; `blocks` lists every top-level block in order with its position as its index, at most 1000 blocks and 16000 characters of `markdown` (replaceable) or `label` (not replaceable: drawings, embedded HTML, rules and anything holding an inline image), link and image addresses included, and allows `kind: "edit"`; web only) sends what the person typed and lets the assistant decide, returning `{kind: "reply" | "rewrite" | "insert" | "diagram" | "summary" | "edit", turn_id, reply, summary?, operation?: {kind: "replace", markdown}, insertion?: {markdown, anchor_kind}, edit?: {operations: [{kind: "move" | "delete" | "replace" | "insert", block?, after?, markdown?}]}, figure_html?, routing_turn_id?, base_revision, charged: "settled" | "unknown"}`: `rewrite` (needs a selection) is validated like `/assist`, `insert` is new Markdown for the anchor (validated: no HTML, code, image, rule or first-level heading, links only to addresses the person wrote, at most 12 blocks and 6000 characters, within the document size limit, not a copy of the document), `edit` (only with `blocks`) is validated on the server: whole-number indices in range (`after` -1 is the top), a block is the subject of at most one operation, no self-move, nothing placed after a moved or deleted block, no `replace` of a block that is not replaceable, no empty text, at most 200 operations and 20000 characters of text, every text through the same text checks as `insert` (links only to addresses already in the saved draft or typed by the person); the editor applies all of it or none, as one undo step. `diagram` carries the sanitised figure of a second turn (`turn_id` is that turn, `routing_turn_id` the routing one). Nothing is written. Needs the `artifact_web_editor` switch (rechecked before every provider attempt and after the model answered). `404 artifact_web_editor_disabled` (or `working_copy_not_found`), `400 invalid_content` (`reason: "document_too_long"` over 16000 characters), `409 llm_not_configured`, `409 stale_revision` (checked when the request arrives only), `409 assist_in_progress`, `429 daily_limit`, `422 proposal_rejected` and `502 llm_failed` (both with `turn_id` and `charged`). Audit `artifact.working_copy.assist` (`action: "message"`, `routed`).
- /api/artifacts/working-copies/{working_copy_id}/assist/summary — `POST {markdown, base_revision, message?, history?: [{instruction, reply, proposal_markdown}]}` (web only) asks the editor assistant for a short summary to put at the top of the document and returns `{turn_id, reply, summary, base_revision, charged: "settled" | "unknown"}`; nothing is written. `markdown` is the whole document text as Markdown without code, embedded blocks and images; the whole text is sent to the configured model provider. `summary` is one paragraph of at most 600 characters with bold or italics only (validated: `422 proposal_rejected` for anything else), or empty when the model only answered. `message` and `history` go together when refining the latest summary. Same switches, daily limit and errors as `/assist`, plus `400 invalid_content` (`reason: "document_too_long"` over 16000 characters, `"document_too_costly"` when the worst case would cost more than $1.00) and `400 invalid_content` for a blank document. Audit `artifact.working_copy.assist` (`action: "summary"`).
- /api/artifacts/working-copies/{working_copy_id}/assist/chat — `GET` the assistant conversation saved with the caller's working copy → `{generation, turns: [{turn_id, kind: "reply" | "rewrite" | "insert" | "diagram" | "summary" | "slides" | "edit", asked, answered, proposal, outcome: "open" | "accepted" | "dismissed" | "superseded" | null, created_at}]}` (the last 50 turns and at most 200 KB; `proposal` is bounded text, a drawing is stored as its caption and brief); `DELETE` starts a new conversation: it erases the turns, raises the generation and returns `{generation}`. Only the owner of the working copy with a person's own credential (`404 working_copy_not_found` for anyone else, `403 principal_not_supported` for an agent); needs the `artifact_web_editor` switch, else `404 artifact_web_editor_disabled`. The conversation is also erased when a publish of a newer revision is recorded, and goes with the working copy when it is discarded. Every assistant request (`/assist`, `/assist/slides`, `/assist/summary`, `/assist/diagram`, `/assist/message`) takes the `generation` as `conversation_generation` and answers `saved`: the turn is added to the conversation only while the generation is the stored one (a turn finished after a new conversation, a publish or a discard is answered but not saved); omitted, nothing is saved and `/assist/message` sends no earlier turns to the model; `save_failed` is true when saving failed on the server and the answer is still valid. The history turns of `/assist` and `/assist/message` take an optional `turn_id` so a saved turn already in the thread is not repeated. Audit `artifact.working_copy.assist_chat_clear` for `DELETE`. Browser-only.
- /api/artifacts/working-copies/{working_copy_id}/assist/{turn_id}/outcome — `POST {outcome: "accepted" | "rejected" | "superseded", conversation_generation?}` (web only) records what the person did with a proposal of the editor assistant and returns `204`. The turn must be the caller's, belong to this working copy and have returned a proposal, otherwise `404`. The first outcome of a turn wins; later calls change nothing and also return `204`. `superseded` (a refinement replaced the proposal) updates the saved conversation only. The outcome written to the saved conversation is the one the ledger settled on (the first outcome wins), while `conversation_generation` is the stored one; `503 chat_outcome_not_saved` when that write failed, and the call may be repeated. Needs the `artifact_web_editor` switch. It feeds the `agnes.artifact.assist` workspace usage telemetry event. Audit `artifact.working_copy.assist_outcome`.
- /api/artifacts/working-copies/{working_copy_id}/preview-code — `POST {revision}` → `{url, expires_in: 120}` where `url` is `https://<reader host>/w/{working_copy_id}/preview?c=<code>`, rendering exactly that saved revision (`409 stale_revision` otherwise) through the same builder as a publish. The code is single-use, bound to the caller's credential, the reader host, the main origin and that revision, stored hashed, and re-checked (switch, ownership, Editor level, revision) when spent; the page carries the embed content policy (sandbox, no live data, framable by the main origin only). Browser-only.
- /api/artifacts/{artifact_id}/embed-codes — `POST {versions: [n, ...], purpose?: "embed" | "ask"}` (read level, 1-2 versions; `purpose` defaults to `embed`) → `{codes: {"<n>": code}, expires_in: 120}`. UI-only helper for the detail page's compare modal (`embed`) and the artifact docked beside a chat conversation (`ask`): each code is single-use, lives 120 s, is bound to the artifact, that version, the caller, the reader host and its purpose, is stored hashed and never logged, and is redeemed by `GET https://<reader host>/p/{share_id}/v/{n}/embed?c=<code>` instead of the reader-host session cookie (a browser does not send that cookie into a cross-site frame). An `ask` code names exactly one version (`422 ask_embed_one_version`) and is redeemed with `&ask=1`, which renders the frame like the reading page — a read-only live-data token bound to the code and the selection helper — while `ask=1` with a plain code, or an ask code without the flag, renders the plain preview; the ask gate (`409 artifact_chat_disabled`) is the instance switch `artifacts.chat.enabled` only — not the artifact's own `chat_enabled`, so any artifact the caller can read may be docked live beside a conversation. Only a live version is codeable (`404 version_not_found` otherwise); an agent principal gets `403 embed_codes_interactive_only` whatever the purpose. The reader host re-checks current access and that the artifact is not trashed; any failed redemption renders the same embed gate as a signed-out frame and sets no cookie.
- /api/artifacts/{artifact_id}/comments — the one way someone who is not an Editor contributes (migration `0156`). `POST {body, selector?, version?, title?}` (read level): with `selector` (`{exact, prefix?, suffix?}`, `version` required) a **passage** comment, anchored and re-verified against that version's text (`422 anchor_not_found`), body ≤10 000 chars; without it a **document** comment, Markdown ≤200 KB (`413 too_large`), optional `title` ≤200 chars, about the head unless `version` names another. Open to `may_comment` — Commenters and Editors always, every reader while `comments_open` is on, never an anonymous caller (`403 insufficient_level`); refused in the trash; spends the hourly comment counter (`429 quota_exceeded`). `GET [?status=open|addressed|dismissed&kind=passage|document&origin=comment|form&version=N]` returns `{data, scope: "all"|"own", counts, may_comment, may_moderate}` — `scope: "own"` (only the caller's threads) when `comments_visible` is off and the caller is not an Editor. Each thread: `id, kind, origin, version_number, selector, title, body, author_user_id, author_name, status, addressed_in_version, status_note, status_by, status_at, created_at, replies, mine, url`. Every thread and every reply carries `url` — the review page opened on it (`/p/<share_id>/review#rv-thread-<id>`, `#rv-reply-<id>` for a reply), `null` when the instance has no reader host. The CREATED thread (the `POST` response only) also carries `artifact_title`, so a caller confirms the write by title and link, never by a bare id. Fires the `comment` webhook event.
- /api/artifacts/{artifact_id}/comments/{thread_id} — `GET` one (`404` when it is someone else's hidden thread). `PATCH {status, addressed_in_version?, note?}`: an Editor sets `addressed` (needs `addressed_in_version`), `dismissed` (optional `note` ≤500) or back to `open`; the author may only set `dismissed` on their own OPEN comment (a withdrawal, noted "withdrawn by the author"); anything else `403 insufficient_level`. `DELETE` — its author or an Editor. Each fires the `comment` event.
- /api/artifacts/{artifact_id}/comments/{thread_id}/replies — `POST {body, mentions?}` (whoever may comment and may see the thread); the created reply carries `artifact_title` and `url` (its own review-page link, `#rv-reply-<id>`) like a created thread does.
- /api/artifacts/{artifact_id}/links — `GET` the artifacts linked to this one: `{related, references, referenced_by}`, each item `{id, title, status, kind, source_version, created_at}`. Only artifacts the caller may read appear; an unreadable or trashed one is omitted entirely.
- /api/artifacts/{artifact_id}/knowledge — `GET ?max_chars=` (5000-200000, default 30000) the knowledge bundle an agent reads first: `{artifact, outline: {version, representation, total_chars, headings: [{level, text, offset}]}, decisions: {current, superseded_count}, comments: {scope, counts, open, recent}, links, versions: {total, data}, live_data, omitted: [{section, count, reason, mcp, cli}], as_of: {head_version, generated_at}, max_chars}`, all as the caller may see them (Reader). Sections fill in that order until `max_chars`; cut, capped (15 versions, 20 closed comments) and truncated parts are listed in `omitted` with the MCP call and CLI command that read them. `sql` on live data queries for Editors only. Behind the rollout switch `artifact_knowledge_spaces`: `404 artifact_knowledge_spaces_disabled` while it is off. CLI `agnes artifact knowledge`, MCP `artifact_knowledge`. Audited as `artifact.read`.
- /api/artifacts/{artifact_id}/context — `GET` the one-hop graph `{nodes: [{id, type, title, status, is_center}], edges: [{source, target, kind}]}` over the same authorized relations. `type` is `artifact` or `decision`; a decision node (the artifact's 25 newest) carries `outcome` and `superseded` instead of `status`, and joins by a `decision` edge (artifact to decision) or a `supersedes` edge (newer to older).
- /api/artifacts/{artifact_id}/related — `POST {target}` (artifact id, share id or link) links another artifact as `related`; Editor of this artifact, and the caller must be able to read the target (`404` otherwise). `201 {id, title, status, created}`; `400` for a link to itself.
- /api/artifacts/{artifact_id}/related/{target_id} — `DELETE` removes the related link between the two (`204`; `404 link_not_found`); Editor of `artifact_id`.
- /api/artifacts/{artifact_id}/comments/mentionable — `GET ?q=&thread=` the people matching `q` (1-64 characters) who can read `thread` (or a new thread the caller would start): `{data: [{user_id, email, name}]}`. Browser-only type-ahead for the review page's `@` autocomplete.
- Mentions: `POST …/comments` and `…/replies` accept `mentions` — user ids or emails, at most 20, each an active person who can read the thread, else `422 mention_not_allowed` naming them and nothing is written. The sender is skipped. Threads and replies return `mentions: [{user_id, name}]`. Each mention queues one `artifact-mention-deliver` job (email + live hint, access re-checked at delivery, deduplicated).
- /api/artifacts/{artifact_id}/reads — manage-only (the detail page's *Access analytics*): recent reads, a `{readers, unique_readers, anonymous, total, last_read_at, by_version}` summary, and `readers` — one row per reader with `kind` (`user`/`anonymous`), `name`, `email`, `opens`, `last_read_at` and the `version_number` of their latest open (wave 2 Task 5, spec §3).
- /api/artifacts/{artifact_id}/webhooks — `GET`/`POST` (manage), ≤5 per artifact; `POST` returns the signing secret once. `POST` takes an optional `auth_header: {name, value}` (`Authorization` or `X-<Name>`; added to every delivery and test send, stored encrypted, never returned): rows carry `auth_header_name` and `auth_header_set`; `422 invalid_auth_header`, `409 vault_key_not_configured` / `vault_key_invalid`.
- /api/artifacts/{artifact_id}/webhooks/{webhook_id} — `DELETE` (manage).
- /api/artifacts/{artifact_id}/webhooks/test-url — `POST {url, auth_header?}` (manage; the header is sent with the test and never stored): one signed `kinds: ["test"]` delivery to a URL that is not a webhook yet — the detail page's *Send test* next to the URL field. Same SSRF validation (`400 invalid_content` when refused) and body as a real delivery, signed with a throwaway key; `{status_code, ok, error, duration_ms}` (`200` whatever the receiver answered); `429 quota_exceeded` past `artifacts.limits.max_webhook_tests_per_hour` (default 20) per caller. Audited `artifact.webhook.test_url` (outcome only, never the URL).
- /api/artifacts/{artifact_id}/webhooks/{webhook_id}/test — `POST` (manage): delivers one signed `kinds: ["test"]` notification synchronously through the same SSRF-pinned transport as real deliveries and answers `{status_code, ok, error, duration_ms}` (`200` even when the receiver fails — that is the answer). Never counts toward the failure/auto-disable counter.
- /api/artifacts/{artifact_id}/watches — readers' watches (any READ level). `POST {channel, events?}` routes this artifact into one of the caller's own watch channels (by id or name; `events` ⊆ version|comment, default `["version"]`; one watch per (artifact, channel) → `409 watch_exists`). `GET` lists the caller's OWN watches (`scope: "own"`) — an owner or manager never sees who watches; `GET ?all=true` lists every user's, admin only (`403` otherwise; audited `artifact.watch.list_all`). Restricted (in-sandbox agent) principals may not create or delete a watch (`403 watch_requires_user_credential`).
- /api/artifacts/{artifact_id}/watches/{watch_id} — `DELETE` your own watch (`404` for anyone else's).
- /api/me/super-admins — `GET` → `{mode, super_admins: [{name, email}]}`: who the super admins are, so a person refused with `super_admin_required` knows whom to ask. Only each one's name and email (the addresses in `access.super_admins`, with `name: null` for one that has no account yet, and the active members of the `Super Admin` group), never the membership source. `mode` is `off` with an empty list while super admin mode is off. Any signed-in person with their own session or personal access token; an agent, a service account, or a chat or MCP credential gets `403`. CLI `agnes super-admins`; no MCP tool, since agents are refused.
- /api/me/artifact-watches — `GET` every artifact the caller watches, each with `artifact_title`, `channel_name`, `events` and its last `last_status`/`last_error` (`skipped` when access was revoked or the artifact trashed).
- /api/me/artifact-watch-channels — the caller's reusable delivery channels (≤ `artifacts.limits.max_watch_channels_per_user`, default 20). `POST {name, target_kind: url|agent, url?, agent?, instruction? (≤4000), deliver_to: agnes|telegram|slack, digest_minutes: 0-1440 (default 15), auth_header?: {name, value}}` → `201` (`auth_header` is for `url` channels only and is never returned: rows carry `auth_header_name` and `auth_header_set`); a `url` channel's `secret` is shown once and is the signing key (verify with `HMAC-SHA256(secret, raw body)`, header `x-agnes-signature`); an `agent` channel needs agent profiles on (`409 agent_profiles_disabled`) and an agent the caller may run (own slug/id or a shared agent's id, `404` otherwise), and `deliver_to` must be a surface the caller has linked (`409 surface_unavailable`). `GET` returns `{data, surfaces: {agnes, telegram, slack}, max_channels}`.
- /api/me/artifact-watch-channels/{channel_id} — `PATCH {name?, instruction?, deliver_to?, digest_minutes?, active?, auth_header?}` (`active: true` also clears the failure streak; `auth_header` omitted keeps it, an object replaces it, `null` removes it); `DELETE` removes the channel and every watch using it. `channel_id` may be the channel's name.
- /api/me/artifact-watch-channels/{channel_id}/test — `POST`: a url channel gets one signed `artifacts.changed` POST with `test: true` now (`{ok, status_code, error, duration_ms}`); an agent channel runs the agent once with a test notice (`{ok, job_id, run_id}`) and relays its answer like a real one. Never counts toward auto-disable.
- /api/me/artifact-follows — the caller's follow list. `GET` returns `{follows: [{artifact_id, title, url, source, state, expires_at}], count, limit, skipped}`; `skipped` holds automatic follows refused at the cap (`artifacts.follows.max_per_user`, default 500). Artifacts the caller can no longer read are left out. `POST {artifact}` (id or share id; `404 artifact_not_found` when unreadable) follows by hand and clears an earlier unfollow (`409 follow_limit_reached` at the cap). Every `/api/me/artifact-follows`, `/api/me/artifact-events` and `/api/me/personal-agent/settings` route answers `409 personal_artifact_agent_disabled` while the `personal_artifact_agent` switch is off, `409 personal_artifact_agent_not_available` (`reason: "audience"`) to a person outside the groups set by `personal_agent.include_groups` / `exclude_groups`, and `403 follow_requires_user_credential` to an agent credential, reads included. Audited `artifact.follow.add`. CLI `agnes artifact follow list|add`, MCP `artifact_follow_list` / `artifact_follow_add`.
- /api/me/artifact-follows/{artifact_id} — `DELETE` unfollows (`204`): undelivered events for the artifact are cancelled and automatic following stays off for it until a manual follow. Audited `artifact.follow.remove`. CLI `agnes artifact follow remove`, MCP `artifact_follow_remove`.
- /api/me/artifact-events — `GET ?after=&limit=` (`limit` 1-200, default 50): events on artifacts the caller follows plus mentions and shares addressed to them, after the `after` cursor, as `{events: [{event_id, position, kind, audience, artifact_id, artifact_title, artifact_url, actor_user_id, actor_agent_id, thread_id, comment_id, detail, created_at}], next_after}`. Access is re-checked at read time: the caller's own actions, events on an artifact they can no longer read and comment or mention events on a thread they cannot see are dropped, and `next_after` still advances so a fully filtered page is not read twice. CLI `agnes artifact events`, MCP `artifact_events`.
- /api/me/personal-agent/settings — `GET` the caller's `{auto_follow, digest_local_time, digest_local_time_source, timezone, timezone_source, backfill_state, backfill_done_at, paused, pause_reason}` (`pause_reason` is `user` or `budget`; `digest_local_time` and `timezone` are the effective values and each `*_source` is `personal` or `instance_default`, the live `personal_agent.default_digest_time` / `default_timezone`); `PATCH {auto_follow?, digest_local_time? (HH:MM, null = instance default), timezone? (IANA name, null = instance default), paused?}` (`paused` pauses or resumes the agent's autonomous wakes; a month's budget cap pauses it on its own and `paused: false` does not override that) (`400 invalid_digest_time`, `400 invalid_timezone`). Audited `personal_agent.settings.update`. CLI `agnes artifact follow settings [--pause|--resume]`, MCP `personal_agent_settings`.
- /api/me/personal-agent — `GET` the caller's personal artifact agent: `{provisioned, agent_id, state, pause_reason, checkpoint_position, spend: {period, cap_usd, settled_usd, outstanding_usd, unknown_count, remaining_usd, exhausted}, rules, batches: [{id, state, defer_reason, retry_at, created_at, finished_at, events, dispositions: {messaged|digest|unimportant|inaccessible|unfinished: n}, run_id}], pending_digest_items, missed_reports}` (the latest 10 wakes; `pending_digest_items` are parked items waiting for the next digest). Same gates as the settings route. CLI `agnes personal-agent runs`, MCP `personal_agent_status`.
- /api/me/personal-agent/digests — `GET ?limit=` (1-30, default 7): the caller's latest daily digests as `[{id, local_date, timezone, state (ready|delivered), created_at, delivered_at, items: [{id, event_id, summary, created_at, artifact_id, artifact_title, artifact_url}], skipped: [{event_id, kind, created_at, reported, artifact_id, artifact_title, artifact_url}], unavailable_count}]`. A digest is composed once per local date at the caller's effective `digest_local_time` in their effective `timezone` (the instance defaults until set) without a model call. Access is rechecked on every read: an item, skipped change or comment thread the caller can no longer see is only counted in `unavailable_count`. Same gates as the settings route. CLI `agnes personal-agent digests`, MCP `personal_agent_digests`.
- /api/me/personal-agent/digests/{digest_id} — `GET` one digest (`404 digest_not_found` for another person's or an unknown id). CLI `agnes personal-agent digests ID`, MCP `personal_agent_digests`.
- /api/me/personal-agent/missed — `POST {event_id}` (`201`) reports a change the agent judged unimportant as one the caller wanted to hear about: `{event_id, reported_at, already_reported}`. `404 event_not_found` unless the event is one of the caller's own recorded dispositions; one report per event. Counted in `GET /api/me/personal-agent` as `missed_reports`. Audited `personal_agent.missed.report`. CLI `agnes personal-agent missed EVENT_ID`, MCP `personal_agent_report_missed`.
- /api/me/personal-agent/rules — `GET` the caller's active standing rules and the changes proposed to them `[{id, version, text, source_message_id, created_at, state: active|proposed, action: set|remove, replaces}]`; `POST {text, replaces?}` (`202`) proposes one or a replacement; it takes effect only after `POST /api/me/personal-agent/rules/{rule_id}/confirmation`. The write is refused unless the request is made from the caller's own open human turn in a chat with their personal agent (`403 rules_need_a_chat_turn`, `403 not_your_personal_agent`, `403 human_turn_required`), `400 rules_too_long` past `personal_agent.rules_max_chars`, `400 too_many_pending_rules` at 20 waiting proposals, `404 rule_not_found`; the rule's `source_message_id` is the turn's human message, set by the server. Audited `personal_agent.rule.set` (the text is not recorded). CLI `agnes personal-agent rules` (read), MCP `personal_agent_rules` and `personal_agent_rule_set` (which only proposes).
- /api/me/personal-agent/rules/{rule_id} — `DELETE` (`204`) proposes removing a rule; the proposal appears in `GET` with `action: remove`, with the same chat-turn gate; the rule stays in force until the removal is confirmed. Audited `personal_agent.rule.remove`. MCP `personal_agent_rule_remove` only: no CLI command can carry a chat turn.
- /api/me/personal-agent/rules/{rule_id}/confirmation — `POST` applies a proposed rule or removal and returns the rule item (`404 rule_not_found`, `400 rules_too_long`). Refused (`require_human_credential`) with `403 sandbox_credential_not_allowed` to a credential that carries a chat session and `403 agent_pat_not_allowed` / `restricted_principal_not_allowed` to an agent token or session principal. Audited `personal_agent.rule.confirm`. CLI `agnes personal-agent rules confirm ID`; deliberately no MCP tool.
- /api/me/personal-agent/rules/{rule_id}/rejection — `POST` (`204`) drops a proposed rule or removal, with the same credential gate. Audited `personal_agent.rule.reject`. CLI `agnes personal-agent rules reject ID`; deliberately no MCP tool.
- /api/artifacts/{artifact_id}/data-settings
- /api/artifacts/{artifact_id}/data
- /api/artifacts/{artifact_id}/data/refresh
- /api/artifacts/{artifact_id}/data/{name}/runs — `POST {filters?, time_range?}` or `POST {params}` (read level): run a verified-metric entry with the caller's own filters, or a sql entry that declares `parameters` with the caller's own values (`artifact_reader_parameters` switch, else `404 feature_disabled`; `params` typed as declared, a date `"YYYY-MM-DD"`, `"today"` or `{"days_ago": N}`; `422 invalid_parameter_value` / `parameter_out_of_range` / `parameter_not_allowed` / `unexpected_parameter`, `422 filters_not_allowed`, `422 params_not_allowed`; the result is `unverified` `sql_entry` and echoes the resolved values as `filters.params`; CLI `--param`, MCP `artifact_query(params)`). `filters` is `{dimension: value | [values]}` with typed values (string, number, boolean, `{"date": "YYYY-MM-DD"}`; one type per key, no null, no repeated value, at most 8 keys / 100 values per key / 4 KiB) and `time_range` is `{from, to}` (UTC, half-open) or `{last_days}` within the entry's own range. The entry must opt in (`reader_filters`, `reader_time_range`) and the approved contract and the metric owner's live policy must allow each filter (`403 filter_not_allowed`, `403 time_range_not_allowed`, `422 time_range_outside_entry`, `422 invalid_filters`, `422 not_filterable`). Reader filters intersect the entry's own filters; an empty intersection returns zero rows. `200` with the result when an identical run is cached (or `viewer` mode, which runs inline), `202 {run_key, status: running, result_url}` when queued (`shared`, an `artifacts-filtered-run` job) or already in flight. Reserved against `artifacts.limits.max_filtered_runs_per_hour`, `max_filtered_runs_per_identity_per_hour` and the daily refresh cap before it is enqueued (`429 filtered_runs_quota_exhausted` / `refresh_quota_exhausted`, `429 filtered_cache_full`); a failed run is charged, a cache hit or a waiter is not. Audited `artifact.data.filtered_run`. CLI `agnes artifact query --filter/--from/--to/--param`, MCP `artifact_query(filters, time_range, params)`.
- /api/artifacts/{artifact_id}/data/{name}/runs/{run_key} — `GET` (read level): `202` while the run is in flight, `200 {run_key, status: ready|failed, columns, rows, row_count, truncated, computed_at, expires_at, result_id, filters, error, verification, verification_detail?}`. Only the principal that started the run can read it; an expired run is `404 run_not_found`. Every serve re-checks the approval, the live policy and the identity's table grants; a shared result is `verified` with evidence bound to its effective filters, a `viewer` result stays `unverified` (`viewer_mode`).
- /api/artifacts/{artifact_id}/content — `GET [?version=N&representation=agent|source&offset=&limit=]` (read level): one version's text, paged — Ask Agnes in Artifacts phase 1's read surface. `representation=agent` (default) is the author's own Markdown when there is one, else a Markdown/plain-text conversion — never raw markup to execute; `source` is the retained source verbatim and needs at least Editor (`manage`) access (`403 insufficient_level` otherwise), same bar as the export/source routes. Returns `{artifact_id, title, share_id, url, version, representation, sha256, total_chars, offset, truncated, next_offset, content}` — `title` is the author-written title (untrusted text, the MCP/CLI notice says so) and `url` the reader-host link (`null` without a configured `artifacts.host`), so an agent can cite the document as `[title](url)` instead of the id it was handed (#2983); `limit` default 40000, max 200000. `content` is RAW here (REST callers are programs); `next_offset` is where the next page starts on the original text, `null` on the last page — page with it, never with `offset + len(content)`, because the model-facing surfaces (MCP `artifact_read`, CLI `agnes artifact read` by default) hand the same page over fenced as untrusted content (`<<<UNTRUSTED_ARTIFACT_CONTENT <nonce>>>>` … `<<<END_UNTRUSTED_ARTIFACT_CONTENT <nonce>>>>`, `src/artifacts/agent_access.py::fence_untrusted`) with `untrusted: true` and a `notice`; `sha256`/`total_chars` always describe the original text. Charges the per-artifact-per-client hourly export counter under the caller's id — one unit per (version, representation) per UTC hour, whatever the `offset`, and only once the version is known to exist (a `404` spends nothing). `version` omitted pins the head once; the returned `version` names the version the text came from. `{artifact_id}` may be the internal id or the share id. Besides a grant, a signed-in person may read a `public` artifact they hold the link to, as on the reader host — only when addressed by its CURRENT share id (the internal id opens only what a grant opens, so "Rotate link" cuts link-holders off here too), never while `artifacts.external_access` is `deny`, never a password-protected link, never for an agent or shared-session credential (`app/artifacts/access.py::agent_read_level`).
- /api/artifacts/{artifact_id}/data/{name} — `GET` (read level, or a signed-in person holding a public link, same id-or-share-id rule as `.../content`; such a link-only caller gets data exactly when the reader host would honour their data token — its `reader_level` and the backing account's audience, `403 audience_exceeded`): one published query's current result, as the CALLER would see it — the per-query counterpart of `.../data`. `data_mode == "none"` is `409 data_disabled`; an unknown query `name` is `404 no_such_query`. A `shared` artifact answers only while its backing account's audience still covers the current sharing (`409 audience_exceeded`). A `viewer`-mode query refuses with `409` while the security check holds the version's data (`src/artifacts/code_review.py::hold_error`); otherwise a caller's FIRST read computes their own rows on the spot (as a manual refresh would), subject to the artifact's refresh cadence and daily refresh cap (`409` once the cap is exhausted) — it never answers 404 just for being uncached. `404 no_snapshot` is a known query with genuinely no result after that. Returns `{artifact_id, title, share_id, url, name, mode, columns, rows, row_count, truncated, refreshed_at, description, error, stale_seconds?}` — `title`/`url` as on `.../content` — (the MCP tool adds `untrusted: true` and a `notice`: description, column names and every cell are author-controlled data; the CLI prints that notice on stderr) — `error` carries a failed or entitlement-denied query's message (still `200`, rows emptied), so that state never reads as "ran and found nothing".
- /api/artifacts/{artifact_id}/code-review — `GET [?version=N]` (manage): the security check `viewer`-mode data waits for, for one version (head by default): `{version, state: pending|approved|flagged|needs_admin|error|null, data_released, findings: [{severity, where, trace, why, source: scan|llm}], reviewer (model id, `scan`, or `admin:<id>`), note, policy, requested_at, reviewed_at, automatic (a model is configured and the check is on), author: {user_id, approved, group}}`. `404` for a version that is not live. CLI `agnes artifact code-review`, MCP `artifact_code_review`.
- /api/artifacts/{artifact_id}/code-review/rerun — `POST {version?}` (manage): a fresh check. An Editor may re-run only a failed (`error`), never-run or stuck (`pending` > 15 min) check — `403 code_review_rerun_forbidden` otherwise, `409 code_review_in_progress` while one runs; an admin may re-run any state. Audited `artifact.code_review.rerun`. CLI `agnes artifact code-review --rerun`, MCP `artifact_code_review(rerun=True)`.
- /api/admin/artifacts/usage
- /api/admin/artifacts/summaries — `GET` → `{llm_enabled, locked_by_env, model: {configured, provider, model, endpoint}}` (the model by name only — `endpoint` is an `openai_compat` server's host — never a key); `PUT {llm_enabled}` writes `artifacts.summaries.llm_enabled` to the server-config overlay (live, audited as `instance_config.update` with the diff), `409 field_locked_by_deployment` when `AGNES_ARTIFACTS_SUMMARIES_LLM_ENABLED` pins it. The one editable leaf of the otherwise-locked `artifacts` section; the panel on `/admin/server-config`.
- /api/admin/artifacts/code-review/models — `GET` (admin) → `{provider, default_model, current_model, models: [{id, label}], source: provider|curated}`: the options of the security check's model picker on `/admin/server-config` (`artifacts.code_review.model`). Listed live from the provider where it can list (`anthropic`, `openai_compat`); for `vertex`, or when listing fails, the current Claude models, newest first (`connectors/llm/factory.py::CURRENT_CLAUDE_MODELS`, `source: curated`) — never a 500. `provider`/`default_model` are `null` when no AI provider is configured. `?via=chat` lists what the chat model access (`chat.llm`) can call instead, for the personal agent model picker (`personal_agent.model`). Provider and model names only, never a key.
- /api/admin/artifacts/code-review/test — `POST {model}` (admin; empty = the model in the AI settings) → `{ok, provider, model, latency_ms, reason, detail}`: one tiny structured-output call through the exact client path the security check uses (30 s budget). `reason` is `not_configured` / `setup_failed` / `model_not_found` / `auth` / `quota` / `rate_limited` / `timeout` / `unsupported` / `bad_answer` / `error`, `detail` a plain-language sentence. Always `200`. Audited as `artifact.code_review.model_probe`. The same probe guards `POST /api/admin/server-config`: a changed, non-empty `artifacts.code_review.model` that fails it is refused with `422` and nothing is written (empty and unchanged values are not probed).
- /api/admin/artifacts/{artifact_id}/transfer-ownership
- /api/admin/workflows/reply-mailbox — the IMAP credentials of the mailbox that receives replies to workflow emails, a write-only vault secret (`workflows/reply_mailbox`). `GET` → `{has_value}` (presence only), `PUT {host, port, username, password, folder}` → `204` (`422` incomplete settings, `409 vault_key_not_configured`), `DELETE` → `204`. Super admin writes; `404 feature_disabled` while `workflow_email_send` is off. The value is never returned or audited. CLI `agnes workflow reply-mailbox set|check|clear`; no MCP tool (vault writes are never MCP-exposed).
- /api/admin/artifacts/usage-telemetry/headers — the collector's auth headers for workspace usage telemetry, a write-only vault secret (`artifacts/usage_telemetry_headers`, `k1=v1,k2=v2` like `OTEL_EXPORTER_OTLP_HEADERS`). `GET` → `{has_value}` (presence only), `PUT {value}` → `204` (`400` empty, `422` a key or value that is not a safe HTTP header, `409 vault_key_not_configured`), `DELETE` → `204`. The value is never returned or audited. CLI `agnes admin artifacts telemetry-headers set|clear|status`; no MCP tool (vault writes are never MCP-exposed).
- /api/admin/artifacts/store-credentials — the artifact object store's S3 access key and secret key, a write-only vault secret (rows `artifacts/object_store_access_key` and `artifacts/object_store_secret_key`). `GET` → `{access_key_set, secret_key_set, source}` where `source` is the credential source the store uses now: `vault` (both rows set), `legacy_env` (the legacy `access_key_env`/`secret_key_env` indirection), `default_chain` (no key pair) or `invalid` (only one vault row set, or the vault is unreadable; the store refuses to start a client). `PUT {access_key, secret_key}` → `200` with the same status (`400` either value empty, `409 vault_key_not_configured`), `DELETE` → `204`. The vault pair wins over the environment, and the next store call uses it with no restart. Values are never returned or audited. CLI `agnes admin artifacts store-credentials set|clear|status`; no MCP tool (vault writes are never MCP-exposed).
- /api/admin/observability/otlp-headers — the OTLP trace collector's auth headers, a write-only vault secret (`otlp/headers`, `k1=v1,k2=v2`). The collector itself is `observability.otlp.endpoint` in `/admin/server-config`. `GET` → `{has_value}` (presence only), `PUT {value}` → `204` (`400` empty, `422` no `key=value` pair, or a key or value that is not a safe HTTP header, `409 vault_key_not_configured`), `DELETE` → `204`. Read per export batch, so a change needs no restart. The value is never returned or audited. CLI `agnes admin telemetry otlp-headers set|clear|status`; no MCP tool (vault writes are never MCP-exposed).
- /api/admin/kai/e2b-key — the Kai agent engine's E2B API key, a write-only vault secret (`kai/e2b_api_key`, `e2b_` followed by letters and digits). `GET` → `{has_value, domain}` (presence only; `domain` is the configured E2B domain, `""` when unset), `PUT {value}` → `204` (`400` empty, `422` not shaped like an E2B key, `409 vault_key_not_configured`, `501 requires_postgres_backend` on the DuckDB app-state backend, since the host helper reads the key from a second process that cannot open the DuckDB system DB the app holds), `DELETE` → `204`. The value is never returned or audited. CLI: `agnes admin kai e2b-key status|set|clear` (`set` reads the key from a hidden prompt or one line of stdin, never argv; `status` prints Set/Not set and the domain). The in-container CLI `python -m scripts.kai_e2b_key get|set` reads and writes the same row for the host helper; no MCP tool (vault writes are never MCP-exposed).
- /api/admin/kai/e2b-domain — the Kai agent engine's E2B domain (`E2B_DOMAIN`), a non-secret overlay leaf `kai.e2b_domain`. `PUT {domain}` → `204`; the domain must be one of the two E2B endpoints, `e2b.dev` or `e2b-juliett.dev` (`422` otherwise, since the engine sends the key to that host); `""` clears, leaving the deployment's `E2B_DOMAIN` or else E2B's default `e2b.dev`. Audited as `instance_config.update`. `501 requires_postgres_backend` on the DuckDB app-state backend, like the key, since `apply` must read the vault key and cannot there. CLI: `agnes admin kai e2b-domain set <domain>` (`""` or `--clear` clears); no MCP tool. The in-container CLI `python -m scripts.kai_e2b_key domain` prints it for the host helper, which writes `E2B_DOMAIN` into the engine env on boot and `apply`.
- /api/admin/observability/otlp-test — `POST`: sends one synthetic span (`agnes.otlp.connection_test`, attribute `agnes.test=true`) to `observability.otlp.endpoint` + `/v1/traces` with the `otlp/headers` vault row, once, through the same egress guard as the exporter, and answers `200 {ok, status_code, error, duration_ms, endpoint_host}` whether or not the collector took it. `error` is a status code, an egress-guard reason or an exception class, never a message that could quote a header. Nothing is sent when no collector is configured in the instance or the headers row is unreadable. `20/hour` per client address (`429`). Audited without the headers. CLI `agnes admin telemetry otlp-test` (exit 1 when not `ok`); no MCP tool.
- /api/admin/observability/otlp-status — `GET` → `{source, endpoint_host, endpoint_refused, endpoint_pinned, headers_set, headers_valid, content_export}`: `source` is `instance` while `observability.otlp.endpoint` names a collector export may send to, else `null`; its host only, whether the endpoint is set but refused or unreadable, whether the deployment pins it with `AGNES_CONFIG_ENDPOINT_LOCKS` (which admits a private network address), whether the headers row exists and parses, and the effective `observability.content_export` policy (`mode`, `requested_mode`, `placement`, `approved_by`, `approved_at`, `basis_recorded`, `workloads`, `warnings` — the basis text itself is never returned). Read-only: the policy changes only in `instance.yaml`. CLI `agnes admin telemetry otlp-status`; no MCP tool.
- /api/admin/artifacts/store-probe — `POST` (no body): tests the artifact object store now, write access included — lists the bucket, then puts one small object under `_probe/`, reads it back and deletes it — and answers `ArtifactStoreStatus` `{ok, backend, endpoint, bucket, credential_source, error, error_class, latency_ms, checked_at, write_checked}` (`200` whatever the store said; `error` is one of `auth`, `not_found`, `timeout`, `unreachable`, `misconfigured`, `unknown`, never the provider's text). A read-only key passes the cached health check (which never writes) and fails here with `auth`. CLI `agnes admin artifacts store-probe` (exit `1` when the store fails); no MCP tool.
- /api/admin/artifacts/usage-telemetry/test — `POST` (no body): sends one synthetic OTLP record (`event.name=agnes.artifacts.usage_telemetry.test`) to `artifacts.usage_telemetry.endpoint` through the webhook SSRF guard and answers `{status_code, ok, error, duration_ms}` (`200` whatever the collector said). Works while `enabled` is still off. A passing test clears the recorded error and resumes paused delivery. 20 per admin per hour (`429`). CLI `agnes admin artifacts telemetry-test`.
- /api/admin/artifacts/usage-telemetry/status — `GET` → `{enabled, endpoint_host, headers_set, backlog, oldest_pending_at, last_success_at, last_error, paused}` (the endpoint's host only, never the full URL). CLI `agnes admin artifacts telemetry-status`.
- /api/admin/artifacts/{artifact_id}/code-review — `POST {decision: approve|revoke, reason (1-1000 chars), version?}` (admin): "approve anyway" releases one version's viewer data despite its check (the only release when no model is configured or `artifacts.code_review.enabled` is off); `revoke` holds it again (`needs_admin`). Bound to the version's content; the reason is stored on the version, the audit row `artifact.code_review.override` carries its length only. Does not override the approved-author rule. CLI `agnes admin artifacts code-review --approve|--revoke --reason`, MCP `admin_artifacts_code_review`.
- /api/admin/artifacts/gc — enqueue the three GC job kinds (`artifacts-blob-delete`, `artifacts-reserved-expire`, `artifacts-reconcile` — `src/artifacts/gc.py`). Self-gates on `artifacts.enabled`. Also run daily by the scheduler (`services/scheduler/__main__.py`'s `artifacts-gc` tuple).

**Gates** (spec §7 — `app.artifacts.access`). `GET`/`POST
/api/artifacts` need only a signed-in caller (an `AgentPrincipal` may
publish; it resolves to its owner). Every `/{artifact_id}...` route
depends on `require_artifact_level(level)`: owner/Admin short-circuit,
then the strongest of a `artifact_grants` row (`contribute` = Commenter,
`manage` = Editor) or a plain `resource_grants` read grant (Reader) /
`instance_audience=everyone`. An
artifact the caller cannot see at all answers `404
artifact_not_found`, **never** `403` — the same existence non-leak
`app/api/sharing.py` uses. `visibility`/`password`/`rotate-link`/`purge`
need `owner`; settings/trash/restore/head need `manage`; publishing a
version needs `manage` (the service refuses anyone else, pointing them at a
document comment); comments need `read` plus the service's own
`may_comment` check (`comments_open`) and `may_see_all_comments`
(`comments_visible`). `/api/admin/artifacts/*` is `require_admin`.

**Body models.** `POST /api/artifacts` and `POST …/versions` take
`{title?, html?, markdown?, markdown_source?, ...}` — exactly one of
`html`/`markdown` (400 `invalid_content` otherwise); `markdown_source` is
retained alongside an HTML publish so `/export/markdown` on the reader host
can return the author's own source instead of a converted one.
`base_version` is **required** on `POST …/versions` (the version the
edit was made against). `queries` on `POST …/versions`: omitted or `null`
keeps the base version's bundle (carried forward unchanged, re-serialized
canonically); `[]` removes it; a list replaces it — the same rule as
`agnes artifact update` and MCP `artifact_update`. `design_system` on
`POST …/versions`: omitted keeps the base version's design system (not the
head's), `null` removes it (the document is unchanged), a
`<id-or-slug>@<n>` value replaces it; every accepted reference is stored as
`ds_<id>@<n>`. MCP spells the removal `clear_design_system=true` and the CLI
`--no-design-system`. While `artifact_web_editor` is on, a Markdown body whose header
has `agnes.design_system: ds_<id>@<n>` (or `null`) is the design system change and styles the page;
a request that names a different one is `409 design_system_conflict`, a header the server cannot read
that names the key is `422 design_system_invalid` ([`artifacts.md`](artifacts.md#the-design-system-in-the-header)). An inherited design system whose system or version no
longer exists — or a legacy slug reference the 0188 backfill could not prove
— refuses the publish with `409 design_system_unavailable`; nothing is
substituted. The artifact's `design_system_ref` always mirrors the version
readers are served (HEAD), including while HEAD is pinned. `content_system`
follows the same contract (`agnes/<slug>@<n>` or `<store item id>@<version>`,
stored with its digest; MCP `clear_content_system=true`, CLI
`--no-content-system`); an inherited one whose digest changed or that is gone
refuses with `409 content_system_unavailable`, and an unknown or unauthorised
ref is `422 content_system_invalid` — see
[`artifacts.md` → Content systems](artifacts.md#content-systems).
`writing_style` is a second, independent slot with the same contract (MCP
`writing_style` / `clear_writing_style`, CLI `--writing-style` /
`--no-writing-style`, stored as `writing_style_ref` + `writing_style_digest`,
`409 writing_style_unavailable`, `422 writing_style_invalid`). The kind is
enforced both ways: `content_system` takes only a document type and
`writing_style` only a writing style, and a wrong-kind ref is a `422` whose
`hint` names the right field. The reader-host `/meta` carries `writing_style`
beside `content_system`.
`require_head`
(default `true`; `agnes artifact update --require-head/--no-require-head`,
on by default, and MCP `artifact_update(require_head=True)`) refuses the
publish with `409 base_not_head` when `base_version` is no longer the
latest live version (not the pinned head), so an edit built on an earlier
read never overwrites a publish that landed meanwhile; `require_head:
false` publishes from an older base on purpose. Every response that returns an
artifact carries `url`/`raw_url`/`meta_url`/`versions_url`/`review_url`
built from `artifacts.host` — callers never compose reader URLs by hand;
they are omitted (`{}`) when the host is unset. `PATCH
/api/artifacts/{id}` takes `comments_open` / `comments_visible` / `form_responses`
(booleans; `form_responses` lets the document ask readers to send answers,
stored as comments with `origin=form`) alongside title, status, reader menu and readership. Sharing levels in
`PUT /api/sharing/artifact/{id}` accept the role names `reader` /
`commenter` / `editor` as aliases of `read` / `contribute` / `manage`.

**Live data** (wave 2 Task 4, spec §2.1/§2.3/§6). `GET`/`PUT
…/data-settings` (manage) read/write `data_mode` (`none`/`shared`/`viewer`),
`data_identity_user_id`, `refresh_min_interval_s`, `remote_allowed` and
`public_snapshot_allowed`; switching to `shared` (or widening the artifact's
sharing while already `shared`) needs the backing account's
`artifact_audience` to cover every group the artifact is shared with —
`409 audience_exceeded` otherwise (`app.artifacts.access.audience_ok`, also
enforced from the sharing side by `PUT /api/sharing/artifact/{id}`).
Every settings write bumps `share_generation`, invalidating any data token
already issued. `GET …/data` (read) returns the manifest plus the current
`shared`-mode snapshots — the main-origin, script-facing counterpart to the
reader host's `GET /_pub/p/{share_id}/data`. `POST …/data/refresh` (manage)
enqueues the `artifacts-refresh` worker job (deduplicated per artifact) and
returns `{"job_id"}` immediately; the job itself runs
`LiveDataService.refresh_shared` under the artifact's data identity, fenced
so a superseded run writes nothing.

**Errors.** `ArtifactError` (`src/artifacts/errors.py`) is the one
translation every surface (REST, reader host, CLI, MCP) shares:
`not_found` 404, `finalized` 409, `retention_full` 409, `stale_head` 409,
`quota_exceeded` 429, `too_large` 413, `anchor_not_found` 422,
`invalid_state` 409, `external_access_denied` 403, `password_required` 401,
`password_wrong` 403, `design_system_invalid` 422,
`design_system_unavailable` 409, `design_system_conflict` 409, `content_system_invalid` 422,
`content_system_unavailable` 409, `writing_style_invalid` 422,
`writing_style_unavailable` 409, `invalid_content` 400,
`build_failed` 422, `base_not_head` 409 (`POST …/versions` with
`require_head` left at its default `true` and a `base_version` that is no longer the latest;
the body's `head_version` names the current head), `storage_failed` 503,
`storage_unavailable` 503 (the object store cannot be reached or read right
now; nothing changed),
`queries_unavailable` 503 (a
version published without `queries` inherits its base version's bundle,
and that bundle could not be read from the object store — retry, or send
one), `insufficient_level` 403 (`super_admin_required` 403 instead when a route's level
check refuses a Content admin, because super admin mode withholds the admin
level on someone else's artifact), `mention_not_allowed` 422. An
unconfigured object store on an otherwise-Postgres instance answers a clean
`503 storage_unavailable` rather than crashing. The startup guard refuses
`artifacts.enabled: true` with an unusable store configuration, but it
validates a local store root without creating it, so a root the process
cannot create reaches this 503 at request time.

**Live data on the reader host** (wave 2, spec §2.3). An artifact whose
`data_mode` is `shared` or `viewer` serves six extra routes on the reader
host, all of them for **signed-in readers only**:

- `GET /p/{share_id}/data` — the manifest: `mode`, `queries` (each with
  `refreshed_at`, `stale_seconds`, `row_count`, `truncated`, `last_error`),
  `generation`, `refresh_min_interval_s`, `can_refresh`, `next_allowed_at`.
- `GET /p/{share_id}/data/{name}` — one query's result (`columns`, `rows`,
  `refreshed_at`, `stale_seconds`, `truncated`, `generation`). In `viewer`
  mode a query not yet run for this reader answers `409 refresh_required`.
- `POST /p/{share_id}/data/refresh` — `shared`: `202 {job_id, generation,
  next_allowed_at, max_wait_s}` (`max_wait_s`: how long the job may run —
  the worker's ceiling for one refresh) after enqueueing one deduplicated `artifacts-refresh`
  worker job under the artifact's backing account, or `200` with the last
  result when the call is inside the author's cadence; `viewer`: `200` with
  the rows, computed as the caller.
- `POST /p/{share_id}/data/auto-refresh` — `shared`: `202 {enqueued, job_id,
  generation, max_wait_s}` after queueing a refresh of only the verified-metric
  entries whose metric allows refresh on open and whose snapshot is due, or
  `200 {enqueued: false}` when none is. Each manifest query carries
  `auto_refresh_due`.
- `POST /p/{share_id}/data/{name}/runs` — run a verified-metric entry with the reader's filters, body `{filters?, time_range?}`; `200` with the result when cached (or `viewer` mode), `202 {run_key, status, result_url}` when queued or already in flight. `GET /p/{share_id}/data/{name}/runs/{run_key}` — that run's state and, when ready, its rows and verification projection. Same rules as `POST /api/artifacts/{id}/data/{name}/runs`; a view-as session on a `shared` report is refused.
- `GET /p/{share_id}/data/jobs/{job_id}` — that job's status (this
  artifact's jobs only).
- `GET /p/{share_id}/numbers[?result=<result_id>]` — the trusted inspection page for verified
  numbers (with `result`, one filtered run instead of the published snapshots) (HTML written by Agnes, no author content). Needs a signed-in reader
  session; the data token is not accepted (`403 sign_in_required`). Lists per
  query the verification status, the metric, approver, data-as-of, expiry and
  result id, a bounded sample of values, and the compiled SQL and tables read
  only for a reader who may read every one of those tables.
- `GET /p/{share_id}/actions/{action_id}[?r.<alias>=<result_id>]` — redirects (`303`) to
  `<main origin>/artifacts/{artifact_id}/actions/{action_id}`, the trusted action page, carrying
  only well-formed `r.<alias>` result ids. `404` while the `report_actions` switch is off.
- `POST /p/{share_id}/data/token` — trade a still-valid data token for a
  fresh one: `200 {token, expires_in}`. Every check a data call makes is
  re-run, plus the password gate; the new token keeps the same binding.
  An expired token is refused (`403 invalid_data_token`), never renewed.

Authentication is a **data token**, never a cookie: HS256, `typ="artdata"`,
15 minutes, claims `{art, ver, qh, sub, gen, exp}`, minted per document
response and carried on the injected `<script src="/_static/agnes-artifact.js"
data-token=… data-share=…>` tag, sent back as `Authorization: Bearer`. Every
call re-resolves the artifact and refuses a token whose `art` names another
artifact, whose `gen` predates a sharing change, or whose reader has lost
access (`403 invalid_data_token` / `404`); an anonymous reader gets
no token at all and every data route answers `403 sign_in_required`. A
`shared` artifact shared with a group outside its backing account's
`artifact_audience` answers `403 audience_exceeded`. Content documents'
CSP `connect-src` is the reader host origin (was `'none'`), which is the
only network the document has. The helper exposes `Agnes.data(name)`,
`Agnes.refresh()`, `Agnes.freshness()`, `Agnes.onData(fn)`,
`Agnes.live(seconds)` and `Agnes.bind(el, name, key?)` (marks an element
with `data-agnes-query` / `data-agnes-key` for the docked artifact's Pick
and Region selections); the reader menu shows "Data as of …", the last error,
truncation and a Refresh control in Agnes's own chrome.

**Postgres-only** (A3 ratchet): every route resolves `artifacts_repo()`
(or `design_systems_repo()`) before doing anything else, so a DuckDB-backed
instance answers `501 requires_postgres_backend` before the request body is
even parsed.

**CLI** (`cli/commands/artifact.py`, plan Task 9/7) — one subcommand per
route above: `agnes artifact create|update|propose|promote|reject|head|
list|show|versions|diff|comments|comment|resolve|share|visibility|
password|rotate-link|trash|restore|purge|invite|invitation-update|
invitations|revoke-invite|data|data-settings|reads|webhook`. `create`/
`update`/`propose` take `--html FILE | --markdown FILE` (+
`--markdown-source FILE`, `--queries FILE.json` for the live-data bundle)
and print the reader `url` on success; `purge` needs `--yes`; `password`
prompts hidden; `share` reads the current `/api/sharing/artifact/{id}`
state and reapplies it with the one group added/removed (`--group ID
--level read|contribute|manage` or `--remove ID`); `invite` defaults to
`--propose` (pass `--no-propose` for a comment-only guest),
`invitation-update ID INVITATION_ID --may-propose/--no-may-propose` flips
it later; `data ID [--refresh]` reads the live-data manifest (optionally
enqueuing a refresh first); `data-settings ID [--mode …] [--identity …]
[--cadence N] [--remote/--no-remote]` reads with no flags, writes
otherwise; `reads ID` is the readership summary; `webhook add|list|
remove|test` manages change webhooks (`test` sends one delivery now). `agnes admin artifacts audience
ACCOUNT --groups a,b|--clear` (`cli/commands/admin_artifacts.py`) sets or
clears a service account's live-data audience. MCP foundation tools:
`artifact_create|update|propose|promote|get|list|versions|diff|comments|
comment|share|data|refresh|data_settings|reads|webhook_add|webhook_test`,
`design_system_list|get`, `admin_artifacts_gc|audience` — `artifact_
create`/`update`/`propose` also accept `queries`. See the built-in `artifact-live-data` skill for
how to author `queries.json` and read it back in the document.

**Readership and change webhooks** (wave 2 Task 5, spec §3) — off by
default. `readership_enabled` is a settings field (`PATCH /api/artifacts/
{id}`, manage), disclosed to readers via the reader menu's About row
("Reads are recorded") when on. Once on, the reader host records at most
one read per reader per artifact per 15 minutes on `GET /p/{share_id}`,
`/raw`, `/v/{number}`, `/review` and `/review/frame` — a signed-in reader by
`user_id`, a guest by `guest_id`, a public-link visitor with neither as
`anonymous: true` (a count, never a person). `GET …/reads` (manage) returns
`{summary: {readers, anonymous, last_read_at, by_version}, recent: [...]}`.
With the rollout switch `open_counts` on, the reader host records the read of every
artifact whatever `readership_enabled` says, marking each row `named` when readership
was on; `summary` counts every read, `recent` and the per-reader table list only named
ones, the read webhook fires only for named ones, and `GET /api/artifacts` returns
`opens_total` / `opens_unique` for every listed artifact to every caller. Independently
of any switch, a signed-in reader's open writes the audit row `artifact.view` (who,
when, client IP, version and route), at most once per person and artifact per 15
minutes per server process; anonymous and view-as opens write none.

A change webhook (`GET`/`POST`/`DELETE …/webhooks[/{id}]`, manage, ≤5 per
artifact) fires on a subset of `read`/`version`/`comment`/`expiry`
events — a version submitted or promoted, a comment or reply, a recorded
read, or the scheduled expiry reminder (`kinds: ["expiry.expiring"|"expiry.expired"]`
plus `expires_at` and `expiry_revision`). `POST` validates the URL through the same
resolve-and-pin SSRF guard agent webhooks use
(`app.chat.webhook_delivery.validate_and_resolve` — `https` only, every
resolved address must be public) and returns the signing **secret once** —
the secret IS the HMAC key; it is stored (`signing_key`, to sign with) and
never returned again. Delivery
(`artifact-webhook-deliver` job kind, `app/worker/kinds.py`) POSTs
`{event: "artifact.changed", artifact_id, url, kinds: [kind], ts,
event_id}` with an `x-agnes-signature: sha256=<hex HMAC-SHA256(secret, raw
body)>` header; a receiver recomputes it over the raw request body with the
secret it was shown and compares in constant time. A webhook is deactivated
after `agent_api.webhook_max_failures` (default 5, shared knob with agent
webhooks) consecutive delivery failures; the owner's own `DELETE` is the
only way to remove the row.

### `/api/admin/product-events` — Product events

Every instance records what people and agents do (metadata only, never content) in its own `product_events` table and, once an admin turns reporting on, sends it in JSON batches to one HTTPS receiver. Postgres-only: on an instance still on the DuckDB app-state backend every route below answers the typed `501 requires_postgres_backend`. Admin routes (`app/api/admin_product_events.py`) are `require_admin`; the reporting route for the local MCP bridge is `app/api/me_product_events.py`. Reporting is the `product_events` switch plus the `product_events` section of `/admin/server-config`; the two credentials are the vault rows set below.

- /api/admin/product-events/status — `GET` → `{enabled, endpoint_host, auth_header_set, endpoint_secret_set, instance, crm_account_id, queued, oldest_pending_at, last_flush_at, last_success_at, last_error, paused, rejected, delivery, reason, counts_24h}` (the receiver's host only, never the URL, which can carry a secret path segment; `counts_24h` is the events recorded in the last 24 hours by event name). `delivery` is `ok`, or `stalled` with `reason` `no_worker` (the oldest pending event is older than twice `flush_interval_s` and no flush ran since it was queued: no worker runs the light lane), `instance_slug_missing` (no `instance_slug` and no public URL configured, so nothing is sent) or `disabled` (reporting is off and events are queued). Audited `product_events.status.read`. CLI `agnes admin product-events status`.
- /api/admin/product-events/send-test — `POST` (no body): posts one synthetic `product.test` event (`actor_kind=system`, no person) to the endpoint through the webhook SSRF guard and answers `{status_code, ok, error, duration_ms}` (`200` whatever the receiver said). Works while reporting is off and never touches the outbox. A passing test clears the recorded error and resumes a paused flush. 20 per admin per hour (`429`). Audited `product_events.test`. CLI `agnes admin product-events send-test`.
- /api/admin/product-events/export — `GET ?since=&until=&format=ndjson|csv` streams the events whose `occurred_at` falls in `[since, until)` (ISO 8601; `since` defaults to 30 days ago, `until` to now) in the wire columns, one JSON object per line or CSV with `attrs` JSON-encoded. `include_person` is applied exactly as for delivery. Audited `product_events.export`. CLI `agnes admin product-events export`.
- /api/admin/product-events/backfill — `POST ?since=&until=` → `202 {job_id}`: queues the `product-events-backfill` job, which rebuilds events from existing history with the same deterministic ids, so a re-run adds nothing. Only history from before reporting first went live is rebuilt: `until` defaults to that moment and may only lower it (`422 until_after_live_since`), and `422 not_live_yet` until reporting has been on once. `409 backfill_running` while one is queued or running. Audited `product_events.backfill`. CLI `agnes admin product-events backfill`.
- /api/admin/product-events/auth-header — the receiver's auth header, one `Name: value` line, a write-only vault secret (`product_events/auth_header`). `GET` → `{has_value}` (presence only), `PUT {value}` → `204` (`400` empty, `422 invalid_header_line` for anything but a safe single header line, `409 vault_key_not_configured`), `DELETE` → `204`. A `PUT` resumes a paused flush. The value is never returned or audited (`product_events.auth_header.read|set|clear`). CLI `agnes admin product-events auth-header set|clear|status`; no MCP tool (vault writes are never MCP-exposed).
- /api/admin/product-events/endpoint-secret — the secret appended to the endpoint as its last path segment, for receivers whose URL carries the credential, a write-only vault secret (`product_events/endpoint_secret`). `GET` → `{has_value}`, `PUT {value}` → `204` (`400` empty, `422 invalid_path_segment` unless the value is one URL path segment of letters, digits and `._~-`, up to 128 characters, `409 vault_key_not_configured`), `DELETE` → `204`. A `PUT` resumes a paused flush. Never returned or audited (`product_events.endpoint_secret.read|set|clear`). CLI `agnes admin product-events endpoint-secret set|clear|status`; no MCP tool.
- /api/me/product-events — `POST {event: "tool.called", tool_name, ok?, error_type?, duration_ms?, client_name?, client_version?}` → `204` (signed-in user or PAT; no admin right): the local MCP bridge reports one tool call it served itself, which the server cannot see. The server stamps the time and the person and fixes the client kind to `mcp`; `occurred_at` and any other field are ignored. `tool_name` must be a tool the MCP server serves or one of the bridge's own, else `422 unknown_tool`; an `error_type` outside `tool_error|timeout|cancelled|transport_error|other` becomes `other`; `duration_ms` is capped at one hour; `client_name` and `client_version` are normalised, and a known name is kept for the caller's credential so later server-observed calls carry it. A client-reported call never counts toward an active person. While the `product_events` switch is off the route answers `204` and records nothing. 2000 per user per hour (`429 quota_exceeded`). No audit row per call. No CLI command and no MCP tool: it is the bridge's own channel.

### `/api/admin/ops-export` — Ops export

Once a day an instance computes the operating aggregates behind the `agnes_ops_*` views (and, unless `ops_export.include_recent` is off, the most recent rows with opaque ids) and writes them to one Keboola Storage bucket, every row tagged with the instance's name. Postgres-only: on an instance still on the DuckDB app-state backend every route below answers the typed `501 requires_postgres_backend`. Admin routes (`app/api/admin_ops_export.py`) are `require_admin`. The export is the `ops_export` switch plus the `ops_export` section of `/admin/server-config`; the Storage token is the vault row `ops_export/token`, set below.

- /api/admin/ops-export/status — `GET` → `{enabled, state, provisioned_at, endpoint_host, bucket, instance, token_set, include_recent, interval_hours, window_days, last_attempt_at, last_success_at, last_error_class, consecutive_failures, paused, next_due_at, tables}`. `state` is `disabled`, `not_configured`, `pending`, `ok`, `failing` or `paused` (five failed runs in a row; one probe every 12 hours continues). `tables` maps each table to `{status: ok|failed|missing|skipped, last_success_at, rows, step, error_class, http_status}`; the host only, never the token or a URL path. Audited `ops_export.status.read`. CLI `agnes admin ops-export status`.
- /api/admin/ops-export/runs — `POST ?days=` (1 to 90) → `202 {job_id}`: queues the `ops-export` job ignoring the schedule; `days` widens the window re-sent for the daily tables. Audited `ops_export.run_requested`. CLI `agnes admin ops-export run`.
- /api/admin/ops-export/setup — `POST {endpoint, bucket, instance_slug, token, interval_hours?}` → `{enabled_by_provision, job_id, status}`: the by-hand twin of the operator's provisioning call, usable once: an instance that is already provisioned answers `409 already_provisioned`, because the destination is then changed only by the operator's provisioning call (`ops_export.endpoint`, `bucket` and `instance_slug` patches through `POST /api/admin/server-config` answer `409 ops_export_destination_locked`, and the export refuses to run, logging `ops_export_push_failed` with `reason=slug_mismatch`, when the overlay's `instance_slug` no longer equals the one recorded at provisioning). `endpoint` must be `https://connection.<stack>` on a `keboola.com` or `keboola.cloud` host (`422 endpoint_refused`), `bucket` looks like `in.c-<name>` (`422 invalid_bucket`), `instance_slug` is lower-case letters, digits and hyphens (`422 invalid_instance_slug`). Writes the three settings and the vault token, marks the instance provisioned, queues the first run, and sets `ops_export.enabled: true` only when the instance never stated a value: an explicit `false` answers `409 opted_out` and nothing is written. `409 vault_key_not_configured` when the vault has no key. The token is never returned or audited. Audited `ops_export.setup`. CLI `agnes admin ops-export setup`.
- /api/admin/ops-export/token — the Storage token, a write-only vault secret (`ops_export/token`). `GET` → `{has_value}` (presence only), `PUT {value}` → `204` (`400` empty, `409 vault_key_not_configured`), `DELETE` → `204` and writes `ops_export.enabled: false`, the durable opt-out that no provisioning overwrites. Never returned or audited (`ops_export.token.read|set|clear`). CLI `agnes admin ops-export token set|clear|status`; no MCP tool (vault writes are never MCP-exposed).
- /auth/ops-export/provision — `POST {endpoint, bucket, instance_slug, token, interval_hours?}` with the header `X-Bootstrap-Token: <the instance's AGNES_BOOTSTRAP_TOKEN>` (at least 32 characters, compared in constant time; 3 per minute) → `200 {enabled_by_provision, job_id, status}`, the same body and effect as `/setup`. No account, session or PAT is created. Gates in order: `501 requires_postgres_backend`, `403 forbidden` (missing, short or wrong bootstrap token), `422 endpoint_refused|invalid_bucket|invalid_instance_slug`, `409 opted_out`, `409 vault_key_not_configured`. A repeated call re-provisions (rotation, or re-pointing the destination) and returns the current status. The opt-out check, the vault write and the overlay write happen under the overlay write lock, so a concurrent admin save of `enabled: false` is never lost and a refused call changes nothing. Concurrent runs are refused by a durable claim on the state row (`running`), renewed before every Storage step; a run that loses it aborts with `claim_lost`, and one that finds the switch off or the token cleared before a table stops with `ops_export_disabled`. Audited `ops_export.provisioned`.

### `/api/artifact-starters` — Artifact starters

What a new artifact begins from. `GET /api/artifact-starters/{kind}` (any
signed-in person; the only kind is `report`) returns `{kind, design_system,
content_system, notes, skeleton_html, skeleton_markdown, queries}`: the
recommended design system and document type the caller can use, a skeleton with
no queries, and a note for each recommendation that was not available.
`POST /api/artifacts` with `"starter": "report"` creates from it; explicit
fields win.

- /api/artifact-starters/{kind}

### `/api/design-systems` — Design systems (spec §12)

Versioned design-token bundles (DTCG tokens, role aliases, a small
component library, chart/diagram library choice, Google Fonts allowlist)
artifacts can render against. Catalogue readable by every signed-in
user; mutations need the owner or an Admin (403 `insufficient_level`
otherwise — existence itself is not secret here, unlike an artifact).

- /api/design-systems
- /api/design-systems/resolve
- /api/design-systems/{ref}
- /api/design-systems/{ref}/versions
- /api/design-systems/{ref}/fork
- /api/design-systems/{ref}/versions/{number}
- /api/admin/design-systems/import-examples
- /api/admin/design-systems/examples

`GET /api/design-systems` takes `q` (a case-insensitive match on name or slug). `GET /api/design-systems/resolve?ref=ds_<id>@<n>` (the web editor's picker) returns the pinned version's name, the head version and the bundled font families a Markdown page takes from it (`page_fonts`), or `404 design_system_invalid`.

`{ref}` resolves an id (`ds_...`) OR the owner-chosen slug. `POST
/api/design-systems` registers the metadata row only (`{slug, name,
description?}`); `POST .../versions` validates and stores a bundle
(`src.artifacts.designs.validate_bundle`) — a component's `html`/`css`
containing `<script>`, an `on*=` handler, `javascript:`, `<iframe>`,
`<object>` or a CSS `expression()` is refused with `422
component_executable`, everything else that fails validation is `422
invalid_bundle` with a `findings` array of JSON Pointers. `POST
.../{ref}/fork` copies the source's head bundle into a new, independent
design system (`forked_from: {slug, version}` recorded, immutable).
Limits (`artifacts.design_systems.*` in `instance.yaml`) cap bytes,
versions, tokens and font hosts per spec §17; exceeding `max_per_owner` or
`max_versions` answers `429 quota_exceeded` / `409 retention_full`.

`POST /api/admin/design-systems/import-examples` (Admin) is the one-shot
that seeds an instance with the starter systems shipped under
`docs/examples/design-systems/*.json` — each becomes a design system owned
by the importing admin with its bundle as version 1. Idempotent by slug:
the response is `{imported, skipped, upgraded, conflicts}`. A slug already on
the current starter is `skipped`; one whose head is an earlier, unchanged
shipped starter (digest listed in
`src/artifacts/design_system_shipped_digests.json`) gets the current starter
as a new version (`upgraded`); any other existing slug is a `conflict` and is
never touched, so re-running it after a new starter file lands imports only
that one. It is *Add examples › Add the starter design systems* on the Artifacts
page's Systems tab (`/artifacts?view=systems`), `agnes
design-system import-examples` and the MCP tool `design_system_import_examples`.

**Postgres-only** (A3 ratchet), same posture as `/api/artifacts` above.

### `/api/content-systems` — Content systems

Read and check content systems — versioned guides to a document's structure
and wording ([`artifacts.md` → Content systems](artifacts.md#content-systems)).
Any signed-in user; Store content systems are listed and resolved only when
the caller may use that exact version (a restricted agent resolves as its
owner). Requires Artifacts to be enabled and the Postgres app-state backend
(typed `501` on DuckDB).

- /api/content-systems
- /api/content-systems/{ref}
- /api/content-systems/check
- /api/admin/content-systems/import-examples

`GET /api/content-systems?limit=&offset=` returns `{content_systems: [{ref,
kind, title, purpose, when_to_use, publisher, provenance, digest,
sections}]}`. `GET /api/content-systems/{ref}` adds `payload`, `brief` (fenced
as untrusted content unless `raw=true`) and `notice`; `404
content_system_not_found`, `422 content_system_invalid`. `POST
/api/content-systems/check` takes `{content_system, markdown, variant?,
has_earlier_version?, language?}` (ISO 639-1; used when the ref is a writing style, which runs the style check instead of the structure check) and returns `{content_system, digest,
checker_version, draft_sha256, source: "markdown", note, status: checked |
partial, findings, truncated, checklist}`; a draft over 200,000 characters is
`413 content_system_too_large`. A style result adds `segmenter_version`,
`effective_language` and `skipped_checks`, and its findings carry `kind`,
`observed`, `limit` and `suggestion`. Nothing about the draft is stored.

`POST /api/admin/content-systems/import-examples` (Admin) publishes the worked
examples Agnes ships (one per document type, plus the writing-style showcase)
as artifacts owned by the calling admin, `visibility=instance`,
`instance_audience=everyone`, each document type pinned to the starter version
its example was written for. Identity lives in the Postgres-only
`content_system_example_imports` table, never in keywords or titles. Imports
are serialised. The response is `{imported, updated, skipped, conflicts}`: an
example whose artifact still has the imported version as head is `skipped`, or
`updated` with a new version when the shipped content changed; an artifact with
any later version (by anyone), or one that is trashed or final, is a `conflict`
and untouched; an artifact that no longer exists is imported again. Audit:
`artifact.create` / `artifact.version.submit` per artifact plus
`content_system.import_examples`.

**CLI** `agnes content-system list | show REF [--raw] | check REF --markdown
FILE [--variant V] [--earlier-version/--no-earlier-version] [--language L] | publish
--payload FILE [--private] | update ID --payload FILE | import-examples`.
**MCP** `content_system_list`, `content_system_get`, `content_system_check`
(read-only) and `content_system_import_examples` (admin only); publishing has no
MCP tool.

**CLI** (`cli/commands/design_system.py`, plan Task 9): `agnes design-system
list [--mine] | show REF | register FILE.json | version REF FILE.json |
fork REF --slug S --name N | delete REF [--version N] --yes | update REF
[--name] [--description]`. `register`/`version` accept the starter-file
shape that ships under `docs/examples/design-systems/*.json`
(`{slug, name, description?, bundle}`) — `version` also accepts a bare
bundle document with no wrapper.

### `/api/admin/semantic-models` and `/api/semantic-models` — Open semantic-layer contract

Admin CRUD over canonical Apache Ossie semantic-model documents, plus a
public, resource-gated export and search surface. The stored `document` is
the source of truth — export returns it byte-for-byte, never re-serialized,
so comments and key order survive, unless approved semantic annotations
apply to the model (see *Semantic annotations* below).

- /api/admin/semantic-models
- /api/admin/semantic-models/{model_id}
- /api/admin/semantic-models/{model_id}/detach
- /api/admin/semantic-models/{model_id}/reattach
- /api/admin/semantic-models/{slug}/packages
- /api/admin/semantic-models/{slug}/packages/{package_id}
- /api/admin/semantic-sources
- /api/admin/semantic-sources/{source_id}
- /api/admin/semantic-sources/{source_id}/sync
- /api/semantic-models/search
- /api/semantic-models/{slug}.yaml
- /api/semantic-models/{slug}/objects/{object_id}
- /api/semantic-models/{slug}/overview
- /api/semantic-models/validate-query
- /api/semantic-models/context
- /api/semantic-models/schema
- /api/semantic-models/apply
- /api/semantic-models/builder/turn
- /api/semantic-models/bundle

`POST /api/admin/semantic-models` validates the pasted document against the
vendored Ossie schema (422 with the schema errors on failure) and stores it
as a hand-authored (`source='manual'`) model, keyed by the document's own
model name. A model whose `source` is anything else (imported by a
registered `semantic-source`) refuses edits through `PUT` with 409
`source_owned`, naming the source to edit it at instead — the next sync
would otherwise silently revert the change. `POST
.../semantic-sources/{id}/sync` fetches and imports one source now; a
failed fetch imports nothing and is recorded on the source, never mistaken
for "upstream went empty".

`POST /api/admin/semantic-models/{model_id}/detach` is the escape hatch out
of that flat `409 source_owned` guard, for a source-owned model that is
wrong at the source. It flips `sync_mode` to `detached` on the same row
(same id, same provenance) — from then on the admin edits it freely through
`PUT`/`apply`, and sync stops overwriting it while still tracking drift:
`source_content_hash` parks the latest hash seen from the source, and
`source_missing_since` records the source dropping the slug entirely (a
detached row is never pruned). Requires `confirm_detach=true`; a second
detach is `409 already_detached`, and a `source='manual'` model is `400
not_source_owned`. `POST .../reattach` returns the model to the sync path —
without `confirm_reattach=true` it answers `400 confirm_required` carrying a
staleness preview (`source_changed_since_detach`, `detached_at`) instead of
acting, and it is `409 source_gone` when the source no longer has the slug
at all. Both are Postgres-only (the DuckDB app-state ladder is frozen) and
answer `501 requires_postgres_backend` on a DuckDB-backed instance. CLI:
`agnes admin semantic detach|reattach <id>`.

`GET /api/semantic-models/{slug}.yaml` (export) and `GET
/api/semantic-models/search` are any-authenticated-user, gated instead on
the linked Data Package's grant (`data_package_semantic_models`) — a model
rides the same visibility as the package(s) it belongs to; admins always
see everything. A model with no linked package is admin-only until an
admin links it. `GET /api/semantic-models/{slug}/objects/{object_id}` is the
same RBAC tier, scoped to one object inside the document (`object_id` is
`"<type>:<name>"`, matching the `/semantic-layer/{slug}/{object_id}` web
page it backs); `model_id` optionally pins the row when a slug resolves to
more than one the caller can read. `GET /api/semantic-models/{slug}/overview`
is the same tier for the `/semantic-layer/{slug}` page: provenance and sync
state, per-type counts and the object list of the active `tab` narrowed by `q`.

The export response body is the stored document byte-for-byte, unchanged,
when no semantic annotation applies to the model; when one does, the body is
the effective document re-serialized as YAML. The optional `layer` query
param picks which: `effective` (the default) or `source`, the stored bytes
even when annotations apply. `layer=source` is admin-only and answers any
other caller `403` with `{"detail": {"error": "source_layer_restricted"}}`.
Provenance rides response HEADERS instead (issue #2153) — `ETag` is the
served document's `content_hash`, quoted per RFC 7232: the row's own sha256
of the stored document, or, when annotations apply, a hash of it together
with the applied annotation ids. `X-Semantic-Model-Updated-At` is
`updated_at` in ISO-8601. No If-None-Match / conditional GET. MCP
`semantic_model_get` folds both into its response dict (`content_hash`, and
`updated_at` when the header is present) — read from the `ETag` header when
present, or computed by hashing the response body on an older server that
sends none.

CLI: `agnes semantic-model search <term>` and `agnes semantic-model
show|export <slug>` are the any-user reads against these two public
endpoints; `agnes semantic-model validate <file>` schema-checks a document
entirely offline (no server, no token, no admin). The admin corpus is
`agnes admin semantic list/show/import/delete` and `agnes admin semantic
source add/list/sync/rm`. MCP: `semantic_model_search`, `semantic_model_get`.

`POST /api/admin/semantic-models/{slug}/packages` (body `{"package_id":
...}`) and `DELETE .../packages/{package_id}` link/unlink a model to/from a
Data Package — the administrative counterpart to the visibility rule above.
Both 404 if the model slug or the package id doesn't exist, are idempotent
on a repeat call, and return the model's current `package_ids`. Not gated
by the ownership rule (the junction is outside the document a re-sync would
rewrite), so a source-owned model can be linked the same as a hand-authored
one. CLI: `agnes admin semantic link-package/unlink-package`.

`POST /api/semantic-models/apply` is the one non-admin-reachable write
surface (chat-first authoring): any authenticated caller submits an Ossie
document, and the outcome branches on authority — an admin's document is
validated, stored as `source='manual'`, and projected (`outcome: applied`);
anyone else's is queued as an `authoring_suggestions` row (domain
`semantic-layer`) for admin moderation (`outcome: submitted_for_review`) and
never touches `semantic_models` before approval. Shared guards for both
roles: schema-invalid 422; a slug owned by an imported source 409
`source_owned` (stronger than the raw admin POST — apply refuses to shadow
an imported model even for admins); a stale `expected_content_hash` 409
`stale_document` (the optimistic lock for read → modify → re-apply).
Concurrent admin applies of one slug run one after another; a call that
waits longer than the database pool timeout answers 409
`apply_in_progress`, and one that cannot get a database connection for the
wait answers 503 `apply_unavailable` (retry both). The non-admin branch also 409s `duplicate_pending` while an earlier proposal for
the same slug awaits review, and 403s `studio_disabled` when the Studio
toggle is off. CLI: `agnes semantic-model apply`. MCP:
`apply_semantic_model`.

`POST /api/semantic-models/builder/turn` runs one turn of the `/semantic-
layer/new` builder's conversation — the fifth adapter on the shared
`app/api/builder_core.py` turn contract, alongside the agent, `/skills`,
data-package and MCP-source builders above. It takes `{message, history,
draft}` and returns `{reply, patch, suggestions}`, writing **nothing**: a
model has no row until Save (`POST /api/semantic-models/apply` above), so
the draft lives in the author's browser and the patch is merged there for
review. Grounding is server-side and RBAC-filtered rather than trusted from
the caller: a proposed dataset `source` must resolve to a registered table
the caller can actually read, and once a dataset names one, its proposed
`fields` are checked against that table's real columns (the same
RBAC-enforcing `build_schema` `GET /api/v2/schema/{table_id}` uses) — the
model can never invent a table path or a column name. Open to any
authenticated caller, matching `apply`'s own asymmetry: drafting is not
itself gated on Studio, only Save's non-admin branch is. With no AI
credential configured it answers `503 builder_llm_unavailable` and the panel
stays fully usable by hand.

`POST /api/semantic-models/validate-query` validates a SQL statement against
the caller's accessible `status='valid'` models (same RBAC tier as
search/export) via the pure `src.semantic_validation.validate_query` engine:
an `error`-severity constraint violation sets `valid: false`; a rule that
cannot be checked statically degrades to `post_execution_checks`, never a
guessed violation; a used metric whose only expressions target another
engine sets `locally_executable: false` and is named in
`not_executable_metrics`. With zero accessible valid models
the response is `{"available": false, "error": "no_semantic_model", ...}`
rather than a misleading all-clear. CLI: `agnes semantic-model
validate-query "<SQL>" [--expect JSON] [--target-engine duckdb] [--json]`
(distinct from its sibling `agnes semantic-model validate`, which
schema-checks a document, not a query). MCP: `validate_semantic_query`.

`GET /api/semantic-models/context` and `GET /api/semantic-models/schema` are
the agent read-parity tools. `context` uses the same RBAC tier as
search/export/validate-query (a Data Package or direct model grant, not
admin-only); `schema` is authentication-only — it reflects no model-specific
data, so any authenticated user may read it.
`context` takes a JSON-encoded `selections` query param — a list of
`{"semantic_type": "dataset"|"metric"|"relationship", "ids": [...]?}` objects
— plus an optional repeatable `model_ids` to restrict which accessible
models are searched; absent/empty `ids` returns every object of that type
COMPACTLY (name + a short summary), explicit `ids` return the FULL object.
`schema` takes a repeatable `semantic_types` query param and returns the
matching slice of the vendored Apache Ossie JSON Schema (`$defs` + a
`$ref`-keyed `types` map) — never a hand-written copy, and not gated on any
model existing (it reflects the schema every model is validated against).
CLI: `agnes semantic-model context <type> [--id ...] [--model ...] [--json]`
and `agnes semantic-model schema <type> [<type> ...] [--json]`. MCP:
`get_semantic_context`, `get_semantic_schema`. `context`'s response also
carries `model_hashes` (`{slug: content_hash}`) for every accessible model —
independent of any `model_ids` restriction on the request — so a caller
re-verifying an expired local semantic cache (below) can compare hashes
without a second endpoint.

`GET /api/semantic-models/bundle` is the Fáze 1 physical-distribution
surface (semantic-layer follow-up plan, "distribuce jako fyzická cache s
TTL"): `agnes pull` calls it on every run and renders the RBAC-scoped
response into a read-only local cache under `<workspace>/semantic/<slug>/`
(`_brief.md`, `tables/*.yml`, `metrics/*.yml`, `glossary.md` when the
document declares glossary terms — `src/semantic/cache_render.py`). Same
RBAC tier and `status='valid'` gate as search/export/context. Each entry
carries the model's own `content_hash` (the same `semantic_models
.content_hash` every other surface reads); the top-level `ttl_seconds`
(24h default) is what the CLI stamps into every rendered file's header, and
what `config/claude_md_template.txt`'s semantic-layer section tells the
agent to trust the file against before falling back to a live
`get_semantic_context` call. No MCP/interactive analogue — mirrors the
`/api/memory/bundle` and `/api/knowledge/digests/{digest_id}/content`
delivery channels; an agent's live read path is `get_semantic_context`/
`get_semantic_schema` above.

### `/api/semantic-layer/overview` — the Definitions page payload

- /api/semantic-layer/overview

`GET /api/semantic-layer/overview` returns what the `/semantic-layer`
(Definitions) page shows: the models, the flattened metric and glossary
lists, the facet options and the tab labels, filtered by the caller's
access. `?source_ref=<id>` narrows the models to one source and echoes the
resolved source as `source_filter`. Any signed-in user; the same rows the
page renders. No CLI or MCP analogue — the agent's read path is
`get_semantic_context` / `get_semantic_schema`, the CLI's is `agnes catalog
--metrics`.

### `/api/admin/semantic-findings`, `/api/admin/semantic-annotations` and `/api/semantic-models/{slug}/annotations` — Semantic annotations

A semantic annotation is an admin's reviewed caveat or correction to one
attribute of one object in a semantic model a source owns. It is kept apart
from the stored document, which is never edited, and merged into what every
reader of the model receives. Off by default behind the `semantic_annotations`
switch (`semantic_layer.annotations_enabled`, see
[`feature-flags.md`](feature-flags.md)), and Postgres-only. Design:
[`docs/superpowers/specs/2026-10-08-semantic-layer-edits-from-findings-design.md`](superpowers/specs/2026-10-08-semantic-layer-edits-from-findings-design.md).

- /api/admin/semantic-findings
- /api/admin/semantic-annotations
- /api/admin/semantic-annotations/{annotation_id}
- /api/semantic-models/{slug}/annotations

The three admin routes need `require_admin`. On the DuckDB app-state backend
they answer the typed `501 requires_postgres_backend`; on Postgres with the
switch off they answer `409` with `{"detail": {"error": "feature_disabled"}}`.
Every other error is `{"detail": {"error": <code>, ...}}`.

`POST /api/admin/semantic-findings` submits a finding and opens an
improvement proposal (`target_kind=semantic_model`) in the memory review
queue below; nothing reaches a reader until that proposal is approved. Body
(an unknown field is a `422`): `address` (required), `statement` (required,
what was found, up to 2000 characters), `action` (`create` (default),
`update` or `retire`), `op` (`append_caveat` or `replace_text`; required
for `create`, taken from the annotation for `update` and `retire`),
`new_text` (the caveat, up to 2000 characters, or the whole replacement
text, up to 4000 characters), `annotation_id` (the live annotation an `update` or `retire`
acts on) and `supersedes_memory_item_ids` (memory items the finding
replaces, at most 50). An address is
`<model id>#<path>/<attribute>`, where the path is `model`,
`dataset:<name>`, `dataset:<name>/field:<name>`, `metric:<name>`,
`relationship:<name>` or `glossary:<term>`, names percent-encoded, and the
attribute is `description` or `ai_context` (`ai_context` only on a
relationship, `definition` only on a glossary term) — for example
`git/repo-a/retail#dataset:orders/field:status/ai_context`.
`append_caveat` adds a line to an `ai_context`; `replace_text` replaces a
`description`, a plain-text `ai_context` or a glossary `definition`.
Returns `201` with `{proposal_id, status, action, address,
directive_findings}`, the address in its canonical spelling. Errors:
`404 model_not_found` (no valid model with that id); `422
model_not_source_owned` (a hand-authored or detached model is edited
directly instead); `422 invalid_address`,
`op_not_allowed_for_attribute`, `op_required`, `empty_text` or
`text_too_long`; an `action` or `op` outside its vocabulary, or a field over
its length, is FastAPI's standard `422` validation body, not a typed code;
`404 address_not_found` (the object or
attribute is not in the document); `422 volatile_count` with `counts` (the
text states a row or object count that goes stale, such as "12 datasets";
each entry names the matched phrase); `409 annotation_not_live` (the
`annotation_id` of an `update`/`retire` is not active or suspended) and
`422 address_mismatch` (it belongs to another address, compared in canonical
spelling so an upstream change of letter case alone is not a mismatch); `409
duplicate_open_proposal` (an open `replace_text` proposal already exists for
the address).

`GET /api/admin/semantic-annotations` (`model_id`, `status` — one of
`active`, `suspended`, `orphaned`, `retired`, `superseded`, `landed` —
and `limit`, 1-500, default 200) lists annotations newest first as
`{annotations: [...]}`, and `GET
/api/admin/semantic-annotations/{annotation_id}` returns one, or `404
annotation_not_found`. Each carries `id`, `model_id`, `address`, `op`,
`text`, `base_text` (the source's text it was drafted against), `status`,
`status_reason`, `proposal_id`, `supersedes_id`, `created_by`, `created_at`
and `status_changed_at`.

`GET /api/semantic-models/{slug}/annotations` is the any-user read of the
annotations a model's readers currently receive, as `{annotations:
[{address, op, text, proposal_id}]}` — never the source's text. Same RBAC
tier, `404` and `403` as the YAML export. While the switch is off, and on
the DuckDB backend, it is `200` with an empty list.

What readers receive. Every content reader serves the effective document:
the stored document with its active annotations applied. That covers the
YAML export (`layer` above), search, context, validate-query, the bundle,
the semantic-layer pages and CLAUDE.md. Every object that carries an applied
annotation gains an `AGNES` `custom_extensions` entry listing them (`id`,
`address`, `op`, `proposal_id`, and the `text` of an `append_caveat`). A row
in `GET /api/semantic-models/search` carries two more keys:
`document_content_hash` (the stored document's own hash) and
`annotation_ids` (the annotations applied, `[]` when none). Its
`content_hash`, like the bundle's and context's `model_hashes`, is the
effective hash, so a cache keyed on it refreshes when an annotation changes.
A compact entry in `GET /api/semantic-models/context` carries `caveats`, a
list of the `append_caveat` texts applied to the object (for a dataset, also
its fields' caveats, each prefixed `<field>: `); the key is absent when there
are none. Projected metric and column descriptions follow at
each source's next sync. An annotation on a glossary term is never projected
into `glossary_terms` (`GET /api/glossary*` and `glossary_search` have no
per-model grant); it reaches only the model's readers, through the effective
document.

Drift. A sync never deletes an annotation. At each sync, whatever the
switch, an active annotation whose source text has changed is suspended
(`base_changed`), one whose object is gone is orphaned
(`address_not_found`), and one whose model is missing from two syncs in a
row is orphaned (`model_removed`). A suspended or orphaned annotation is not
served. An `update` finding re-states a suspended one against the new text,
and a `retire` finding ends it.

CLI: `agnes admin semantic findings submit <address> --statement ...
[--text --op --action --annotation --supersedes]`, `agnes admin semantic
annotations list|show`, `agnes semantic-model annotations <slug>` and
`agnes semantic-model export <slug> --layer effective|source`. No MCP tool:
agents receive annotations already merged into `semantic_model_get` and
`get_semantic_context`, and an agent never files a finding.

### `/api/admin/run-*` — Background job triggers

- /api/admin/run-audit-prune
- /api/admin/run-blocked-purge
- /api/admin/run-bq-metadata-refresh
- /api/admin/run-jira-consistency-check
- /api/admin/run-jira-sla-poll
- /api/admin/run-knowledge-digests
- /api/admin/run-knowledge-packaging — see the dedicated section below (thin enqueue, not synchronous)
- /api/admin/run-reap-stuck-reviews
- /api/admin/run-retention-prune
- /api/admin/run-semantic-sources-refresh
- /api/admin/upgrade-freeze — per-instance auto-upgrade freeze (GET status, POST set for 1–72 h, DELETE lift); writes the state-disk marker the VM's upgrade tick honors
- /api/admin/run-session-collector
- /api/admin/run-session-processor

### `/api/admin/run-knowledge-packaging` + `/api/admin/knowledge-packaging/status` — Knowledge-artifact packaging (K3, #798)

- /api/admin/run-knowledge-packaging
- /api/admin/knowledge-packaging/status

TCRD-296 synthesis C.15: `POST /api/admin/run-knowledge-packaging` used to
run the packaging pass (rebuild any Collection's `knowledge.duckdb`
artifact whose chunk content changed) INLINE, synchronously, inside the
request — the scheduler's own 600s client timeout was the only bound on
it, and a slower pass let the next scheduler tick fire a second,
overlapping call that raced the first hard enough to OOM the app. It is
now a thin enqueue of the `knowledge-packaging` worker job kind (LIGHT
lane, `app/worker/kinds.py::_run_knowledge_packaging`), which supplies a
belt-and-braces Postgres advisory lock and a 20-minute wall-clock budget
(checkpointed per collection, so an interrupted run resumes cleanly on the
next tick rather than losing its progress). Returns 202 with `{"status":
"queued", "job_id"}` on a fresh enqueue, 409 with the in-flight `job_id`
when a run is already `queued`/`running` (the idempotency-keyed dedupe —
expected under a fast scheduler cadence, not an error), and 501 (typed
`requires_worker_role`) when this process/instance has no worker role, so
enqueueing would leave the job unclaimed forever.

`GET /api/admin/knowledge-packaging/status` reports the last run's outcome
(`{"job_id", "status", "created_at", "finished_at", "result"}`, where
`result` carries `built`/`skipped`/`pruned`/`errors`/`interrupted_reason`/
`duration_s`/`collections_total`/`collections_processed`), whether a run
is currently `queued`/`running`, and a best-effort `next_due` estimate
read from the scheduler's durable last-run marker.

CLI: `agnes admin knowledge packaging run|status`. MCP:
`admin_knowledge_packaging_run`, `admin_knowledge_packaging_status`.

### `/api/auth` — Authentication

- /api/auth/exchange-setup-token
- /api/auth/login-options — public, unauthenticated. What the signed-out
  `/login`, `/login/email` and `/login/password` pages show: the sign-in
  providers `auth.providers` allows and are configured (label, link,
  variant), the operator attribution, logo and hidden feature cards, the
  message for an OAuth callback `error` code, and `next` when it is a
  same-site path (otherwise dropped, also from the provider links).
  `allowed_domains` is filled only when email-link sign-in is offered.

### `/api/auth/keboola` — Keboola multi-project login (select mode)

A `multi_project_mode: select` Keboola sign-in stashes the discovered
projects (vault-encrypted, 15-minute TTL) for a user-driven import; these
endpoints serve and act on the caller's OWN stash (session/JWT auth).
`GET /projects` lists the discovery with an `imported` flag per project;
`POST /projects` (POST-to-collection — connect these discovered projects)
provisions the selected ids through the same core
the `auto` mode runs at login (PAT mint + vault, connection, chat tools,
`kbc-<project>-<role>` membership). REST-only by design — see the standing
credential-provisioning exemption in CONTRIBUTING.md.

- /api/auth/keboola/projects

### `/api/catalog` — Public catalog

- /api/catalog/metrics/{metric_path}
- /api/catalog/profile/{table_name}
- /api/catalog/profile/{table_name}/refresh
- /api/catalog/tables
- /api/catalog/tables/{table_id} — typed JSON sibling of the `/catalog/t/{id}`
  Jinja/SPA page (#3132); readable by an admin on a credential whose surface
  is `all`, a grant on any parent data package, or the table being in the
  caller's stack (a `surface='stack'` admin token is held to its stack).
  403 `not_shared:table:<table_id>` on no access, 404 on an unknown id.
  `exempt:ui_support` audit posture — web-page-only, no CLI/MCP surface.

### `/api/certified-queries` — Certified queries

- /api/certified-queries
- /api/certified-queries/{query_id}
- /api/certified-queries/{query_id}/certification
- /api/certified-queries/{query_id}/certification/revoke
- /api/certified-queries/{query_id}/refresh-policy
- /api/admin/certified-query-owners/{query_id}
- /api/admin/certified-queries/{query_id}/check

A certified query is a parameterised SELECT with the `question` it answers and an
owner who has checked it against a reference result. `{query_id}` is the query's id
or its slug. Writes need a person's own session or personal access token (sandbox and
agent credentials get 403); reads work for any credential. Postgres app-state only: on
the DuckDB backend every route answers a typed `501 requires_postgres_backend`.

- `POST /api/certified-queries` takes `slug`, `title`, `question`, `sql`, `parameters`
  and an optional `metric_id`. The creator is recorded; the owner starts unset and the
  query starts `uncertified`. The caller must be able to read every table the SQL reads
  (403 otherwise). `PATCH` and `DELETE` on `/api/certified-queries/{query_id}` are for
  the owner or an admin; a changed `sql`, `parameters` or `metric_id` changes the
  `definition_hash`; delete revokes the certifications and keeps them as history.
- `PUT /api/certified-queries/{query_id}/refresh-policy` takes `{refresh_on_open}` (owner
  or admin) and sets whether reports refresh the query's numbers when a reader opens
  them. It sits outside the `definition_hash`, so it never touches the certification; a
  refresh happens only while the certification is current and its daily check is healthy.
- Placeholders are `$name`, declared in `parameters` as `{name, type, required, default,
  allowed | min/max}` with `type` one of `string`, `int`, `float`, `bool`, `date`. A
  placeholder stands for a value only: a comparison operand, an IN list item, a BETWEEN
  bound or a scalar function argument. In a table, column, alias, type, ORDER BY,
  GROUP BY or LIMIT position it is refused (`422 placeholder_position`), as are SQL
  comments, `?`, `$1`, dollar quotes and `E'...'` strings. Every placeholder must be
  declared and every declared parameter used. Values are type-strict (a boolean is not
  an integer, a date is `YYYY-MM-DD`), checked against `allowed` or `min`/`max`, and
  rendered as literals; the bound statement must equal the template with those
  literals substituted, and passes the same SELECT-only checks as `POST /api/query`.
  Remote-engine tables are not accepted.
- `GET /api/certified-queries` (`owner=all|mine`, `state`, `q`, `metric_id`, `limit`, `cursor`) lists the queries
  whose every table the caller can read, oldest first: metadata and `certification` only,
  as `{data, has_more, next_cursor}`.
  `GET /api/certified-queries/{query_id}` adds `sql` and, to an admin or the account the certification ran as (a new owner sees it only after certifying again),
  the `reference` (params, expected
  result, tolerance). A query the caller cannot read answers 404.
- `PUT /api/certified-queries/{query_id}/certification` (owner or admin) takes
  `reference_params`, `expected_result` (`{columns, rows}`, at most 1000 rows and 1 MiB),
  `tolerance` (`{abs, rel}`, default 0) and `expected_definition_hash`. The query runs
  as its assigned owner (never the admin who certifies; `admin_override` records the
  difference) with a 60 second limit. `409 owner_required` / `owner_unavailable` mean
  no active owner; `409 definition_changed` means the definition or the owner moved
  before or while the check ran; `422 reference_mismatch` carries a bounded `diff`;
  `422 reference_execution_failed` means the run itself failed; `422 result_too_large`
  means the result was truncated or over the caps.
- `POST /api/certified-queries/{query_id}/certification/revoke` (owner or admin) takes
  a `reason` and revokes the non-revoked certifications.
- `PUT /api/admin/certified-query-owners/{query_id}` takes `{"owner": "<email or user
  id>"}` (an active user); `DELETE` removes the owner. Admin only.

`certification.state` is `certified` only when the newest non-revoked certification
holds the query's current `definition_hash` and was run as its current owner; otherwise
`stale` (`reason` is `definition_changed` or `owner_changed`) or, with none, `uncertified`.
An older certification never takes over.

The result comparison: the columns must match by name and order and be unique; NULL
equals only NULL; a boolean is not a number; strings compare exactly. A column is
numeric when every non-NULL cell on both sides is a finite number (or a numeric
string); its cells compare as exact decimals, within `max(abs, rel x |expected|)`.
With an outermost ORDER BY the rows compare position by position; otherwise as a
multiset that keeps duplicates. A tolerance above 0 on a result of several rows
needs an outermost ORDER BY (`422 order_by_required`).

Daily check. A certification of a query an artifact uses (rows in
`artifact_certified_query_usage`, filled by the artifact integration) is re-run every day at
the time in `certified_queries.check_time` (HH:MM UTC, default 02:30, daily only, read on every scheduler reconcile) by the `certified-queries-check` job: the reference parameters run as the
certification's owner, freshly resolved and active, with the same limits as certifying, and the
result is compared with the stored expected result. The outcome (`ok`, `mismatch` or `error`,
with a reason code and counts, never cell values) is recorded only while that certification is
still the query's current one and only if the run started after the last recorded check, so an
older job never overwrites a newer outcome. `GET /api/certified-queries/{query_id}` returns it as
`check`: `health` is `healthy`, `missing` (no check yet) or `lapsed` with `reason` `mismatch`,
`error`, `overdue` (last check older than 26 hours), `revoked` or `stale`; `status` and
`last_check_at` are the last recorded check, and `next_sweep_at` estimates the next sweep (null for a query no artifact uses, which is not checked automatically). The owner gets an inbox notification when the status
changes to `mismatch` or `error` and when it recovers, not on repeats.
`POST /api/admin/certified-queries/{query_id}/check` (admin) answers `202` after queueing an
immediate check of the current certification (`404 no_active_certification` when there is none).

Audited as `certified_query.create`, `.update`, `.delete`, `.certify`, `.revoke`,
`.owner_assign`, `.owner_remove` and `.check_request`; the audit rows hold ids and hashes, never SQL or
results. The CLI is `agnes certified-query`; agents read through the MCP tools
`certified_queries_list` and `certified_query_get` (the reference result is not returned).

### `/api/decisions` — Company decisions

- /api/decisions
- /api/decisions/bundle
- /api/decisions/{decision_id}
- /api/decisions/{decision_id}/supersession
- /api/decisions/{decision_id}/retirement
- /api/decisions/{decision_id}/reaffirmation
- /api/decisions/{decision_id}/confirmation
- /api/decisions/{decision_id}/rejection

The company decision log: binding decisions recorded by people with decision rights (a `decision_domain` grant on a memory domain, or admin). Behind the `company_decisions` switch (404 `feature_disabled` while off). Postgres app-state only: on the DuckDB backend every route answers a typed `501 requires_postgres_backend`.

- `GET /api/decisions?status=&domain_id=&q=&limit=&offset=` returns `{items, has_more}`; `q` keeps decisions where every whitespace-separated word appears, in any order, in the title or statement (case-insensitive, at most 200 characters). Readers see active decisions in domains they receive; owners and admins see every status in their domains; the recorder and decider of a pending or rejected decision see it.
- `GET /api/decisions/bundle` returns `{decisions, index, unlisted, budget_tokens}`: the active decisions delivered to the caller's agents, full entries (`id`, `title`, `statement`, `domain_id`, `domain`, `decided_by_name`, `decided_at`, `review_overdue`) within `company_decisions.bundle_token_budget`, then an index of `{id, title}` and the count left unlisted. `agnes pull` renders it to `.claude/rules/km_decisions.md`. Empty on the DuckDB backend. Each download records the delivered decisions against the caller.
- `GET /api/decisions/{decision_id}` returns one decision, or 404 when you cannot see it.
- `POST /api/decisions` (person credential, decision rights) records a decision. With `decided_by_user_id` naming someone else it is `pending` and binds nothing until that person confirms it.
- `PATCH /api/decisions/{decision_id}` edits `title`, `rationale` or `review_by` only.
- `POST /api/decisions/{decision_id}/supersession` records a replacement. It is active at once when you decided it, or pending until the named decider confirms it. When the body omits `domain_id`, the replacement keeps the predecessor's domain; an explicit `null` makes it organization-wide (admins only).
- `POST /api/decisions/{decision_id}/retirement` ends a decision with a `reason` and rejects any pending replacement of it.
- `POST /api/decisions/{decision_id}/reaffirmation` confirms a decision still holds and sets `review_by`.
- `POST /api/decisions/{decision_id}/confirmation` lets the named decider, and only them, confirm a pending decision. It answers `409 predecessor_not_active` when the decision it would replace has since been retired or superseded.
- `POST /api/decisions/{decision_id}/rejection` lets the named decider reject, or the recorder withdraw, a pending decision, with a `note`.
- `POST /api/decisions` and the supersession also take `contradicted_item_ids` (at most 20, the decider only): each memory item you can see gets a `retire` proposal in memory review, with the decision as evidence. The curator of the item's domain approves it; it is never applied automatically.

### `/api/decision-requests` — Decision requests

- /api/decision-requests
- /api/decision-requests/{request_id}
- /api/decision-requests/{request_id}/confirmation
- /api/decision-requests/{request_id}/votes
- /api/decision-requests/{request_id}/decision
- /api/decision-requests/{request_id}/declination
- /api/decision-requests/{request_id}/withdrawal

Asks for a company decision, sent to the people who decide for its domain. Same switch and backend as `/api/decisions`.

- `GET /api/decision-requests?scope=mine|routed|all&status=open|draft|decided|declined|withdrawn|all&domain_id=&q=&limit=&offset=` returns `{items, has_more}`. `mine` (the default) is what you filed or voted on, drafts included; `routed` is every non-draft request in the domains you decide for; `all` is admins only. An agent or connector credential sees only its person's own requests. Each item carries `votes`, `voted`, `unowned` (no decision owner for its domain, so it went to admins), `can_decide`, `can_confirm`, `can_withdraw` and, once decided, `decision: {id, title}`.
- `POST /api/decision-requests` files a request (`question`, `context`, `readings` of at most 5 `{label, statement, implies}`, `domain_id`), or files one from an Open Knowledge Question with `open_question_id` (admins). It returns `{outcome, request}`. A person's request opens and notifies the domain's decision owners (`created`). An open request for the same question, ignoring case and spacing, gets your vote instead (`voted` or `already_voted`). Filed with an agent or connector credential, it is a `draft` that only your person sees (`drafted`). At most `company_decisions.request_file_per_minute` a minute per person (`429 rate_limited`).
- `GET /api/decision-requests/{request_id}` returns one request, or 404 when you cannot see it. A draft is visible only to its person.
- `POST /api/decision-requests/{request_id}/confirmation` (the draft's person) opens a draft, or adds your vote to an open request for the same question. `DELETE /api/decision-requests/{request_id}` discards a draft.
- `POST /api/decision-requests/{request_id}/votes` adds your vote to an open request you can see.
- `PATCH /api/decision-requests/{request_id}` edits `context` or `readings` (the requester), or moves it with `domain_id` (decision rights on both domains). A `memory_conflict` request is routed by the domains of the items it contradicts and cannot move (`409 memory_conflict_not_movable`).
- `POST /api/decision-requests/{request_id}/decision` (decision rights on the request's domain) answers it: a new decision (`title`, `statement`, optional `rationale`, `decided_by_user_id`, `decided_at`, `review_by`, `source_refs`, `contradicted_item_ids`), or `link_decision_id`, an active decision you also hold rights on. A request with `origin` `memory_conflict` also needs `memory_conflict_choice`: `new` applies the newer statement to corporate memory, `current` keeps the item and rejects the proposal; the decision's `statement` is the chosen one, so leave it out or give the same text (`422 memory_conflict_statement_mismatch` otherwise) (`422 memory_conflict_choice_required` without it, `422 memory_conflict_decided_by_self` for a decision recorded on someone else's behalf, `422 memory_conflict_needs_new_decision` with `link_decision_id`, `422 memory_conflict_statement_too_long` over 2000 characters, `422 memory_conflict_statement_empty` when the chosen statement is empty, `422 not_a_memory_conflict` for `memory_conflict_choice` on any other request, `409 memory_conflict_not_organisation_wide` for knowledge kept for one group, which is never filed as a request and is decided in memory review, `409 memory_conflict_proposal_not_open` and `409 memory_conflict_target_not_active` when memory moved on since the request was filed, and `memory_conflict_<code>` for any other memory review error raised while applying the choice). It returns `{request, decision_id, decision_status}`. A decision recorded for another decider is `pending` and the request stays open until they confirm it. Deciding marks the Open Knowledge Question with the same key `decided`.
- `POST /api/decision-requests/{request_id}/declination` (decision rights) and `/withdrawal` (the requester, or an admin) close an open request with a `note`.

### `/api/certification-requests` — Certification requests

- /api/certification-requests
- /api/certification-requests/suggestions
- /api/certification-requests/prefill
- /api/certification-requests/{request_id}/vote
- /api/admin/certification-requests
- /api/admin/certification-requests/{request_id}/resolve

A certification request asks for a metric or certified query to be certified. It is a
`kind='certification_request'` row of the `semantic_feedback` table, so it never appears in
the "answer looked wrong" queue. Postgres app-state only: on the DuckDB backend every route
answers a typed `501 requires_postgres_backend`.

- `GET /api/certification-requests/suggestions?q=` (any signed-in caller) returns
  `{metrics, certified_queries, requests}`: metrics (with their approval state) and certified
  queries whose tables the caller can read, and open requests for the same ask. Nothing the
  caller cannot read is searched. Offer these before filing.
- `GET /api/certification-requests/prefill?artifact=&version=&query=&result=` (any signed-in caller
  who can read the artifact, `404 artifact_not_found` otherwise) resolves the hints a report's
  "Request certification" link carries into `{artifact_id, artifact_title, version_number, query_name,
  result_id, target}`. The query string is only a set of hints: the version, query and result id come
  back only when they exist and the result is the caller's own, and `target` is the metric or
  certified query the entry is bound to, when the caller can read it (`null` for an author's own SQL).
- `POST /api/certification-requests` (any signed-in caller, a person or an agent) takes
  `question`, exactly one of `metric_id`, `certified_query_id` or `proposed_metric_description` (`422 single_target_required` otherwise),
  an optional `example_expected_value` (at most 500 characters) and an optional
  `occurrence` `{artifact_id, version_number?, query_name?, result_id?}`. The caller must be
  able to read the metric, the certified query and the artifact (404 otherwise). An open
  request for the same metric, certified query or normalized description is never duplicated:
  the call adds the caller's vote and the occurrence to it and answers `200` with
  `outcome: voted`; a new request answers `201` with `outcome: created`. Result values and
  evidence are never stored. Filing approves nothing.
- `POST /api/certification-requests/{request_id}/vote` adds the caller's vote to an open
  request (idempotent).
- `GET /api/admin/certification-requests?status=open|resolved|all` (admin, person credential)
  is the queue: open first, then by votes, then by age, with requester and occurrences.
- `POST /api/admin/certification-requests/{request_id}/resolve` (admin, person credential)
  takes `resolution_kind` (`approved_metric` and `certified_query` with the `resolution_ref` of
  what answers it, `duplicate` with the open request it merges into, whose votes and
  occurrences are carried over; `409 duplicate_target_closed` if it is already resolved, or `declined`). `approved_metric` needs the metric's current approval to be `approved` (`409 metric_not_approved`) and `certified_query` a `certified` query (`409 certified_query_not_certified`) and an optional `resolution_note`. The requester
  and every voter are notified. `409 already_resolved` when it was closed already.

Audited as `certification_request.file`, `.vote` and `.resolve`. The CLI is
`agnes certification-request suggest|file|vote|list|resolve`; agents use the MCP tools
`certification_request_suggest` and `certification_request_file` (an agent files, a human
resolves) and an admin reads the queue with `certification_request_list`.

### `/api/cant-answer-reports` — Can't-Answer Reports and Data Requests

- /api/cant-answer-reports
- /api/admin/data-requests
- /api/admin/data-requests/{request_id}
- /api/admin/data-requests/{request_id}/resolve

A Can't-Answer Report is what an agent files when it cannot answer because data or a definition is
missing: the question, what is missing and where it looked, never an answer. Missing data becomes a
**Data Request**, one open request per missing thing; a missing definition becomes a semantic-layer
report with no metric, for admins. Behind the `cant_answer_reports` switch (off: `404
cant_answer_reports_disabled`). Postgres app-state only: on the DuckDB backend every route answers a
typed `501 requires_postgres_backend`.

- `POST /api/cant-answer-reports` (any signed-in caller acting for a person; `403 needs_person`
  otherwise) takes `question` (at most 500 characters), `missing` (`data` or `definition`), `what` (a
  short name for the missing thing, at most 120 characters), an optional `detail`, and for missing data
  optional `table_ids` (at most 10) and `connector`. Each table must be one the calling credential can
  read; an unknown or unreadable one answers `422 source_not_readable` either way. A laptop session
  passes `client` (`claude_code` or `codex`) and `client_session_id`; a chat session is taken from the
  token. Reports with the same normalised `what` join one open Data Request. The answer is always
  `201 {outcome: "recorded", report_id, message}`, whether the report started a request or joined one,
  and never says whether anyone else asked. Asking the same question twice in one session records it
  once. More than 20 reports an hour, or 3 in one conversation, answer `429 cant_answer_rate_limited`:
  nothing was logged.
- `GET /api/admin/data-requests?state=open|closed|all&q=&limit=&offset=` (admin)
  returns `{items, has_more}`, open first, then by how many people asked; `q` keeps the requests
  whose `what` holds every word, ignoring case and accents. Each item carries `what`,
  `state` (`open`, `added`, `duplicate`, `declined`), `people` and `reports`.
- `GET /api/admin/data-requests/{request_id}` (admin) adds `request_reports`: each
  report's reporter, surface, question, detail and tables.
- `POST /api/admin/data-requests/{request_id}/resolve` (admin) takes
  `resolution`: `added` with optional registered `table_ids` (`422 table_not_registered`), `duplicate`
  with `duplicate_of`, another open request that its reports move to (`409 duplicate_target_not_open`),
  or `declined` with a required `note` (`400 note_required`). `409 data_request_closed` when it was
  resolved already. The admins' Inbox item closes as handled.

Audited as `cant_answer_report.file`, `data_request.list`, `data_request.read` and
`data_request.resolve`. The CLI is `agnes report cant-answer` and `agnes admin data-request
list|show|resolve`; agents file with the MCP tool `report_cant_answer` and an admin works the queue with
`data_request_list`, `data_request_get` and `data_request_resolve`.

### `/api/chat` — Chat sessions

`GET /api/chat/suggestions` (spec §5.4) returns `{"items": [{"id", "label",
"icon", "description", "action": {"kind", "text"}, "sources"}]}` — the chat
empty state's "Suggested for you" starters, computed fresh per caller (never
cached across users). `sources` is `[]` on every item today: the migration
off `chat_dashboard.js` kept the SELECTION exactly as it was, and
that retired JS never carried per-source items either, so there is nothing
to populate it from yet — do not key a cache or a refresh trigger on this
field ever being non-empty.

- /api/chat/citation
- /api/chat/landing — `GET`. The chat empty state for the caller, the same data the Jinja `/chat` renders: `admin_notice`, `admin_setup` and `connect_options` (an admin on an instance with no company tables), `home_returning`, `home_offer_tools`, `home_no_reach`, `chat_capabilities` (`tables_total`, `null` when unreadable, and `is_admin`), and `chat_agent_reach` keyed by agent slug (`__default__` is the plain chat): what each agent reaches, its skills, its starter questions (`{{blank}}` marks a word the reader fills in), its `state` and connection issues. `?preview=` is the local-dev render preview and is ignored elsewhere.
- /api/chat/overview — `GET`. The `/chats` page payload: the caller's own
  conversations (archived included) and the co-drive conversations shared
  with them, each with its agent, surface and lifecycle state, plus the
  tallies (`counts`, `agent_options`, `surface_options`) the page's filters
  offer.
- /api/chat/journey
- /api/chat/sessions — `GET`. `profile` + `subject` find a builder's own
  conversation instead of the history; with `profile=artifact-companion`
  (a LEGACY Ask Agnes conversation — none is created any more),
  `version=<n>` narrows it to the conversation bound to that artifact
  version, and the row it answers carries `profile_context: {version}` plus
  `refused: <reason>` when the companion validator would refuse it now.
  Legacy companion rows are listed in the history like any other
  conversation (their own per-turn gates still apply).
  With `profile=artifact-discuss`, `subject` is an artifact id OR share id and
  the answer is the caller's NEWEST live conversation BOUND to that artifact
  (created with `profile_context: {artifact_id, ask: true}`), matched by both
  identifiers, with `artifact_chat.refused: <reason>` when the per-turn gate
  would refuse it now. Every `artifact-discuss` / `artifact-companion` row
  carries `artifact_chat: {bound}` (see [`docs/artifacts.md`](artifacts.md) →
  *Artifact-bound Discuss conversations*).
  Every row carries `url`, the conversation's relative web link
  `/chat?session=<id>` (the id percent-encoded), in both shapes.
  `archived`/`all`/`limit`/`cursor` opt into the
  paged envelope `{sessions, next_cursor}`. The cursor is KEYSET over the
  list's own ordering (pinned, last message, start, id) and is resolved by
  the repository query, so one page costs one page rather than a scan of the
  caller's whole history. It also carries WHICH list it is a position in
  (live | archived | all): replaying an `all=true` cursor without `all`, an
  offset cursor from an older build, or a cursor whose key is not a
  timestamp, each answers `400 invalid_cursor` rather than applying a
  boundary to a different list. Traversal is deliberately not a snapshot — a
  conversation that moves ahead of the boundary between pages is not chased
  — but no row is served twice.
- /api/chat/agents/{agent_ref}/conversation — `GET`. The caller's one ongoing
  conversation with a named agent (`agent_ref` is the agent's id or a slug the
  caller can run): `200 {session}` where `session` has the shape of the
  `POST /api/chat/sessions` response. With the `agent_conversations` switch on
  it is the caller's main conversation with the agent (see
  `/api/v1/agents/{agent_id}/conversation`); otherwise the newest non-archived
  web chat with that agent, preferring one that has messages. It never creates
  one: `404 conversation_not_found` until the first message starts it, and a
  conversation is never replaced or archived from here. The default agent
  answers `400 default_agent_has_chats` (it keeps many separate chats); an
  agent the caller cannot run is `404`.
- /api/chat/agents/{agent_ref}/conversations — `GET`. `200 {live_session_id,
  items: [{id, title, started_at, last_message_at, message_count, archived,
  live}]}`, the caller's own conversations with that agent, newest first.
- /api/chat/agents/{agent_ref}/runs — `GET ?session_id=<conversation id>`. The
  scheduled and Run now runs (not chat turns) of that agent that belong to one
  of the caller's conversations with it: those whose `finished_at` (or
  `started_at` while live) falls in the conversation's window, which starts at
  its `started_at` (the first conversation also owns up to 60 days before it)
  and ends at the next conversation's start (the newest one runs to now);
  windows never overlap and only the newest 200 runs of a window are returned. `200 {items,
  live}` oldest first, each item `{run_id, schedule_id, schedule_name,
  run_now, status, live, report_kind, headline, summary, body, started_at,
  finished_at, moment, error: {text, code, cause, raw, fix: {label, href} | null} | null,
  superseded_by_run_id, files: [{name, url, kind}], session_id}` (`body` is the run's final answer with the machine-readable trailers removed, for runs that report something; `files` link to the run's session files). Only the
  agent's owner gets items; anyone else the agent is shared with gets an empty
  list. An unknown conversation is `404 session_not_found`. Postgres app-state
  only (`501` otherwise), like every run surface.
- /api/chat/agents/{agent_ref}/runs/{run_id} — `GET`. One scheduled or Run now run
  of the caller's agent as the same card item (with `body` and `files`), for
  the panel's Run details. `404 run_not_found` for anyone but the run's owner.
- /api/chat/agents/{agent_ref}/runs/{run_id}/conversation — `GET`. Which of the
  caller's conversations holds that run: `200 {session_id, live}`. `404
  run_not_found` for a run that is not a scheduled run of that agent owned by
  the caller.
- The chat stream's `user_msg` frame accepts `reply_to_run_id` on a conversation
  with an agent: when it names a scheduled run of that agent owned by the
  conversation's owner, the run's headline, summary, outcome and file names
  ride ahead of the message as a fenced context block (a run of anyone else's,
  or of another agent, is ignored). The persisted message carries the block, so
  a reload still shows which run it was about.
- The `user_msg` frame also accepts `about`: a meeting (`{kind: "meeting",
  title, start, end, all_day, organizer, location, attendees, description,
  url, join_url}`) or an issue (`{kind: "issue", key, title, status, due,
  project, labels, description, url}`) the sender asked about from Home. The
  server keeps only those fields, clips each string (titles 300 characters,
  descriptions 2,000, lists 20 items, links `https://` only) and puts the
  record ahead of the message as a fenced context block of untrusted data,
  with fixed brief instructions for a meeting. Anything else is ignored and
  the text goes through as typed. Honoured only from the conversation's owner while the `home_dashboard` switch is on, and ignored beside `reply_to_run_id` or `selection`.
- /api/chat/sessions/{chat_id}
- /api/chat/sessions/{chat_id}/archived — `PUT {archived}`. Archiving takes
  a conversation out of the normal history, so it must not leave a sandbox
  running behind it: `{"archived": true}` (and the legacy soft delete
  `DELETE /api/chat/sessions/{chat_id}`) stop the sandbox first and answer
  the same `409 teardown_failed` — with the same `reason` vocabulary — when
  that cannot be confirmed, leaving the conversation live and visible.
  `{"archived": false}` tears nothing down and is never refused for it.
- /api/chat/sessions/{chat_id}/cost
- /api/chat/sessions/{chat_id}/feedback
- /api/chat/sessions/{chat_id}/next-actions/accept
- /api/chat/sessions/{chat_id}/open-in-full-chat — `POST`. Legacy only:
  copies an `artifact-companion` conversation (the retired "Ask Agnes"
  page's chat — none is created any more; `/chat` offers it as "Continue in
  a new chat" on such a row), whole,
  into a NEW `artifact-discuss` session on the same artifact — the reader's
  default agent, full policy — and answers `201 {id, url, messages_copied}`
  with the `/chat?session=<id>` page to open. Owner-only; the companion's
  binding must still validate (the same `404 artifact_not_found` / `409`
  every companion turn answers); `409 not_a_companion_session` for any
  other conversation; `409 companion_busy` while an answer is still being
  written; `503 copy_failed` when the copy fails part-way (the new session
  is removed). The companion session is left as it is. Postgres-only
  (`501 requires_postgres_backend` on the frozen DuckDB app-state backend).
- /api/chat/sessions/{chat_id}/files
- /api/chat/sessions/{chat_id}/files/deck — `GET`. Renders a session-workspace
  `.pptx` to per-slide PNGs for the chat deck preview pane, or reports the
  render's progress; poll again with the returned `key` to skip re-reading
  the file while it renders. A failed render says whether asking again with
  `retry=true` can succeed (`can_retry`, a failure of the server rather than
  of the file) and whether the text preview can read the file
  (`text_preview`).
- /api/chat/sessions/{chat_id}/files/deck/slide — `GET`. One rendered slide
  PNG for a `key` the caller already resolved through `.../files/deck`.
- /api/chat/sessions/{chat_id}/files/download
- /api/chat/sessions/{chat_id}/files/preview
- /api/chat/sessions/{chat_id}/files/publish
- /api/chat/sessions/{chat_id}/files/raw
- /api/chat/sessions/{chat_id}/files/thumb — `GET`. A downscaled WebP still
  (at most 480 px a side) of one PNG/JPEG/WebP/GIF session file, for the chat
  image gallery. `415` for another extension or an animated source (`detail`
  `animated`), `413` over the byte or pixel ceiling, `422` when the image
  cannot be decoded, `503` when the thumbnail queue is full.
- /api/chat/sessions/{chat_id}/files/save-artefact
- /api/chat/sessions/{chat_id}/messages — `GET`. Passing `limit` or
  `cursor` opts into the paged envelope `{messages, next_cursor}`, whose
  paging covers the WHOLE conversation (`agnes chat transcript` walks it and
  is never capped); passing neither keeps the historical bare array, which
  stays bounded by the repository's own slice. The cursor is KEYSET (it
  names the page's last message, so one page of output costs one read — an
  offset would re-read the thread per page) and, like every cursor here,
  opaque: a corrupted one answers `400 invalid_cursor`, and so does one
  issued for a DIFFERENT conversation or naming a message this conversation
  no longer has — a cursor is a position in one transcript, never a bare
  timestamp that another transcript could be cut at. (`after_id`, the
  route's own parameter, is likewise resolved only within this conversation
  in both repository backends.)
  Each assistant row carries its `sources` verdict (see `app/chat/sources.py`), including server-derived `artifact` claims — `{kind: "artifact", ref: <artifact id>, verified: true, title, url, share_id, version, query, refreshed_at}` for every artifact the turn's own successful `artifact_read` / `artifact_query` calls read — content reads only; a metadata read (`artifact_get`, `artifact_data`) is not a source; the document claim (`query: null`, with the version read) only when the document text was read, a query-only turn carrying query claims alone — resolved for the CALLER (an artifact the caller cannot read is omitted; `app/chat/artifact_sources.py`, #2983). The conversation's LAST assistant row (unpaged and `after_id` responses only — never a `limit`/`cursor` page) also carries `artifacts`: one row per artifact the conversation touched (aggregated over its newest 500 messages, the live path's window), `{artifact_id, share_id, title, url, version, roles, new_version, comment_url}`, `roles` drawn from `discussed` (the session's own subject) / `new version` / `commented` / `read`, writes first — what the web chat draws as "Artifacts in this conversation". The live `assistant_message` frame carries the same two fields.
- /api/chat/sessions/{chat_id}/permanent — `DELETE`, permanently deletes one
  of the caller's own conversations. Optional `require_archived=true` makes
  the server refuse a conversation that is not archived with a typed `409
  not_archived` (the precondition `agnes chat sessions delete --permanent`
  sends); omitted, a live conversation is deleted, which is what the web
  `/chats` page's own Delete does. The condition is part of the DELETE
  statement, not a check before it, so a restore arriving while the sandbox
  is being torn down loses the race rather than the conversation. A sandbox
  teardown that FAILS answers `409 teardown_failed` and leaves the row in
  place — the row is the only handle on a sandbox that is still running, so
  the call is refused and retryable instead of orphaning it. Which process
  tears the sandbox down is decided by OWNERSHIP, not by what this replica
  happens to hold: a conversation another gateway owns is torn down there,
  forwarded over the coordination channel, and the delete waits for that
  gateway to ACKNOWLEDGE the teardown once it has actually run (the routing
  lease is released before the sandbox is destroyed, so its disappearance
  would only say the kill started). An acknowledgement reporting failure, and
  no acknowledgement within the bounded wait, are both `409 teardown_failed`
  with the conversation intact; the body's `reason` names which
  (`remote_teardown_unconfirmed`, `kill_failed`, or
  `coordination_unavailable`, `sandbox_owner_unknown`,
  `sandbox_teardown_failed`). If coordination is configured but cannot be
  reached, ownership is UNKNOWN — not "unowned" — and the delete refuses for
  that reason rather than removing the only row tracking a sandbox that may
  still be running. A PAUSED sandbox holds no routing lease but still holds
  its allocation, recorded on the conversation's own row: "no lease" is
  therefore not "no sandbox", and the delete destroys that allocation first
  (or refuses when no process here can) — the row is what the paused-sandbox
  sweep would otherwise reclaim it by. A deployment with no coordination configured is the
  single-process shape and always takes the local path. No owner means
  nothing is holding it (also the single-process shape) and the delete
  proceeds; a forward that cannot be published, or an owner that does not
  answer within the bounded wait, answers the same `409 teardown_failed`.
- /api/chat/sessions/{chat_id}/pin
- /api/chat/sessions/{chat_id}/prepare
- /api/chat/sessions/{chat_id}/status — `GET`, a best-effort answer to "is an
  answer still being written": `{state, last_assistant_message_id}` with `state`
  one of `running`, `possibly_running`, `uncertain` or `idle`. A busy snapshot
  counts only while fresh; an expired one is `uncertain`, never `idle`, unless a
  newer persisted answer proves the turn ended. Owner or live participant only;
  anyone else, an agent or co-session credential, or a conversation hidden under
  view-as gets `404`. The ticket response carries the same value as `turn_status`.
  With `chat_durable_turns` on, the answer also carries `turns`: every pending
  turn plus the ones named in `turn_ids` (comma separated, at most 20, more is
  `422`), each `{turn_id, seq, state, exec_state, evidence, stop}`. `state` is
  `queued`, `running`, `stale`, `quiescing` or the turn's outcome (`completed`,
  `failed`, `interrupted`, `not_answered`, `stopped`); `stop` is `requested`
  once a Stop was asked for, `confirmed` only when the turn's execution is
  proven over and `unconfirmed` once the bounded retries ran out without proof
  (later proof can still confirm it), else absent. The list is empty otherwise and `durable` is
  absent. `durable` is `true` only for a conversation the server tracks (it has an
  owner record or turns); a conversation started before the switch was enabled
  reports `false` and keeps the plain socket Stop. A
  conversation another server runs, or one whose interrupted sandbox is still
  being stopped, answers `503 chat_owned_elsewhere` or `503 chat_turn_quiescing`
  (with `Retry-After`) wherever a session has to be made live, and closes the
  chat socket with code 1013 and that reason.
- /api/chat/sessions/{chat_id}/ticket
- /api/chat/sessions/{chat_id}/title
- /api/chat/sessions/{chat_id}/turns/cancel — `POST {turn_ids: [1..8 ids]}`
  (`agnes chat stop <chat_id>`), the Stop button for a conversation that may have
  no live socket. Each turn answers `requested` (recorded and signalled, the
  server has no proof yet that its execution is over), `stopped` (proof exists),
  `finished` (it had already ended with proof), `unconfirmed` (the bounded retries ran out without proof; the outcome is kept and later proof can still confirm it) or `not_found` (not a turn of this
  conversation); `202` when any is `requested`, else `200`, plus `poll_url`
  (`GET .../status`, whose `turns[].stop` turns `confirmed`). An executing turn
  that ignores the signal has its sandbox torn down, but only the sandbox it was
  dispatched into and only while the request, the turn and the sandbox still
  match; turns of that sandbox queued behind it end as not answered. With
  `chat_durable_turns` off the signal is sent and nothing is recorded
  (`durable: false`). An empty `turn_ids` (or none) stops whatever turn is
  running, as the socket Stop does, and is accepted only for a conversation
  durable turns do not track (`422` otherwise); it answers `turns: []` and
  `signal`: `delivered` or `forwarded` (`202`, the stop reached the running
  turn), `no_runner`, `not_running` or `not_running_here` (`200`, nothing was running; an idle session is never marked cancelled), or
  `pending_retry` (`200`, the signal could not be sent). Owner or live participant only; anyone else, any
  restricted principal, or a conversation hidden under view-as gets `404`.
- /api/chat/skills
- /api/chat/suggestions
- /api/chat/status/ticket — `POST`, mints the one-shot ticket for the per-user
  session status WebSocket (`WS /api/chat/status/stream`, see `docs/architecture.md`)
- /api/chat/uploads — `POST` records the owning chat (`chat_id`, required)
  so delivery is scoped to it (TEAG-212); the same file name uploaded into
  another chat is a separate file (its own `id` and bytes), uploading it into
  the same chat replaces that chat's file, and `workspace_path` is always the
  sandbox path `uploads/<filename>`; `GET` lists the caller's own uploads
  across every one of their own chats, each with a `conversion` status
  (`pending`, `ready`, `failed`, `refused`, `unavailable`, or `null` when no
  PDF conversion was ever requested for it). A `POST` with `register_as_table`
  requires a `.csv`, `.xlsx` or `.parquet` filename (case-insensitive); other
  extensions answer `422` before the file is saved. A supported file
  that lands but cannot be read as a table still answers `200` with
  the file kept: `table_name` is `null` and `registration_error` says why
  (`agnes chat upload --as-table` exits non-zero on that answer)
- /api/chat/uploads/{upload_id}/attach — `POST`, widens an existing upload's
  visibility into another of the caller's own chats (no file copy); `409` when
  that chat already has a different file of the same name
- /api/chat/{session_id}/fork
- /api/chat/{session_id}/invite
- /api/chat/{session_id}/join-ticket
- /api/chat/{session_id}/leave
- /api/chat/{session_id}/messages

### `/api/agents/{agent_id}/builder/turn` — Agent-builder assistant

The `/api/agents` CRUD this section used to document is gone: `/api/v1/agents*`
absorbed every operation it served and the router was deleted (remediation
Track C, Task C1.2). One route survives under this prefix — the builder's
conversational turn.

`POST /api/agents/{agent_id}/builder/turn` (owner only) runs one turn of the
builder's assistant: it takes the owner's message plus the transcript so far
and the caller's own plugin candidates, and asks the configured LLM for a
configuration patch. When the patch is applied it goes through the same
`PUT /api/v1/agents/{agent_id}` path a hand edit uses — so the
builder-declaration → enforced-scope derivation is identical either way.

The model's proposal is filtered before anything is written: unknown fields,
knowledge/plugin ids outside the caller's own candidate lists, and tones
outside the four the UI offers are dropped, and neither `status` nor the
`*_mode` scope columns are writable from a conversation.

Returns `{reply, patch, agent, suggestions}`. Two optional request fields
serve the builder page's unsaved working copy: `apply` (default `true`) writes
the patch as described above — pass `false` to get the sanitized patch back
**without** writing, in which case `agent` is `null`; and `config`, the
caller's unsaved copy, narrowed to the patchable keys and used only to build
the prompt. With no AI credential configured the endpoint answers
`503 builder_llm_unavailable` and the form stays fully usable by hand.

`POST /api/agents/{agent_id}/builder/engine-reply` (owner only) is the
engine-backed builder's half of the same contract. The `/agents` page
prefers a real chat session on the turn engine (`POST /api/chat/sessions`
with `profile: "agent-builder"` and a `profile_context` of
`{agent_id, config, plugin_candidates}`, opened as the owner on the owner's
default agent — never as the agent being edited); the assistant's reply
streams over the ordinary WebSocket. The assistant hands its configuration
over through the `agent_builder_propose` MCP tool (its one output channel —
the tool posts `{patch}` here under the caller's own credential), or, as the
fallback the profile allows, by ending the reply with a fenced
`builder_patch` block. The page posts each tool call's argument and each final
reply here as `{patch?, text?, config, plugin_candidates}` and the server does
the parsing: `patch` wins over a trailer in `text`, `next_actions` and the
engine's `sources` trailer are stripped, the same sanitizer as the turn
endpoint runs (with `plugin_candidates` omitted — the tool has no picker to
consult — plugin ids pass through for the page's own call to gate), and the
answer is the same `{reply, patch, agent, suggestions, slots, engine}`
envelope with `engine: "engine"` and `agent` always `null` — there is no
`apply` on this path; Save is the only write. When the session cannot be
opened (chat disabled, no chat grant), the page falls back to `builder/turn`.

- /api/agents/{agent_id}/builder/turn
- /api/agents/{agent_id}/builder/engine-reply
### `/api/sharing` — Owner-initiated sharing of Library items

The owner-scoped counterpart to `/api/access` (which is admin-only): the creator
of a Library item may share it with groups they belong to, plus `Everyone`
(workspace-wide). Writes the same `resource_grants` rows as the admin layer.
Shareable resource types are `collection`, `corpus_file`, `agent`, and
`data_app` (the resource id is the app's slug) — skills are excluded because
an approved store entity is already readable by every authenticated user.

**CLI/MCP (`data_app` resource type only, TCRD-291).** `agnes app share
<slug>` with no flags prints the current state (visibility + resolved group
names); `--group NAME [--group NAME ...] [--everyone] [--private]` sets the
desired END STATE, replacing the whole audience rather than adding to it —
`--group` accepts a group name (case-insensitive) or id, `--everyone` adds
the `"everyone"` sentinel, `--private` clears sharing (`group_ids: []`) and
is mutually exclusive with `--group`/`--everyone`. MCP: `data_app_share_get`
(read) and `data_app_share(slug, groups, everyone)` (write) mirror the same
two calls — `data_app_share_get` additionally resolves `GET /api/sharing/groups`
so its `groups`/`available_groups` fields carry names, not just ids. Other
resource types (`collection`, `corpus_file`, `agent`) stay REST/web-only —
see the reasoning in `tests/test_documentation_api_triple_surface.py`.

**Track C6 — agent-sharing needs admin approval (Postgres-backed instances).**
A user may build agents freely, but when a NON-ADMIN actor shares an `agent`
with a group it has not already reached, the grant is not written
immediately: it is queued in `share_requests` and `PUT /api/sharing/agent/{id}`
answers `202` (not `200`), with `pending_group_ids` naming what's awaiting a
decision. An admin actor (regardless of who owns the agent) and any un-share
(revoking a group) both stay instant and answer `200`, matching every other
resource type. `GET /api/sharing/agent/{id}` always echoes the current
`pending_group_ids` so a page reload still shows "pending approval". The
queue (`share_requests`) is Postgres-only (A3 ratchet) — see
`/api/admin/share-requests` below — but sharing itself never regresses: on a
DuckDB-backed instance the approval step simply isn't active, so a
non-admin's agent share falls back to the pre-C6 instant grant instead of a
`501`. Only the admin queue endpoints answer `501` there.

A group the caller leaves out of `group_ids` while its request is still
pending **withdraws** that request (`share_requests.status = 'withdrawn'`, the
requester recorded as `decided_by`), so unticking a "waiting for approval"
group in the dialog takes the ask back. Re-sending a group that is already
pending is not a new request and does not turn the answer into `202`. The
owner's web door is `/agents` (card menu and builder header, TEAG-292); the
approver's is `/admin/agents`, where each request sits on its agent's row.
`GET /api/v1/agents` carries `card.sharing` (`visibility`, `groups`,
`pending`, `rejected` — audience names — and `approval_required`) on rows the
caller owns only, never on an agent shared with them. `rejected` lists groups
an admin declined in the last 14 days that the owner has not seen yet.

For an `agent`, `GET /api/sharing/agent/{id}` also returns `declined`: one
entry per unseen decline (`group_id`, `decided_by_name`, `decided_at`,
`note`). `POST /api/sharing/agent/{id}/declines/seen` (owner only; `404` for
anyone who may not manage the agent, `{"acknowledged": 0}` for an admin who
is not the owner) marks them seen, which clears them from `card.sharing` and
from the next `GET`. It answers `{"acknowledged": n}` and is audited as
`share_request.acknowledged`. Every approve or decline is sent to the
requester by email and their linked Slack or Telegram, as artifact access
requests are. An admin grant to a group with a pending request — on
`/admin/access`, `agnes admin grant`, or an admin's own share — approves that
request rather than leaving it open.

**`artifact` — the artifact-live-data audience rule (wave 2 Task 4).**
When a `artifact`'s live data is `shared` (see `/api/artifacts` above),
`PUT /api/sharing/artifact/{id}` refuses (`409 audience_exceeded`) a
`group_ids` set the backing service account's `artifact_audience` does not
fully cover — the same check `PUT .../data-settings` applies from the
settings side. The refusal names `uncovered_groups`, `uncovered_people` and
`owner_uncovered`, with the ways out in `hint`. Only what a request adds is
judged: `remove_group_ids` (artifacts only) removes groups on both grant
layers — also one outside the caller's own groups that an Admin or a
previous owner added — and is never refused (`422 conflicting_group` when
the same group is also kept). Every successful artifact share (levels
included) bumps `share_generation`, invalidating outstanding data tokens.
Artifacts are never granted through `POST /api/admin/grants`
(`422 use_artifact_sharing`). `GET /api/sharing/groups` never offers the `Super Admin` system group, and a share into it is refused like a share into any group the caller may not use.

- /api/sharing/groups
- /api/sharing/{resource_type}/{resource_id}
- /api/sharing/{resource_type}/{resource_id}/declines/seen

  **`artifact` — sharing with people.** For `artifact` only, the PUT also takes
  `users: [{email, level}]`, the desired end state of the direct (per-person)
  grants (`level` is `read`/`contribute`/`manage` or `reader`/`commenter`/
  `editor`), and `GET`/`PUT` return `users: [{user_id, email, name, level}]`.
  Omitted `users` leaves people untouched; `[]` removes every direct grant. For
  an artifact an omitted `group_ids` leaves group sharing untouched too — send
  `group_ids: []` to clear groups on purpose; every other resource type still
  reads an omitted `group_ids` as empty. An email that is not an active human
  account answers `422 {"error": "unknown_user", "email": ...}` (the owner in
  the list is a no-op), and a person the live-data account does not cover is
  refused with `409 audience_exceeded` carrying `uncovered_people:
  [{user_id, name}]`; removing such a person is always allowed. A request that
  leaves groups and levels untouched checks only the people it adds or raises,
  so a stored group or person the account no longer covers does not block it.
  Group grants,
  levels, direct grants and the `share_generation` bump commit in one
  transaction, under the artifact's reach lock that ownership transfer takes
  as well. The audit row (`artifact.share.update`) records `user_ids` and
  `removed_user_ids`.

  **CLI/MCP — sharing with people.** `agnes artifact share <id> --user EMAIL
  [--level …] [--user EMAIL ...]` and `--remove-user EMAIL [--remove-user
  EMAIL ...]` (both repeatable) do a GET → modify `users` → PUT with `users`
  only, leaving group sharing untouched; the existing `--group`/`--remove`
  still touch only groups. No-flags `agnes artifact share <id>` lists people
  alongside groups. MCP `artifact_share(artifact_id, group_id=None, level=
  "read", users=None)` and `artifact_unshare(artifact_id, group_id=None,
  users=None)` take an optional `users` (list of emails) alongside the
  existing `group_id`, and `artifact_share_get` returns `users`.

  **Audience.** `GET /api/sharing/artifact/{id}` adds `audience`: `everyone`
  when the artifact's own settings (`visibility=instance` with
  `instance_audience=everyone`) let every signed-in account open it,
  `public_link` when it has a public link (password and external-access gates
  apply), else `null`. `visibility` is `workspace` for `everyone` whether or
  not groups are also granted; a public link never makes it `workspace`.
  `agnes artifact share <id>` and MCP `artifact_share_get` show it.

### `/api/admin/share-requests` — Agent-sharing approval queue (Track C6, PG-only)

These endpoints are NOT gated by `features.store_moderation_enabled` — that flag
hides the `/admin/store` WEB PAGE (off by default). The queue's web home is
`/admin/agents`, which renders every pending request on its agent's row with
Approve / Reject regardless of that flag; the admin home's "Agent shares to
approve" card links there. See [feature-flags.md](feature-flags.md).

Every route requires admin. `GET` lists queued requests, optionally filtered by
`resource_type` / `resource_id` and by comma-separated `status`
(`pending`/`approved`/`rejected`/`withdrawn`; omitted returns every
decision, newest first — the queue doubles as its own audit trail). Each row
carries resolved display fields (`resource_name`, `requested_group_name`,
`requested_by_email`) alongside the raw ids. `PATCH /api/admin/share-requests/{id}`
takes `{"decision": "approve" | "reject", "note"?: string}` (`note`, at most
500 characters, is the reason the requester is shown) — the decision rides in the body
rather than a verb path segment, the same shape as
`PATCH /api/v1/agents/{agent_id}/memories/{memory_id}`'s `{"action": ...}`
(`tests/test_api_design_rules.py::test_no_new_verbs_in_path` forbids a new
verb segment in a path). `decision: "approve"` writes the grant via the same
`resource_grants_repo().ensure_grant` the admin-curated `/admin/access` layer
uses — an approved share reaches the grantee through the identical mechanism
the shared-agent runtime already honors — and marks the request `approved`
with `decided_by`/`decided_at`. `decision: "reject"` leaves no grant and marks
it `rejected`. An unrecognized `decision` is `400`. The PATCH is a clean `404`
on an unknown id OR a request that was already decided (an atomic
`WHERE status = 'pending'` guard — a double-click can never double-write the
grant or flip an already-decided verdict). Every decision writes an
`audit_log` row (`share_request.approved` / `share_request.rejected`).
PG-only (A3 ratchet): on a DuckDB-backed instance every route here answers
`501 requires_postgres_backend`. Web-only by design — see the triple-surface
ratchet's `_SHARE_REQUESTS_ADMIN_REASON` for why no CLI/MCP vocabulary was
added.

- /api/admin/share-requests
- /api/admin/share-requests/{request_id}

### `/api/collections` — File collections (bring-your-files)

The two **preview** endpoints back the Library's file-preview modal.
`…/preview` answers "what should the viewer show?" — `kind` is `image` /
`pdf` (fetch `raw_url`), `text` (source for textual uploads, otherwise the
text ingestion extracted, capped to a glance and flagged `truncated`), or
`none` with a `reason`. `…/raw` serves the file's original stored bytes. The **closed** set of
browser-renderable types (PNG/JPEG/GIF/WebP/PDF) is returned inline so the
modal can draw it; every other format (docx, xlsx, pptx, csv, zip, eml, an
uploaded `.html`, …) and any request with `?download=true` is returned as
`Content-Disposition: attachment` with a sanitized filename. The media type is
pinned server-side from the extension (active content such as HTML, SVG and XML
is `application/octet-stream`) plus `nosniff`, so an upload can never execute
inline on this origin. A row with no stored blob is `404 file_blob_missing`.
CLI: `agnes collections download <collection> <file> [--out PATH] [--force]`;
no MCP tool (a byte stream has no JSON analogue — agents read the extracted
text through `…/preview`). Both read-gate on the parent collection's access OR a
grant on the `corpus_file` itself, so a file shared out of a folder stays
viewable by the person it was shared with.

Uploading (`POST .../files`) returns one `{file_id, filename, path,
processing_status, …, claims_purged}` per file. `claims_purged` (spec §8) is
the count of fact-graph claims dropped for that file because its content
changed in place (§6) — 0 for a brand-new file, an unchanged-content resync
or rename, or when the `facts` flag is off — so a producer's ingest
idempotence can tell "content changed, re-ingest is genuinely needed" apart
from "already shipped". The optional `source_stable_ids` field refuses any
value matching the RESERVED zip-bundle member-anchor shape
(`cf_<hex>!<member path>`, only `ingest_bundle` may mint one) with a `400`
(`reason: "reserved_source_stable_id"`) before any file in the batch is
stored — otherwise a caller with mere collection READ access (enough to see
a real member's id and filename in this same listing) could re-upload an
unrelated file under a member's own anchor and have it silently resolve to
(and overwrite) that member's row.

**Listing files is paginated.** `GET .../files` answers
`{files, total, limit, offset}` — `limit` defaults to **25** and clamps to
`1..200`, `offset` clamps to `>= 0`, and neither is ever a `422`: the web
page builds these query strings itself and a validation error would break its
own pagination links. `total` is the count AFTER the filters below and BEFORE
`limit`/`offset`, so a caller paging a search can trust it as the number of
matches rather than the collection's size. `GET /api/collections/{collection_id}`
applies the same cap to its inline `files` and reports `files_total` +
`files_truncated`, so a reader can tell "this collection has 25 files" from
"this is the first page of 3000". **This is breaking** for a caller that
assumed either list was complete.

`q` filters by **case-insensitive substring** over `filename` and `path`, with
LIKE metacharacters escaped so `report_v2` does not also match `reportXv2`.
Note the deliberate difference from `GET /api/collections/search`, which
searches document *contents* whole-word with no wildcard: `q=smlou` finds
`smlouva.pdf` here and finds nothing there. `status` filters on an exact
`processing_status`. A blank `?q=` or `?status=` — what an HTML form sends for
an unset optional — means "no filter", never "match nothing". `order` is one
of `newest` (the default here) / `oldest` / `name` / `size`; an unrecognised
value falls back to `oldest` rather than erroring. Every ordering carries an
`id ASC` tie-break, because files uploaded in one batch share a `created_at`
and without it a page boundary would repeat or skip rows.

**`GET /api/collections/search`** accepts `q` of at most 2,000 characters; a
longer query answers `422` validation error before ranking. It ranks chunks with a server-side cap
(`collections.search_max_chunks`, default 25000) on how many chunks of the
caller's accessible collections a single request may rank — the point
`scripts/bench_retrieval.py` measured at ~371 MB peak RSS. It composes with
`knowledge.retrieval.max_candidate_chunks` (below): candidate selection
always runs in SQL under the smaller of the two, so with the defaults this
cap never binds. When the bounded candidate fetch fills its cap the response
carries `truncated: true` plus `truncated_cap` (and the additive
`candidates_capped: true` — the same event under both names); a query with
no usable (non-stopword) term to narrow by that still fills the cap is
refused with a typed `422 search_query_too_broad` rather than ranking an
arbitrary slice of the corpus. A search-backend outage (a database-side
memory or operational failure) answers a typed `503 search_unavailable`
instead of an anonymous server error.

**Editing a collection** (`PATCH /api/collections/{collection_id}`) changes
its `name`, `slug` and `description` — the files inside are untouched. The
gate is **owner-or-admin**, not every grant-holder: a group grant conveys
reading, and renaming somebody's collection out from under them is not a
read. Fields are read by PRESENCE, so `{"description": null}` clears the
description while a request that omits `description` leaves it alone; sending
no known field is a `400` (`collection_nothing_to_update`) rather than a
silent no-op. A renamed collection **keeps its slug** — the slug is its
`/library/{slug}` URL, and re-deriving it from the new name would break links
already handed out — so pass `slug` too when the URL should follow. A slug
collision is `409 collection_slug_conflict:<slug>`, and a **source-managed**
collection (fed by a connection's confirmed scope) is refused with the same
typed `409 collection_source_managed` the upload path uses: its name comes
from the source scope, so an edit here would be reverted by the next sync.
A `description` of more than 2,000 characters is a `422` on both `POST /api/collections` and this `PATCH`, the same limit the Library edit form applies; a description stored before the limit existed is left as it is until it is edited.
CLI: `agnes collections edit <id> [--name] [--description] [--slug]`. MCP:
`collection_update` (metadata only — creating, uploading into and deleting a
collection are deliberately absent from the agent surface).

**Search over large corpora is bounded** (P0 OOM fix, 2026-09):
`GET /api/collections/search` and `GET /api/knowledge/search` never load
more than `knowledge.retrieval.max_candidate_chunks` (default 5000)
candidate chunk rows before ranking — a caller with a wide grant (an admin,
or a group spanning many collections) used to load every chunk in every
accessible collection first, which OOM-killed the process on a large corpus.
Candidate selection now runs in SQL: Postgres full-text search
(`to_tsvector`/`plainto_tsquery`, `'simple'` config), ranked and `LIMIT`-ed;
the DuckDB app-state backend (frozen, never reaches this scale) uses a
plain `ILIKE` prefilter instead. The response carries an additive
`candidates_capped: true` when the bound was actually hit — read/write
semantics and RBAC are otherwise unchanged; see
`src.ingest.retrieval.search`'s docstring for the full design and its
documented trade-off (a query with literally no shared vocabulary in any
candidate's body text can no longer be found by embedding similarity alone
once a corpus exceeds the cap — the filename fallback has its own,
separate bounded path and is unaffected). The backing GIN index
(migration `0101_corpus_chunks_fts_index`) is skipped at migration time on
a table over 1,000,000 rows to avoid a long lock during startup; see that
migration's docstring for the `CREATE INDEX CONCURRENTLY` statement an
operator must then run out-of-band. Full-text search works without the
index either way, just via a slower sequential scan. Ranking reads a stored
tokenized copy of each chunk (`corpus_chunks.tsv`, migration
`0114_corpus_chunks_tsv`, written on every insert) rather than re-tokenizing
the text per matched row; on a table over 200,000 rows that migration adds
the column but leaves populating existing rows to
`scripts/backfill_corpus_chunks_tsv.py` (batched, idempotent, run off-peak —
see `docs/migrations.md`), and until then those rows rank through a per-row
fallback — slower, identical results.

The MCP tools `collections_search`, `knowledge_search` and `collection_file_read` add `untrusted: true` and a `notice` to their results. Search prose and nonempty file text are wrapped in nonce-delimited untrusted-content fences after truncation; the search output budget includes the fences. File offsets and `total_chars` continue to count the original text. REST search and preview responses retain their plain text.

`…/files/{file_id}/preview` returns one file's text a page at a time.
Optional `offset` (characters, default `0`) and `limit` (default and maximum
20 000; both clamped, never a `422`) select the page; the response echoes the
`offset` it used and adds `next_offset` (`null` when the page reaches the end
of the text) and `total_chars`, while `truncated` means "this response is not
the end of the text". Chain `offset=next_offset` until it is `null` to read
the whole file — that is what `agnes collections cat` and the
`collection_file_read` MCP tool do. The per-call cap is the guarantee that one
read cannot flood a context window; paging is how the rest is reached. A
plain-text upload is read from disk up to 512 KiB: `total_chars` counts that
window, and when the file continues past it the last page still says
`truncated: true` with no `next_offset`.

`POST …/files/{file_id}/publish` (spec 2026-09-15) is the Library file
detail page's "Publish" action: reads the SAME blob `preview`/`raw` do,
refuses anything that is not `.html`/`.htm`/`.md`/`.markdown` (`415`), and
calls the Artifacts service to create a new artifact whose version 1
is that file's content — see `/api/artifacts` above for the response
shape and error codes. `403` when the caller has no personal account (a
restricted principal cannot own an artifact).

`POST …/folder-reindex` (Folder Reindex, #3622) queues a reindex of one
SharePoint folder of the collection, apart from the connection's background
sync. Body `{path}` — the folder's drive-relative path as the collection shows
it in file paths — or `{link}`, a SharePoint URL to the folder (address bar or
"Copy link"); exactly one, plus `confirm_large` (default `false`). A `link` must be `https` on the host of a drive that
feeds the collection, is resolved with Graph `/shares/{token}/driveItem`, and
works for a folder the collection does not show yet. Any reader of the collection may call it (under the Document
read model, only one who can also open the folder; see below); the caller must
also be able to read every collection the folder's files are routed to. It
answers `202 {job_id, state, path, files_in_folder, size_level}` (no `path` under the Document read model) — `size_level` is
`null`, `notice` (over 5,000 indexed files) or `warning` (over 50,000), and
`files_in_folder` is capped at 50,001. A folder over 5,000 indexed files with
`confirm_large` false queues nothing and answers `409 {"error":
"folder_is_large", path, files_in_folder, size_level}` (no `path` under the Document read model); the caller asks the
person and repeats the request with `confirm_large: true`. Every refusal (a path the collection
does not show, an anonymised or ambiguous source, an excluded subtree, a
folder routed to another collection, a destination the caller cannot read,
under the Document read model a folder the caller cannot open)
is the same `404 {"error": "folder_not_reindexable"}`, so the endpoint cannot
be used to probe for folders; the reason goes to the server log. An agent
principal is authorized through its own effective scope for every destination
collection, and the audit record names the agent; `403` for a co-session or
data-app viewer principal, `502 sharepoint_unavailable` when Graph does
not answer, `501` on the DuckDB app-state backend. A second request for the
same folder while one is queued or running returns that job.
`GET …/folder-reindex/{job_id}` reports `state` (`queued`/`running`/`done`/
`failed`), `counts` once done (`files_seen`, `files_indexed`,
`files_unchanged`, `files_failed`, `files_removed`), `error` when failed —
a fixed code, never the server's error text: `folder_moved`,
`destinations_changed`, `access_revoked`, `scope_gone` or `reindex_failed` —
and `up_to_date_as_of`: the start of the latest
connection sync that covered the folder's Scope without an error for it, or
of the latest clean reindex of the folder or a folder above it.

- /api/collections
- /api/collections/search
- /api/collections/{collection_id}
- /api/collections/{collection_id}/files
- /api/collections/{collection_id}/files/{file_id}
- /api/collections/{collection_id}/files/{file_id}/move
- /api/collections/{collection_id}/files/{file_id}/preview
- /api/collections/{collection_id}/files/{file_id}/publish
- /api/collections/{collection_id}/files/{file_id}/raw
- /api/collections/{collection_id}/files/{file_id}/reingest
- /api/collections/{collection_id}/folder-reindex
- /api/collections/{collection_id}/folder-reindex/{job_id}

Under the Document read model the caller must also be able to open the folder in SharePoint (the ACL Set of the folder's nearest ACL root is readable for them; a grant on one file does not count), and the worker checks it again when the job runs. In that model the 202, 409 and status answers carry no `path`, the status counts only files the caller may read (from the job's recorded file ids, so two callers of one job see their own counts; removed files count 0), and a finished job answers `permission_check: "waiting"`: reindexed files stay hidden until `sp-delta` verifies their ACL Bindings. Under the Collection read model the answers are unchanged.

### `/api/graph` — Node graph over Collections

Typed subjects (facts/edges) extracted from Collections documents, each
claim carrying its evidencing document, a verbatim quote and a date. Behind
the `facts` feature flag (off by default; `404` on the whole router when
disabled) and Postgres-only (A3 ratchet — a DuckDB-backed instance answers a
typed `501`). See
`docs/superpowers/specs/2026-08-27-fact-graph-over-collections-design.md`.

**Read surface** (build order steps 2+3+6) — any authenticated caller, no
admin gate; visibility is enforced entirely server-side, per caller, from
readable collection grants (§4/§5). `search` and `neighbors` project
attributes and traverse edges from readable claims only; `claims` returns
the caller's readable evidence for one subject, `404` (never `403`) when it
does not exist or has no readable claim. `search` also accepts an OPTIONAL
`q` — a free-text name lookup matched against `node_aliases.natural_key`
ONLY (never a claim's quote or attrs, so it cannot reopen the §5 attribute
oracle): the query is normalized (casefolded, spaces -> hyphens) and matched
as a substring — except that a normalized `q` under four characters must
start a name token of the alias slug (`llr` matches `llr-corp` and
`acme-llr`, not `fullrange`), because a 2–3 character fragment is a
substring of a large share of any real alias set — filtering candidates
before `limit` applies, then ranked — an exact match on the alias's slug
first, a prefix match second, any other match last (no `pg_trgm`/extension
similarity ranking; this schema does not enable one). The candidate set a
`q` search ranks is bounded (500 readable name matches per call, selected
in rank order so the page is always the best-ranked visible matches); when
more readable names match than that, the response carries the additive
`candidates_capped: true` — narrow `q` or add `type` rather than reading the
page as complete; visibility and attribute `filters` are evaluated after the
cap, so a capped page can be short or empty while matches exist beyond it,
and `filters` alone cannot widen it. `limit_applied` keeps its own meaning
(the caller's OWN visible set exceeds `limit`). A search that outlives the server's statement
timeout answers `504 {"reason": "facts_search_timeout", "hint": ...}` with
the next step (narrow `q`, add `type`, lower `limit`), never the raw
database error. `POST /api/graph/edges` and `GET /api/graph/{subject_id}/claims`
answer the same way, with `facts_edges_timeout` and `facts_claims_timeout`,
and the `graph_edges` and `graph_claims` MCP tools raise that hint as the
tool error. All three request models are `extra="forbid"`
— an unrecognized field `422`s rather than being silently ignored. Triple-
surface: `agnes graph search|neighbors|claims` (CLI; `search` takes an
optional second positional `[query]` for `q`) and `graph_search`/
`graph_neighbors`/`graph_claims` (MCP foundation tools) call the same
repository directly — facts have no local scope, so every result is labeled
`[server]` on the CLI's stderr, a deliberate deviation from the `--scope
auto|local|server` convention (spec §12).

**Relationship-shaped read** (TCRD-295) — `POST /api/graph/edges`
`{edge_type, src_type?, dst_type?, src_id?, dst_id?, limit≤100,
extend_edge_type?, extend_from: "src"|"dst", include_claims≤3}` lists every
visible edge of ONE type with both endpoints as full subjects, optionally
following a second type one hop from each edge's `extend_from` endpoint —
"which X relate to which Y" in one request instead of one `neighbors` call
per root. Same gate as `neighbors`, all in SQL before `LIMIT`: the edge needs
its own readable claim (or a `revealed` correction), BOTH endpoints must be
independently visible, and `truncated.result`/`truncated.extension` are the
caller's own shortfall, never a grant signal; an unknown type and an
unreadable one both answer with an empty page. Response `{"nodes": [...],
"edges": [{id, src, dst, type, attrs, claims?}], "truncated": {result,
extension, claims}}`. `include_claims=k` (also on `search` and `neighbors`)
attaches the k newest readable claims inline per subject/edge — computed
after audience-variant dedup with `claims`'s revealed/opaque-document rules,
quotes capped at 400 characters (`quote_truncated`), under a per-response
budget (`truncated.claims` / `claims_truncated`). `GET /api/graph/{id}/claims`
now takes `?limit=` (default 25, max 200), returns claims newest first and a
`limit_applied` flag computed from the caller's own readable set. CLI:
`agnes graph edges <edge_type> [--src-type] [--dst-type] [--src] [--dst]
[--extend <type>] [--extend-from src|dst] [--claims K] [--limit N]`,
`agnes graph neighbors --claims K`, `agnes graph claims --limit N`. MCP:
`graph_edges`, plus `include_claims` on `graph_search`/`graph_neighbors` and
`limit` on `graph_claims`.

**Write surface** (build order step 4) — scheduler token or admin PAT, no
CLI/MCP by design (a pipeline contract, not an analyst command). `ingest`
is the §7.2 protocol: batch caps (≤500 documents, ≤5000 claims/request,
`413`; a single document's evidence alone over the claim cap is a `422`
`document_exceeds_claim_cap`, never split), the verbatim gate (§8, a quote
must be a substring of one chunk of the evidencing document's extracted
text OR of the document's own SERVER-STORED `filename`/`path` — never a
producer-supplied identity string off the wire, which would let a producer
self-certify an invented quote), union vs `full_documents` replace mode,
alias/edge resolution, a `documents[]` entry's OPTIONAL `source_url` (§8/O7,
e.g. the crawler's Graph `webUrl`) persisted onto `corpus_file_sources` for
the citation's "Open in source" link — validated https-only/length-capped,
dropped (never rejects the surrounding claim) when absent or invalid; a
SENT-but-invalid value is itemized on the response's `source_urls_rejected:
[{doc_id, reason}]` (never an absent one), same shape as `claims_rejected`,
`wrong`-correction re-attachment across a subject's delete-then-recreate,
and a post-ingest orphan sweep (zero-claim subjects deleted and counted).
`review_items` mixes two self-describing shapes (a `kind` discriminator on
each) — `possible_duplicate_of` entity-resolution candidates, and (§7.3)
`single_valued_conflict`: a functionally single-valued edge type
(`facts.single_valued_edges` in instance.yaml, default `owned_by`/
`for_client`) whose src carries >1 distinct dst with a live claim — pre-
existing edges included, nothing persisted, so it clears the moment a
dst's claims are gone. Same detection re-runs at read time in
`collection_graph_summary` (surfaced on the collection detail page),
caller-scoped: a dst the caller cannot independently read (its own claim
AND the edge's own claim both readable, the same discipline
`possible_duplicate_of` review items get) never appears. Ingest also emits `attribute_conflict` items (`type` discriminator) when
claims on a subject the batch wrote disagree on one attribute at that
attribute's latest `document_date` (the read projection's rule, so a
disagreement a later dated claim has superseded is not reported):
`{type, subject_id, key, document_date, values}` for a node, and for an
edge the same keys plus `edge_id`, `src`, `edge_type`, `dst` (the producer's
ids, as on `possible_duplicate_of`).
Response is the
run report: `{claims_written, claims_accepted_via_identity,
claims_rejected: [{row, reason}], deferred: [...], subjects_created,
subjects_deleted, corrections_active: [...], review_items: [...]}`.
`claims_accepted_via_identity` is the subset of `claims_written` whose
quote passed the gate ONLY via the document's filename/path — surfaced so
an operator can see how much evidence is filename- rather than
content-grounded (weaker evidence still, per §8's own honesty note that the
gate validates the quote, not the fact). `documents` may be
omitted only when every evidence `doc_id` already resolves through a prior
upload's `corpus_file_sources` mapping — otherwise `400` with the
unresolved ids itemized. A **zip-bundle member is citable exactly like a
top-level file**: `src.ingest.bundle.ingest_bundle` writes each member's own
`corpus_file_sources` anchor at unpack time (`source_doc_id` = the member's
own content `sha256[:16]`, `source_stable_id` = `"<archive
corpus_files.id>!<member path>"`), so a claim referencing that `doc_id`
resolves to the member's `corpus_file_id`, never the archive's — no
`documents[]` entry is required once the archive has been ingested once.
That shape is RESERVED: a `documents[].stable_id` matching it is refused
with a `400` (`reason: "reserved_source_stable_id"`) before any document in
the batch is resolved — the identical guard the collections upload endpoint
enforces on `source_stable_ids` (see the Collections section below); only
`ingest_bundle` may mint an anchor on that shape.
Corrections management
(`PUT`/`DELETE /api/graph/corrections/{subject_kind}/{subject_id}`,
`wrong`/`restricted`/`revealed`, each reasoned and audit-logged) and the
producer export (`GET /api/graph/corrections` — every `wrong` subject's
natural keys, spec §7.4) round out the write surface.

`GET /api/graph/facets` answers "what can I filter documents by" —
`{"facets": {type: [{"subject_id", "label", "document_count"}]}}`, defaulting
to `client`, `industry`, `service_offering` and `doc_type`. The vocabulary
comes from the extraction pass rather than hand-entered tags, so it is
maintained by ingestion. Same gate as `search()`; `document_count` tallies
only documents in collections the caller can READ, and deliberately does not
tally a `revealed` subject's unreadable evidence — a revealed correction
reveals the subject, not the geography of its evidence (§4), and counting
those files would report how many sit in a collection the caller cannot
open. Triple-surface with `agnes graph facets` and the `graph_facets` MCP
tool.

`GET /api/graph/type-map` answers "what is in the graph at all" —
`{"types": [{"type", "count"}], "total", "edge_types": [{"type",
"count"}]}`, both lists ordered by type. Counts run through the SAME
visibility gate as `search()`/`neighbors()` with no `type` filter (shared
via `_visible_nodes_for_corpus_cte(all_collections=True)` and
`_visible_edges_for_corpus_cte(all_collections=True)`, never a second copy
of the rule), so a node type's number is exactly what that caller could
reach through `search(type=...)`, and an edge type's number is exactly what
`neighbors(edge_types=[that type])` could reach from somewhere. A type with
nothing visible to the caller is OMITTED rather than reported as `0`:
absence is deliberately indistinguishable from "no such type in this
ontology", because a `0` would confirm the type exists and that something
occupies it — the aggregate form of the §5 existence oracle. `edge_types`
is the primer a caller should read BEFORE traversing a well-connected node
with `neighbors(edge_types=[...])` — a live-run finding showed that without
a cheap way to learn a valid edge type name (e.g. `in_industry`), an agent
fell back to an unfiltered traversal that returned every relationship type
the node had. Triple-surface with `agnes graph type-map` and the
`graph_type_map` MCP tool.

`graph.library_read_timeout_s` (instance.yaml, seconds, default `20`, read on
every call) bounds each statement of `type-map` (its node count and its edge
count separately) and of `facets`. A statement that outlives it is cancelled by
Postgres and the request answers `504` with `{"detail": {"reason":
"graph_library_timeout", "hint": ...}}`; the MCP tools raise the hint as the
tool error. The value must be a whole number from `1` to `2147483`; a key that
is absent from the resolved configuration, or set to `null` there, means the
default. `/admin/server-config` refuses any other value with `422`; saving
`null` there removes the key from the overlay, so the value from the static
`instance.yaml` applies again, or the default when that has none. An invalid
value that reaches the resolved configuration another way (a hand-edited
overlay or static file) is not replaced by the default: both reads answer `503`
with `{"detail": {"reason": "graph_library_timeout_misconfigured", "hint":
...}}` naming the key, the bad value and the allowed range (the MCP tools raise
the same hint) until an admin corrects it.

Every successful ingest batch also persists a copy of its run report to
`graph_ingest_runs` — written AFTER the ingest transaction commits, so a
report-write failure never rolls back or fails the ingest itself (see
`app/api/graph.py::facts_ingest`). `GET /api/graph/ingest-runs?limit=`
(admin, default `20`, max `200`) lists them newest-first: this is what the
`/admin/data-sources` source card (spec §13.2) reads for its pipeline-strip
counts and per-category error badges — an admin-only, UI-internal surface,
not an analyst query (no CLI/MCP analogue).

- /api/graph/search
- /api/graph/type-map
- /api/graph/facets
- /api/graph/neighbors
- /api/graph/{subject_id}/claims
- /api/graph/ingest
- /api/graph/ingest-runs
- /api/graph/corrections
- /api/graph/corrections/{subject_kind}/{subject_id}

**Collection-stats summary rebuild (TCRD-296 synthesis E.21).** `search`/
`type-map`/`facets`, the Library index's per-collection counts, and the
admin graph-counts card all read candidacy from a maintained summary
(`graph_collection_stats`/`node_collection_membership`/
`edge_collection_membership`) instead of scanning `claims` per request —
kept current incrementally on ingest, and by a scoped recompute on the
delete/reassign/merge/split/consolidation paths (see
`src/repositories/graph_pg.py`'s "Collection stats summary" section). The
Library collection detail page's per-type fact-count breakdown reads a
companion table the same way: `node_collection_type_counts` (TCRD-296 gap
#81), one row per `(corpus_id, type)`, maintained by the SAME writers —
used for an unrestricted (admin) caller only, since a per-caller-narrowed
caller's breakdown cannot be expressed by a per-collection total.
`POST /api/admin/graph/stats/rebuild` (admin) recomputes it from `claims` —
`{"corpus_ids": [...]}` scopes the rebuild to those collections, an absent/
`null` body rebuilds every collection that currently carries a claim (the
one-time backfill an operator runs once after this feature's migration,
which creates the tables but does not backfill them). The same call also
recomputes `node_collection_acl_membership`, the per-SharePoint-ACL-set
fact counts that Library facets and the facet typeahead read in SharePoint
`document` mode. Database triggers keep that table current in the same
transaction as every claim, binding and file change, and its migration
backfills it, so this recompute is only a repair. Response:
`{"collections_rebuilt": n, "acl_membership_collections_rebuilt": m}`. CLI: `agnes admin graph stats rebuild
[--corpus-id ...]`; deliberately not MCP-exposed — an unscoped call
recomputes the whole graph, an operator decision no analyst query needs.

- /api/admin/graph/stats/rebuild

`POST /api/admin/graph/alias-provenance/rebuild` (admin) records which
document each existing alias came from (`node_alias_file_sources`), for
aliases written before alias provenance was kept per document. A document
gets an alias when it has a claim on the entity (as subject or as an edge
endpoint) and exactly one of the entity's aliases was established by the
document's collection and every alias of the entity has a recorded
collection; other pairs are counted as `unresolved`. Body
`{"corpus_ids": [...] | null, "dry_run": false}`; `dry_run` counts without
writing. Every run, dry or not, writes the audit entry
`graph.alias_provenance.rebuild` with `dry_run` in its parameters. Response: `{"collections": n, "rows_written": n, "unresolved": n,
"dry_run": bool}`. It writes only the provenance table, which the
`collection` read model never reads; under `sharepoint.read_model:
document` an alias in a collection holding SharePoint documents is shown
only through a readable document it came from. CLI: `agnes admin graph
alias-provenance rebuild [--corpus-id ...] [--dry-run]`; not MCP-exposed.

- /api/admin/graph/alias-provenance/rebuild

### `/api/connectors` — Connector manifest

- /api/connectors/manifest
- /api/connectors/params
- /api/connectors/{slug}/prompt

`/api/connectors/{slug}/prompt` returns one connector's full setup prompt
(the post-frontmatter SKILL.md body, brand-substituted) for slugs the
manifest lists. Consumed by `agnes tools show <slug>` so the install
prompt can reference connector setup by name instead of inlining every
body.

`/api/connectors/params` serves per-tenant connector params (the
`connectors:` overlay of `instance.yaml`, filtered against the seed
manifest) as plain string values; `agnes init`/`agnes update` write them
to the workspace's `.claude/agnes/.env`. When the operator provisioned a
shared Google Workspace OAuth client, the response backfills
`connector-gws` params including the client-secret value; the legacy
`*_ENV` pointer key is still emitted alongside the value for backward
compatibility with seed skills that read the pointer shape. Overlay keys
win over server-resolved ones.

Because the response carries secret values, it is served only to a
signed-in person's own credential: an interactive browser session, or a
personal access token the person minted for their own CLI (`agnes login` /
`agnes init`, the setup page, `/auth/tokens`). Every other credential gets
`403` — chat sandbox and broker tokens, agent PATs, data-app tokens, MCP
connector tokens, Cowork PATs, the scheduler token, the
`X-StorageApi-Token` header and PATs of service accounts. The CLI treats
the `403` as "skip the `.env`", and the connector-gws skill falls back to
its interactive setup. `POST /cli/auth/rescope-surface` applies the same
rule. The `surface=all` token it mints (`agnes init --as-admin`) stops working
when the personal access token that asked for it, or any token that one was
minted from, is revoked, deleted or expires; its `expires_at` is never later
than the calling token's. A token that is itself the end of a chain of more
than `auth.max_rescope_ancestors` rescopes (8 by default, 0-32, read on every
call) gets `409`; `agnes auth login`, then `agnes init --as-admin`, starts a
new chain.

### `POST /cli/auth/start` and `POST /cli/auth/exchange` — browser sign-in

`GET /cli/auth/start` is the page that asks the signed-in person to approve a
sign-in; `POST /cli/auth/start` (browser session required) mints a 120-second
single-use code bound to a PKCE S256 `code_challenge` and returns
`{"redirect_url": ...}` carrying `code`, `state` and `iss`. The request names
its destination with exactly one of `port` (the CLI's loopback listener,
1024-65535, answered as `http://127.0.0.1:<port>/callback`) or `redirect`
(`"ios"`, the Agnes iPhone app, answered as
`com.keboola.agnes.ios:/auth/callback`). Both, neither or any other `redirect`
value is `400`; the page takes the same two query parameters.

`POST /cli/auth/exchange` with `{"code", "code_verifier", "name"}` trades the
code for a 90-day personal access token and returns `{"token", "email",
"expires_at", "token_id"}`. `token_id` is the token's id, so a client can
revoke its own token with `DELETE /auth/tokens/{token_id}`.

### `POST /auth/tokens` — personal access token

`POST /auth/tokens` with `{"name", "expires_in_days", "ttl_seconds", "scope",
"surface"}` mints a personal access token for the caller's own interactive
session (a personal access token gets `403`) and returns `201` with the token,
shown once. `expires_in_days` defaults to 90 and `ttl_seconds` wins over it;
both are capped at one year, and a token must expire. `scope` is `general`
(the default) or `bootstrap-analyst` (clamped to at most one hour); any other
scope, `telemetry` included, is `400`. CLI: `agnes auth token create`.

### `POST /auth/tokens/telemetry` — telemetry-only token

`POST /auth/tokens/telemetry` with `{"device": "<1-60 printable ASCII characters>"}`
mints a `telemetry`-scoped personal access token for the caller and returns
`201` with the usual token response (`expires_at` is `null`; the token is shown
once). The scope reaches only the OTLP ingest endpoints, so a leaked copy
cannot read data. Minting again for the same device revokes the earlier active
token named `telemetry · <device>`. The device name is stripped of leading
and trailing spaces; a name that is empty after that, or outside printable
ASCII, is `422`. A person may hold at most 20 active telemetry tokens; a
request that would add a 21st for a new device answers `409` and mints nothing
(minting again for an existing device still replaces it). Only a signed-in person's own session or
personal access token may call it: a telemetry token, a service account or any
other credential gets `401`/`403`. Audited as `token.create` with
`{name, scope: "telemetry", replaced}`. CLI: `agnes telemetry enable`; no MCP
tool by design, since minting a credential is never MCP-exposed. This is the
only route a person mints a telemetry token through: `POST /auth/tokens`
accepts only `scope` `general` (the default) or `bootstrap-analyst` and
answers `400` to any other scope, `telemetry` included, whatever the expiry.
A token minted with a personal access token stops working when that token, or
any token that one was minted from, is revoked or deleted, but not when one of
them expires; one minted with a browser session is not bound to it.

### `/api/data-apps` — Hosted data apps control plane

Control-plane REST for hosted user web apps (`data_apps` registry, v96) — a
user-owned app (internal template or external git repo) deployed to a
runtime container and put to sleep after an idle timeout. RBAC: owner,
Admin, or a group holding a `resource_grants` row on `(data_app, <slug>)`
may view; only owner or Admin may mutate. Gated behind
`data_apps.enabled` in `instance.yaml` (404 `data_apps_disabled` when off).
CLI: `agnes app list/show/create/deploy/stop/delete/logs/git-credential`
plus `agnes app draft create/delete`, `agnes app share` (see `/api/sharing`
above), `agnes app set-identity` (below), and `agnes app tables
list/show/declare/append/delete`. MCP tools (list/show/deploy/logs plus the
wave 3B AI-authoring flow, matching the view-vs-mutate RBAC split above):
`data_apps_list`, `data_app_get`, `data_app_deploy`, `data_app_logs`,
`data_app_create_draft`, `data_app_delete_draft`, `data_app_git_credential`,
`data_app_share_get`/`data_app_share`, `data_app_set_data_identity`,
`data_app_tables_list`, `data_app_table_declare`, `data_app_table_append`,
`data_app_table_delete`, plus the ops-parity set `data_app_set_settings`,
`data_app_secrets_list`, `data_app_secret_unset`, `data_app_readiness`,
`data_app_stop` and `data_app_delete` (which needs `confirm_slug` equal to the
slug) — no MCP analogue for create (beyond `data_app_create`), setting a secret
value, reap-idle/compact-tables/rotate-credentials, or for `tables show` (redundant with
`data_app_tables_list`'s per-table stats).

**Data identity (TCRD-291, Postgres-backed instances only).** `data_identity`
on the app row is `"owner"` (default — the app's server-side data calls run
as its creator) or `"viewer"` (narrowed to whoever is currently loading the
app, so a shared app's data access follows the viewer rather than always the
creator). `PATCH /{slug}` accepts `{"data_identity": "owner"|"viewer"}`
(alongside/instead of `description`; `400 nothing_to_update` if the body has
neither) and `GET /{slug}` echoes the current value. A successful PATCH also
returns `{"redeploy": {"triggered": bool, "ok"?: bool, "detail"?: str}}` —
`triggered` is `true` only when the app was already deployed (a data-identity
change takes effect on the running container only after a fresh deploy);
`ok`/`detail` are present only when `triggered` is `true` and mirror the same
runner-outcome pair `POST /{slug}/deploy` reports. PG-only (A3 ratchet): a
DuckDB-backed instance answers `501 requires_postgres_backend` for a PATCH
that includes `data_identity` — a `description`-only PATCH is unaffected.
CLI: `agnes app set-identity <slug> owner|viewer` prints
`Data identity: <value>` plus a `Redeploy: …` line; the friendly PG-only
message is `Requires the Postgres app-state backend…`. MCP:
`data_app_set_data_identity(slug, data_identity)`. A draft inherits its parent app's data identity when it is created and follows later changes to it. Set it on the parent: a direct PATCH on a draft answers `400 draft_has_no_data_identity`, and the per-draft redeploy outcomes of a parent's change are under `redeploy.drafts`.

**Linked (externally-hosted) apps (v108):** a `repo_mode='linked'` row points at
an app running elsewhere via an `external_url`, with no git repo/runtime —
Agnes only catalogs + grants + links it. `GET /api/data-apps?kind=hosted|linked`
filters the list and `q=<words>` finds apps by name, slug, description or owner
(case and accent insensitive, every word must match; MCP `data_apps_list(query=)`,
`agnes app list [SEARCH]`); each entry carries `kind` + `effective_description` (an admin
`description` override wins over the synced one). `PATCH /api/data-apps/{slug}`
sets the description on a linked or a hosted app (owner/Admin only). Triple-
surface: `agnes app list --linked` / `agnes app set-description` + MCP
`data_app_set_description` and the `kind` arg on `data_apps_list`.
A name is trimmed and must be 1 to 100 characters, a description at most 500 (on create, linked create and `PATCH`); a violation answers `422` with `detail.error` `invalid_name` or `invalid_description` plus a `message` and `max_length`. The slugs `detail` and `git` answer `400 reserved_slug`.
Soft-deleted linked rows (upstream app gone) 404 on every by-slug surface but
keep their grants for a lossless re-link.

Linked rows come from two places, and which one a row came from is the
`managed` flag:

1. **Operator-created** (`managed=false`, no `source_ref`) — `POST
   /api/data-apps` with `repo_mode='linked'` and an `external_url`:

   ```http
   POST /api/data-apps
   {"slug": "legacy-bi", "name": "Legacy BI", "repo_mode": "linked",
    "external_url": "https://bi.example.com/", "description": "..."}
   → 201 {"id": "app_…", "slug": "legacy-bi", "kind": "linked",
          "url": "https://bi.example.com/"}
   ```

   This is the path for anything that does not speak MCP — a static site, a
   dashboard, a BI report, a legacy internal tool. `external_url` is required
   (`400 external_url_required`) and must be an absolute `http(s)` URL with a
   host, with no userinfo (`user:pw@`) and no whitespace (`400 invalid_external_url`), since it is rendered as a link; every
   hosted-runtime field is refused by name (`400 linked_app_has_no_runtime`
   for `repo_url`, `repo_branch`, `idle_timeout_s`, `sleep_mode`) — refused if
   *supplied at all*, its own default included, since stating `repo_branch`
   on a linked create is exactly the wrong belief the refusal corrects. On a
   hosted create a non-empty `external_url` is
   `400 external_url_requires_linked`.
   The row has no repo, container, service token, git credential or idle
   reaping — the hosted-only routes answer `400 linked_app_not_hosted` — and
   **no sync ever touches it**: the ingest reconciler's retire sweep is scoped
   to `managed=true`, so an operator's link cannot be soft-deleted by someone
   else's connection going away. `PATCH` and `DELETE` work as for any app the
   caller owns (`DELETE` is registry-only). It counts against the caller's
   `max_apps_per_user` quota like any other app row. Triple-surface: `agnes app
   link <slug> <name> --url <url>` + MCP `data_app_link`.

2. **Ingested** (`managed=true`, `source_ref="<mcp-source-id>:<external-app-id>"`)
   — projected from an MCP source, e.g. a Keboola-platform data app. The
   trigger is not "a source exists and handshakes": the source must have an
   enabled tool registered with `mode='materialize'` and that tool must be
   *explicitly designated as the app lister*, and the projection runs from
   what that run actually wrote. Concretely,
   `POST /api/admin/mcp-sources/{source_id}/materialize` with
   `{"tool_id": "<tool>", "lister": true}` — the `/admin/linked-apps` wizard's
   path — projects the table that tool materialized; a full-source materialize
   (no `tool_id`) projects only a table literally named `keboola_data_apps`. A
   per-tool "Materialize now" without `lister: true` never projects, and
   `agnes admin mcp source test` passing says nothing about eligibility. `no
   materialize tools to run` means the source has no enabled `mode='materialize'`
   tool at all (or the targeted `tool_id` is not one), so there is nothing to
   project from yet. These rows are refreshed (and retired) by the sync; the
   admin `description` override is the one field it will not clobber.

- /api/data-apps
- /api/admin/data-apps/usage — `GET` (admin) → `{apps, total}`: every app on the instance with `owner_email`, `state`, `data_identity`, `last_request_at`, `idle_days` and, for tracked apps (every app while the rollout switch `open_counts` is on), `opens_total` and `opens_unique`, longest-idle first. `GET /api/data-apps?view=instance` (admin; `mine | shared | all`) lists the same apps in the ordinary app shape. CLI `agnes admin apps usage`, MCP `admin_data_apps_usage`.
- /api/admin/data-apps/{slug}/transfer-ownership — `POST {to, confirm_owner_data_access}` (admin): moves a hosted app and its drafts to another active person, drops that person from the collaborators, revokes the app's service token and git credentials, and answers `{slug, previous_owner_email, new_owner_email, drafts_moved, redeploy_required, new_owner_can_deploy}`. `409 transfer_needs_confirmation` while the app runs as `owner` identity and the flag is missing. CLI `agnes admin apps transfer`, MCP `admin_data_app_transfer`.
- /api/admin/data-apps/gc — `POST {idle_days (7-3650, default 90), dry_run (default true), confirm, slugs, delete_tables (default false)}` (admin): lists, or with `dry_run=false` and `confirm=true` deletes, hosted apps idle for at least `idle_days` (basis: last request, else last deploy, else creation), each exactly as `DELETE /api/data-apps/{slug}`; `delete_tables=false` leaves the tables each app collected in the catalog, and each candidate carries its `tables` count. CLI `agnes admin apps gc`, MCP `admin_data_apps_gc`.
- /api/data-apps/compact-tables
- /api/data-apps/reap-idle
- /api/data-apps/rotate-credentials
- /api/data-apps/runner-events
- /api/data-apps/{slug}
- /api/data-apps/{slug}/collaborators
- /api/data-apps/{slug}/deploy
- /api/data-apps/{slug}/deployments
- /api/data-apps/{slug}/deployments/{deployment_id}
- /api/data-apps/{slug}/deployments/{deployment_id}/approve
- /api/data-apps/{slug}/deployments/{deployment_id}/unapprove
- /api/data-apps/{slug}/deployments/{deployment_id}/rollback
- /api/data-apps/{slug}/drafts
- /api/data-apps/{slug}/drafts/{draft_slug}
- /api/data-apps/{slug}/files
- /api/data-apps/{slug}/files/{path}
- /api/data-apps/{slug}/git-credential
- /api/data-apps/{slug}/logs
- /api/data-apps/{slug}/preview-grant
- /api/data-apps/{slug}/readiness
- /api/data-apps/{slug}/secrets
- /api/data-apps/{slug}/secrets/{name}
- /api/data-apps/{slug}/stop
- /api/data-apps/{slug}/tables
- /api/data-apps/{slug}/tables/{table}
- /api/data-apps/{slug}/tables/{table}/rows
- /api/data-apps/{slug}/usage
- /api/data-apps/{slug}/query-cost

**Query cost.** Behind the `data_app_query_cost` rollout switch (off by default; "Track
query cost per data app" in Server settings), every query a hosted app sends through
`POST /api/query` with its service token or viewer token carries `data_app_slug` in
the `params` of its `query.remote` / `query.local` audit row, and its BigQuery jobs carry a
`data_app` label. `GET /{slug}/query-cost?period=` (`today`, `yesterday`, `last_7_days`
(default), `last_30_days`, `last_90_days`; owner, collaborator or Admin, `403` otherwise,
`400 linked_app_not_hosted` for a linked app) returns `{slug, period, since,
until, data_identity, usd_per_tib, summary: {queries, failed, bytes_scanned,
bytes_billed, people, spend_usd}, daily: [{day, queries, bytes_billed, spend_usd}],
by_user: [{user_id, name, email, queries, bytes_scanned, bytes_billed, spend_usd,
share}]}`. `spend_usd` is `bytes_billed` times the price per TiB
(`features.data_app_query_cost_usd_per_tib`, default 6.25), an estimate that only BigQuery
can fill; rows written before the switch was turned on carry no slug. An owner-identity app runs its queries as its owner, so `by_user` holds one
person for new queries; rows from before the identity was switched keep the people who
ran them. Counts cover `query.remote`, `query.local` and `query.internal` rows stamped
with the app; a request the app query cache answers writes no row and is not counted.
`404 query_cost_disabled` while the switch is off. CLI: `agnes app query-cost <slug>
[--period P] [--json]`. MCP: `data_app_query_cost(slug, period)`. Audit read action
`data_app.query_cost_read`.

**Usage statistics (Postgres-backed instances only).** Off by default per
app: the owner or an Admin switches it on with `PATCH /{slug}` `{"usage_tracking":
true}` (audit action `data_app.usage_tracking`; `false` stops recording and keeps
what was recorded; `501` on a DuckDB-backed instance, `400 linked_app_not_hosted`
for a linked app). While it is on, the app proxy records one open when a signed-in
person loads one of the app's pages (a browser navigation, `GET` with
`Sec-Fetch-Dest: document` or `iframe`, or an HTML `Accept` when that header is
absent) and the app answers it with a success. Asset, XHR, polling and websocket
requests, the holding page of a sleeping app, health checks, an in-chat preview
and a draft app record nothing, and a recording failure never fails or slows the
page. A person counts at most once per 15 minutes, as for artifact access
analytics. `GET /{slug}/usage?days=` (1-365, default 30; owner, collaborator or Admin, `403`
otherwise; audit read action `data_app.usage_read`) returns `{slug,
usage_tracking, days, summary: {opens, unique_viewers, last_opened_at}, daily:
[{day, opens, unique_viewers}], viewers: [{user_id, name, email, opens,
last_opened_at}]}`; `daily` has one row per UTC day of the range, zero-filled, and
`last_opened_at` is all-time. Rows keep one aggregate counter per app, UTC day
and viewer, never individual requests, and are deleted with the app. `GET
/api/data-apps` and `GET /{slug}` add `usage_tracking`; the list adds
`opens_total` and `opens_unique` (all-time, `null` unless tracking is on and the
caller is the owner or an Admin). With the rollout switch `open_counts` on, the proxy
counts the opens of every hosted app whatever `usage_tracking` says (`named_opens`
marks those recorded with tracking on): `summary` and `daily` count every open,
`viewers` lists only named ones, and the list returns `opens_total` / `opens_unique`
for every app to every caller who sees it. A signed-in visitor writes the audit row
`data_app.access` at most once per person and app per 15 minutes per server process, on an app subdomain
and under `/apps/<slug>/` alike. CLI: `agnes app usage <slug> [--days N]
[--json]` and `agnes app set <slug> --usage-tracking/--no-usage-tracking`. MCP:
`data_app_usage(slug, days)` and the `usage_tracking` argument of
`data_app_set_settings`.

**Deployment history (Postgres-backed instances only).** Every deploy of a
hosted app - `POST /{slug}/deploy`, a rollback, and the wake-on-request
redeploy of a sleeping `recreate` app - leaves one row, including a deploy that
failed or was refused (the row carries the short `error`). `GET /{slug}/deployments?limit=`
(default 20, max 200, newest first) lists `{id, sha, mode, ref, trigger,
triggered_by, started_at, finished_at, state, error, rollback_of, approval_state, note}`
without logs; `state` is `deploying`, `succeeded`, `failed` or `superseded` (a
later success of the same mode replaced it, or a newer deploy started while
this one was still `deploying`); `trigger` is `manual`, `rollback` or
`wake-redeploy`; `approval_state` is `draft` (every row starts here) or
`final`. `GET /{slug}/deployments/{id}` adds `deploy_check` (a capped
summary of the deploy-time exposure scan) and `log_tail` (the runner's last
lines captured when the deployment finished, capped at 64 KiB); `404
deployment_not_found`. `POST /{slug}/deployments/{id}/approve` marks a
`succeeded` or `superseded` deployment `final` (audited as
`data_app.deployment_approve`); refused with `409 approve_target_not_succeeded`
for one that never succeeded and `409 approve_target_already_final` for one
already approved (an optional body `{"note": "..."}` stores a note while approving).
`POST /{slug}/deployments/{id}/unapprove` sets an approved deployment back to
`draft` (audited as `data_app.deployment_unapprove`); `409
unapprove_target_not_approved` when it is not approved; the currently deployed
version may be revoked, which only removes it as a rollback target.
`PATCH /{slug}/deployments/{id}` with `{"note": "..."}` sets or clears
(`""`) the deployment's free-text `note` (at most 500 characters, else `422
{"error": "invalid_note", "max_length": 500}`; audited as
`data_app.deployment_note` with the note length only); the note survives later
deploys. `POST /{slug}/deployments/{id}/rollback` redeploys that
deployment's sha through the same path as `POST /{slug}/deploy` with `sha`
(trigger `rollback`, `rollback_of` set, audited as `data_app.rollback`); refused
with `409 rollback_sha_unavailable` when the commit is no longer in the app's
repo, `409 rollback_target_not_deployed` for a failed deployment,
`409 rollback_target_not_approved` for a `draft` one, `400 prod_on_draft` for a
draft and `400 external_repo_sha_unsupported` for an external repo. All
these routes are owner/Admin only - a view grantee does not see deploy logs. History
is kept per app up to `data_apps.deployments_keep`
(default 50, editable in `/admin/server-config`) and deleted with the app.
`GET /{slug}` carries `last_deployment` `{id, sha, state, finished_at}` (viewers
get no `id`). A DuckDB-backed instance answers `501 requires_postgres_backend`
on these routes. CLI: `agnes app deployments ls|show|approve|unapprove|note|rollback`. MCP:
`data_app_deployments_list`, `data_app_deployment_get`,
`data_app_deployment_approve`, `data_app_deployment_unapprove`,
`data_app_deployment_note`,
`data_app_deployment_rollback` (requires `confirm_sha`, the target sha prefix).

`POST /{slug}/deploy` fast-forwards the app's internal git repo's
`agnes-live` branch, mints a fresh PAT scoped to `data-app:<slug>` (revoking
the previous one), decrypts the app's stored secrets, builds the runtime
`config.json` + container spec, and hands both to the `apps-runner` sidecar.
A failed runner call sets the app's state to `error` (with the runner's own
message in `state_detail`, which the detail response carries) and returns 502.
`runner.up()` only starts the container, so the deploy then waits for the
container's own healthcheck for up to `data_apps.deploy_wait_seconds`
(default 30, clamped to 0–120, 0 = do not wait) and reports the outcome:
`200 {"state": "running", "ready": true}` when it serves; `202 {"state":
"deploying", "state_label": "deploying", "ready": false}` when it is still starting (the row is left in
`deploying`; `GET /{slug}/readiness` flips it to `running`, and `reap-idle`
marks it `error` if it never does); `502 {"detail": {"error":
"app_failed_to_start"}}` with the app in `error` when the container exited
during the wait. A status probe that cannot be answered counts as still
starting, never as failed. The data-app detail, list and deploy responses also carry `state_label`,
the wording a person should read: `created` -> `not deployed`, every
other state unchanged (`running` appears only once the container is healthy) (the stored `state` is untouched).
CLI: `agnes app deploy <slug> [--wait]` — `--wait`
polls `/readiness` after a 202 and exits non-zero if the app never serves.
The two causes are reported apart, because they send an operator to different
places: `runner_unavailable` means the sidecar never answered — it is down,
unreachable, or slower than the client timeout — while `runner_error: <code>`
means it answered and named the problem (`image_not_found`,
`image_not_allowed`, `bad_runner_token`, `docker_error: …`). Collapsing the
second into the first blames a healthy, responding process; `GET /{slug}/logs`
reports the same pair the same way. `POST /reap-idle` is `require_admin`-gated (the
scheduler's shared-secret token resolves to a synthetic Admin user) and
stops any `running` app idle longer than its own `idle_timeout_s`.

`POST /rotate-credentials` is an admin/scheduler maintenance sweep, scheduled daily at 06:30
in the scheduler's configured timezone. Runtime and container clone tokens expire after
365 days. The sweep redeploys running internal non-draft apps whose credentials are due
within `credential_refresh_days` (default 30), including legacy credentials older than
365 days minus that window. Redeploy clones `agnes-live` and preserves `deployed_sha`;
an app is rotated only while `agnes-live` points at its recorded `deployed_sha`, so a commit
pushed there without a deploy is not shipped by rotation. The check runs just before the
redeploy; a push landing in the seconds between the check and the container's clone is not
prevented, because the runtime clones a branch, not a commit. Linked apps are excluded; drafts and external-repo apps are never
automatically redeployed for rotation, including on a pause wake. A sleeping eligible
pause-mode app renews on wake by redeploy instead of resume. This restarts the app and
loses its in-memory state. Other sleeping apps keep the existing wake flow.
Existing credentials without an expiry remain valid until replaced or revoked.

The sweep takes each app's operation lease, skips busy apps and isolates failures.
Readiness follows deploy: a ready container makes the app `running`, one still starting leaves it `deploying` for the readiness probe or reap-idle to settle, and an exited container records `error`. When a rotation fails, the app stays `running` unless the runner confirms its container is stopped or gone (then `error`), and the next sweep tries again. If the runner replaced the container but its answer was lost, the new credentials are rolled back while the replacement may already use them; the app then fails its Agnes calls until the next sweep redeploys it, or it is marked `error` if the container exits.
The response contains integer counts `rotated`, `skipped_ineligible`, `skipped_busy`,
`failed`, and `warned` (credentials, rather than apps). Each rotated app records
`data_app.credentials_rotate`. Any non-linked app's unrevoked credential expiring within
`credential_expiry_warning_days` (default 14) that was not rotated records
`data_app.credential_expiring` with its slug, token kind, expiry and reason
(`ineligible`, `busy`, `rotation_failed`, or `not_running` for an app that is not running). A running app that is eligible and not yet due is not audited. This sends no notification. Drafts and
external-repo apps need a manual redeploy within the year to retain data access.

`POST /compact-tables` is the same `require_admin`/scheduler shape as
`/reap-idle`, over every declared app-owned table (`data_app_tables`,
task C's write-back path) across every app instead of every running
container: it merges each table's parquet parts older than
`tables_compact_after_hours` into one new `compact-*` part (skipping a
table over `tables_compact_max_bytes` as `too_large`, and one whose lock a
concurrent append already holds as `lock_busy`, rather than blocking), then
runs one `SyncOrchestrator().rebuild()` only if something actually
compacted. A per-table failure is recorded in the response's `errors` list
and never aborts the rest of the sweep, the same shape as `/reap-idle`'s own
per-app fault isolation.

**App-owned files** (`app/api/data_apps_files.py`, Postgres-backed instances
only - a DuckDB-backed instance answers `501 requires_postgres_backend`) let a
hosted app keep uploaded files, such as the images of a content app, in an
object store of its own. `GET /{slug}/files?prefix=&limit=` lists them
(`{files: [{path, content_type, size_bytes, sha256, uploaded_by, uploaded_at,
updated_at, serve_path, url}], count, total_bytes}`; `limit` 1-1000, default
200). `PUT /{slug}/files/{path}` uploads or overwrites one file: the request
body is the raw bytes and `Content-Type` its type, answered
`{...metadata, created}`. `DELETE /{slug}/files/{path}` removes it (204).
`{path}` is relative, up to 16 `/`-separated segments of letters, digits and
`._-` (no leading dot, no empty or `.`/`..` segment, 255 characters overall;
`422 invalid_path`). Allowed types are a closed list: PNG, JPEG, GIF, WebP,
AVIF, ICO, SVG, PDF, plain text, CSV, Markdown and JSON (`415
content_type_not_allowed`); the extension must agree with the type and the
bytes must match it (`422 content_type_mismatch`), a missing or
`application/octet-stream` type is inferred from the extension, and an empty
body is `422 empty_file`. Caps come from `data_apps.files_max_file_bytes`
(10 MiB, `413 file_too_large`), `files_max_files_per_app` (1000) and
`files_max_total_bytes_per_app` (1 GiB), the last two answering `413
files_quota_exceeded` with `quota: files|bytes`. The store is
`data_apps.object_store.backend`: `s3` (default; bucket, optional prefix,
endpoint and region, keys in the vault), `gcs` (bucket and optional prefix, the
instance's service account, no key) or `local` (a folder inside `DATA_DIR`,
default `${DATA_DIR}/data-apps-files`); each app's objects are keyed
`<prefix>/data-apps/<app id>/files/<path>`. Without a usable store every route,
`GET` included, answers `503 data_app_files_unavailable` with a `reason`
(`object_store_not_configured`, `object_store_invalid`, `credentials_*`,
`boto3_not_installed`, `gcs_unavailable`, `local_root_invalid`); a failed
store write is `502
object_store_error` and leaves the previous file intact. RBAC is the
app-owned-tables rule: the owner, an Admin, or the app's own `data-app:<slug>`
service token; a viewer principal is refused, and a service token may not
delete (`403 service_token_cannot_delete`). The bytes are served by the app's
own ingress at `GET /apps/<slug>/_files/<path>` (or `/_files/<path>` on a
subdomain), behind the same access check as the app, without waking the
container. Responses carry `ETag` (`304` on `If-None-Match`),
`Cache-Control: private, no-cache`, `X-Content-Type-Options: nosniff` and
`Content-Security-Policy: sandbox`; everything except raster images and icons
is sent as `Content-Disposition: attachment`. Deleting an app deletes its
files; a file the store would not release is swept by the next
`POST /compact-tables` run (`orphan_files` in its answer). Audit actions
`data_app.file_put`, `data_app.file_delete`. CLI: `agnes app files
ls|put|rm`. MCP: `data_app_files_list`, `data_app_file_put` (base64, 2 MiB
cap), `data_app_file_delete`.

**Secrets (write-only).** `PUT /{slug}/secrets` replaces the whole encrypted set
(`{"secrets": {NAME: value}}`, unchanged). The per-key routes are the ones a
UI or an agent-adjacent workflow uses, all owner/Admin only and `400
linked_app_not_hosted` on a linked app: `GET /{slug}/secrets` answers
`{"secrets": [{"name", "updated_at"}]}` - names only, never a value, not even
masked; `PUT /{slug}/secrets/{name}` with `{"value": "..."}` merges one secret
into the set and answers `{"name", "updated_at", "redeploy_required"}`;
`DELETE /{slug}/secrets/{name}` removes one (`404 secret_not_found`) and
answers `{"name", "removed", "redeploy_required"}`. A name is an environment
variable name (`[A-Za-z_][A-Za-z0-9_]{0,63}`, `422 invalid_secret_name`); any
name starting `AGNES_` is the platform's (`422 reserved_secret_name`); a value
is 1 byte to 8 KiB (`422 secret_value_too_large`) and a set holds at most 64
names (`422 too_many_secrets`). The app receives each secret as an environment
variable after its next deploy, so `redeploy_required` is `true` while the app
is running. `updated_at` is `null` for a secret last written by the whole-set
`PUT`. A missing vault key is `409 vault_key_not_configured`. Audit actions
`data_app.secret_set`, `data_app.secret_unset`, `data_app.secrets_list` (names
only, never values). CLI: `agnes app secrets ls|set|unset` - `set` reads the
value from a hidden prompt or `--from-stdin`, never an argument. MCP:
`data_app_secrets_list` and `data_app_secret_unset` only - a vault write is
never MCP-exposed.

**Settings after creation.** `PATCH /{slug}` also takes `idle_timeout_s`
(60-172800), `sleep_mode` (`recreate`|`pause`; anything else is `422 {"error": "invalid_sleep_mode", "valid": [...]}`, on create too) and `files_cache_ttl_s`
(0-86400, `0` = off - the `Cache-Control` max-age the app's own `/_files/*`
route sends for Files-feature content), which apply live and the last of
which needs the Postgres app-state backend (typed `501` otherwise), and `env`
(`{NAME: value}`, merged into the stored set), `unset_env` (`[NAME]`),
`size` (`xsmall`, `small`, `medium` or `large`), which are baked into the
container. `size` is Admin-only (`403 admin_required_for_app_size`; an unknown
name is `422 invalid_app_size` with a `valid_sizes` list) and needs the
Postgres app-state backend (typed `501` otherwise). The classes are fixed in
`src/data_apps/sizes.py`: `xsmall` 512 MiB / 0.5 CPU, `small` 1 GiB / 1 CPU (the
default: an app that was never sized runs with the instance defaults
`data_apps.default_mem_limit` and `default_cpus`, which start at this class), `medium` 2 GiB /
2 CPUs, `large` 4 GiB / 4 CPUs. `GET /{slug}` returns `size` (the effective
class, or `custom` for an app that only carries raw limits set before sizes
existed) and `resources` (`{"memory": "1g", "cpus": 1.0}`) to everyone who can
see the app; `POST /api/data-apps` accepts `size` too, Admin only unless it is
`small`. The response
adds `redeploy_required` (a baked field changed and the app is running) and
`redeploy_required_fields`; the redeploy itself stays an explicit `POST
/{slug}/deploy`. `env` is stored in clear: use it for non-secret configuration
only. Env names follow the secret-name rules (`422 invalid_env_name`,
`reserved_env_name` (which also covers the `HTTP_PROXY`-style names),
`env_value_too_large` over 2 KiB, `too_many_env_vars` over 64); naming the same variable
in `env` and `unset_env` is `422 {"error": "env_unset_conflict", "names": [...]}`. `GET /{slug}` returns the stored env as a JSON-object string in `env` to
the owner and Admins only; every other reader, and the list, get `null`. Audit
action `data_app.settings_update` records old and new values for the plain
fields (a size change records the class it moved from and to) and, for env,
only the key names and a digest. CLI: `agnes app set [--size ...]`, `agnes app
create --size ...`, and `agnes app show` prints `Size: small (1g, 1 CPU)`.
MCP: `data_app_set_settings`. `GET /{slug}/readiness` (`{state, ready}`) has the
CLI `agnes app readiness` and the MCP tool `data_app_readiness`; `POST
/{slug}/stop` the MCP tool `data_app_stop`; `DELETE /{slug}` the MCP tool
`data_app_delete(slug, confirm_slug)`, irreversible.

`POST /{slug}/git-credential` returns `{"git_clone_url": "..."}` for the
app owner's repository. The URL depends on the caller, on both this route
and `POST /{slug}/drafts`:

- A chat-sandbox caller (`scope=chat`, or token type `co_session` or
  `agent_session`) gets the credential-free relay URL
  `$AGNES_SERVER_BASE/data-apps.git/<slug>`; no push credential is minted.
  A plain `session` token alone does not select the relay.
- An MCP client connected through OAuth (a connector;
  `typ=session`, `scope=mcp-oauth`, no `chat_session_id` claim) gets
  `<base>/data-apps.git/<slug>` without a credential. Git authenticates over
  HTTP Basic: any username, password = the user's Agnes personal access
  token, optionally stored in a git credential helper. Alternatively, run
  `agnes app git-credential <slug>` in a terminal. Never ask the user to
  paste the token into chat.
- A PAT client (agnes CLI, local agnes MCP server) or browser gets an
  embedded 24-hour push credential (`data-app-git:<slug>`), limited to
  this app's repository. A credential minted by a PAT is revoked with
  that PAT. Kai-engine and sandbox foundation-MCP bridge tokens carrying
  `scope=mcp-oauth` **with** `chat_session_id` also keep this credential URL.

`POST /{slug}/drafts` creates a draft of a prod app on a new git branch —
`ensure_branch` creates the branch on the *parent's* repo (a draft has no
repo of its own, just a `data_apps` row with `is_draft=True` and
`parent_app_id` set). Its `git_clone_url` always targets that parent repo,
using the caller cases above. Drafts
are excluded from `GET /api/data-apps`'s default listing and instead
surface inlined as `"drafts": [...]` on the parent's `GET /{slug}` detail
response (empty/omitted for a draft's own detail — drafts can't themselves
be drafted from, 400 `parent_is_draft`). `DELETE /{slug}/drafts/{draft_slug}`
tears one down — owner/Admin of the *parent* — via the same teardown as
`DELETE /{slug}` (container stop, token revoke, registry row delete) plus
deleting the draft branch on the parent's repo; 400 `not_a_draft` if
`draft_slug` isn't a draft of `slug`. Deleting a prod app with `DELETE
/{slug}` cascades: any live drafts are torn down first, so a parent delete
never leaves orphaned draft rows/branches/containers behind. `DELETE /{slug}`
also removes the app's declared tables (registry rows, parquet, declarations) so the
slug can be created again and declare the same table; a table that cannot be removed
(for example one that is a data package member) stays and is listed in the audit
row's `tables_left_in_catalog`, and a cleanup failure never fails the delete.
`DELETE /{slug}` also removes the app's git repository and its `(data_app, <slug>)` grants
(a draft teardown removes the draft's own grants and deletes only its branch on the parent's
repository), and `POST /api/data-apps` and `POST /{slug}/drafts` clear
both for the slug they claim, so an app created under a slug that was used before starts
with an empty repository and is shared with nobody. The removal on delete is best-effort: a
failure is logged, a repository left on disk is recorded as `repo_dir_left_on_disk` in the
audit row, and the delete still answers 204; the next create under the slug clears both
again and fails rather than reuse them.
`POST /{slug}/stop` on an app that was never deployed answers `200 {"state": "created"}`
without calling the runner. A runner failure is reported as `502 runner_error: <one
plain-text line, at most 300 characters, HTML stripped>` and the same line is stored as
the app's `state_detail`. `POST /{slug}/deploy` answers `422 {"error":
"invalid_deploy_mode", "valid": ["prod", "dev"]}` for another `mode` and `400 {"error":
"invalid_sha"}` for a `sha` that is not 4 to 64 hex characters, both before any deployment
is recorded. `PATCH /{slug}` with `data_package_ids` answers `422 {"error":
"invalid_data_package_ids", "unknown": [...], "duplicates": [...]}` for empty, repeated or
non-existent package ids. `GET /{slug}/secrets` lists a real `updated_at` for every
secret, whether it was written through `PUT /{slug}/secrets/{name}` or the whole-set
`PUT /{slug}/secrets` (an unchanged value keeps its earlier timestamp).

`POST /{slug}/preview-grant` (wave 3C in-chat preview loop) mints a
short-TTL (30 min) `data-app-preview:<slug>` scoped token in the same
`access_tokens` table (no new schema) and returns it as a `preview_cookie`
Set-Cookie string scoped `Path=/apps/<slug>/; SameSite=Lax; HttpOnly`. Any
caller who can already *view* the app (owner, Admin, or a group grant — the
same predicate as `GET /{slug}`) may request one — unlike `git-credential`,
this is not owner/Admin-only. The ingress proxy's serving path
(`/apps/<slug>/...`) accepts a valid, unexpired preview token pinned to that
exact slug in place of a normal session/PAT; the token is rejected outright
on this JSON control-plane API. Chat-only MCP tools
(`agnes_data_app_preview`/`_refresh`/`_close`/`_credentials`, no REST/CLI
analogue) drive the in-chat split-pane preview iframe on top of this grant.

**App-owned tables** (write-back path, `app/api/data_apps_tables.py`,
`src/data_apps/tables_service.py`) — Postgres app-state only (A3 PG-first
ratchet; a DuckDB-backed instance answers a typed `501
requires_postgres_backend` on every route below). RBAC: owner, Admin, or the
app's own `data-app:<slug>` service token may reach every route except
`DELETE`, which never accepts a service token (`403
service_token_cannot_delete`) — a resource-grants viewer of the app is
refused everywhere here, since this surface manages the app's OWN data, not
read access to it. `PUT /{slug}/tables/{table}` declares a new table
(`{"columns": [{"name", "type"}], "primary_key"?, "description"?}`, 201) or
additively evolves an existing one (200, `columns_added` lists the new
column names) — a type change or column removal fails 409
`schema_incompatible`; `rebuild` is `"ok"` or `"pending"` (the table is
declared, but the master-view refresh failed and is retried by the next
declaration/append on the app or the nightly sweep). `POST /{slug}/tables/{table}/rows` appends
(`{"rows": [...], "idempotency_key"?: "<≤128 chars>"}` — every value a scalar
or null); rows land as an immutable parquet part carrying
`_submission_id`/`_submitted_at`/`_submitted_by` alongside the declared
columns (response `{"table", "rows_written", "part", "replayed"}`; the same
`idempotency_key` on a retry replays the earlier part, `replayed: true`,
instead of appending again; the same key with a different payload is `409 {"error":
"idempotency_key_conflict"}` and writes nothing; a failed counter update withdraws the part
so a retry never duplicates), so the table is queryable
through the normal catalog/`agnes query` path immediately (`query_mode:
"local"`, `server_only: true` — synced server-side, never distributed to
`agnes pull`). `GET /{slug}/tables` / `GET /{slug}/tables/{table}` return the
declaration plus running stats (`row_count`/`size_bytes`/`part_count`) —
never row content. `DELETE /{slug}/tables/{table}` removes the parquet,
`table_registry` row, and declaration (refused with `409 table_in_data_packages`, listing the packages the caller may see, while the table belongs to any data package); an admin may also purge an orphaned
declaration whose app row is gone. Caps (`tables_max_tables_per_app`,
`tables_max_rows_per_request`, `tables_max_bytes_per_app`, etc.) come from
`instance.yaml`'s `data_apps:` block — see `config/instance.yaml.example`.

### `/api/data-packages` — Public data packages

- /api/data-packages/{slug} — readable by an admin on a credential whose
  surface is `all` or by a grant on the package; 403
  `not_shared:data package:<slug>` otherwise. A draft package answers 404 to
  everyone else, as on `/catalog/p/{slug}`.
- /api/data-packages/{slug}/detail — typed JSON sibling of the
  `/catalog/p/{slug}` Jinja/SPA page (#3132), behind the same gate as
  `GET /api/data-packages/{slug}`. `in_stack` is membership in the caller's
  stack (`StackResolver`, so it follows `features.stack_auto_membership`);
  `materialized` is whether `agnes pull` keeps a local copy.
  `exempt:ui_support` audit posture — web-page-only, no CLI/MCP surface.

### `/api/data` — Table data access

- /api/data/{table_id}/check-access
- /api/data/{table_id}/download

### `/api/attachments` — Connector-catalogued attachment binaries

- /api/attachments/{source}/{attachment_id}/download — streams one attachment
  file a connector stored on the server, looked up by id in the source's
  declared catalogue table (`src/attachment_sources.py`; `jira` is the first
  source: the `attachments` catalogue's `local_path`). RBAC is table-level — read access to
  the catalogue table via `can_access_table`, the same gate as the parquet
  download; a catalogue table marked `server_only` refuses with 403
  `attachment_table_server_only`, keeping its binaries on the server just as
  it keeps its parquet. Misses stay distinguishable from denials: 404
  `attachment_not_found` (no such row) / `attachment_not_stored` (row exists,
  no bytes on the server — over-size skip, transform-time miss, or removed
  since; fall back to the upstream system for these) vs the RBAC 403 — and
  both stay distinguishable from malfunctions: a catalogued file the server
  cannot OPEN (permissions/I-O) answers 503 `attachment_unreadable`, never a
  404 that would send callers upstream while the outage looks normal. Every
  fetch, granted or denied, is audited as `attachment.download`. Consumed by
  `agnes attachment get <source> <id>`; no MCP analogue (binary byte-stream,
  mirrors the `/api/data/{table_id}/download` channel).

### `/api/debug` — Debug utilities

- /api/debug/throw

### `/api/desktop/macos/latest` — The macOS app download (user-facing)

The prebuilt Agnes app for macOS that ships inside this server's image (a
Apple Silicon, Intel and light packages around one universal app, macOS 14 or
later, not Developer ID signed or notarized). Off until the `desktop_app_download` switch is on
(`features.desktop_app_download`). A signed-in person's browser session or
their own personal access token; every response, refusals included, carries
`Cache-Control: private, no-store`.

| Condition | `GET /api/desktop/macos/latest` | `GET /desktop/macos/{sha256}/{filename}` |
|---|---|---|
| no credential | 401 | 401 |
| switch off | 404 `desktop_app_download_disabled` | 404 `desktop_app_download_disabled` |
| switch on, the image carries no app (a local or source build, or a release whose macOS build failed) | 200 `available: false`, `reason: "not_bundled"` (`"invalid_metadata"` when the bundled metadata is unusable) | 404 `desktop_app_unavailable` |
| switch on, app present | 200 `available: true` with `version`, `build_id`, `source_sha`, `min_macos`, `variants` (`id` `arm64` / `x86_64` / `lite`, `architectures`, `bundled_cli`, `size`, `sha256`, `filename`, `download_path`) and, for CLIs that predate `variants`, the light package's `sha256`, `size`, `architectures`, `filename`, `download_path` | 200 `application/zip` attachment named by the request; byte ranges supported |
| a digest and file name that are not a pair of this build | — | 404 `desktop_app_build_not_found` |

- /api/desktop/macos/latest
- /desktop/macos/{sha256}/{filename} — a `download_path` from the metadata;
  only a digest and file name pair of the build this image carries is served
  (`Agnes-<version>-macOS-arm64.zip`, `-x86_64.zip`, `-lite.zip`, and the legacy
  `Agnes-<version>-macOS.zip`, which serves the light package), so a download
  started before an upgrade can never receive a different build.

CLI: `agnes desktop download [--to PATH] [--lite] [--arch arm64|x86_64] [--json]`
downloads the package for this computer (an Intel CLI translated by Rosetta on
Apple Silicon counts as Apple Silicon), or the light one with `--lite`, checks
the SHA-256 and size, and only then moves it into place (an existing file is
kept on failure); `--json` reports `instance`, `version`, `variant`, `sha256`,
`size` and `destination`. No MCP tool: installing an app on a person's own computer is
not something an agent can do for them.

### `/api/documentation` — The user guide shipped with the instance (user-facing)

The pages in `app/user_docs/` (the same ones `/documentation` renders), with
the instance's brand and URL substituted. A page whose feature is switched off
on this instance is neither listed nor served (404). Any authenticated user.

- /api/documentation — list in index order; `?q=` (at most 2,000
  characters, 422 above) ranks by match and adds `score` + `snippet`;
  `?limit=` (1–100, default 50).
- /api/documentation/{slug} — one page: `markdown`, `headings`, `url`, plus
  the list fields.
- /api/documentation/api-reference — this API reference itself as one
  Markdown page (`markdown`, `headings`, `url`); unlisted, not in the list
  or the search. 404 when the file is missing from the deployment.

CLI: `agnes docs list [TERM…] [--limit N] [--json]` and `agnes docs show
<slug> [--raw] [--json]`; `agnes docs api [--scope auto|local|server]` prints the API reference — the server's copy, or the one bundled with the CLI when the server is unreachable or older (`--scope local` forces it). MCP: `documentation_search`, `documentation_get` and `documentation_api`.

### `/api/glossary` — Keboola-imported business-term glossary (user-facing)

Read/search over `glossary_terms`, populated by the Keboola semantic-layer
importer (on the `semantic-sources-refresh` sweep) — see
`docs/semantic-layer.md`.
Relevance-ranked search uses DuckDB FTS BM25 with an ILIKE fallback.

- /api/glossary
- /api/glossary/search
- /api/glossary/{glossary_id}

CLI: `agnes glossary search <term> [--limit N] [--json]` and `agnes glossary
show <id> [--json]`. MCP: `glossary_search` — search is the agent-facing path;
`/api/glossary` (the unfiltered list) and `/api/glossary/{id}` have no MCP
analogue by design, an agent looking a term up is searching rather than
paginating a table.

### `/api/health` — Health checks

`GET /api/health` reports `super_admin`: `off` (the switch is off), `on`, `misconfigured` (switch on, no email listed in `access.super_admins`) or `unsupported_backend` (switch on, DuckDB app-state); the last two behave as `off`.

- /api/health
- /api/health/detailed

### `/api/home` — Home page data

What the `/home` page shows the caller: whether they finished setup
(`onboarded`), whether they are an admin, the workspace folder name and
launcher word, whether the auto-mode launch step and the status frame are on,
the operator's overview and the latest news intro as sanitized HTML (empty
when unset), the agent tiles of the setup prompt (`id`, `label`,
`capability`, `hint`, `icon_url`), up to four example prompts built from the
data the caller can query, and the Claude Code setup script (the admin
override from `/admin/initial-workspace` when one is set). Nothing in it is a
secret: the setup code and the login token have their own endpoints. Any
authenticated user.

- /api/home

### `/api/initial-workspace` — Initial workspace (user-facing)

- /api/initial-workspace
- /api/initial-workspace.zip
- /api/initial-workspace/applied

### `/api/kai` — Embedded kai-agent turn engine (host wiring)

Host-side wiring for an embedded `kai-agent` turn engine (`app/api/kai.py`).
Enabled only when `KAI_HOST_JWT_SECRET` is set — every route below `503`s with
`kai_integration_not_configured` otherwise, so an instance that does not embed
the engine exposes nothing.

- /api/kai/sessions — `POST`, ordinary user auth, **no request body**. Creates
  the `chat_sessions` row and returns `{chat_id, token, expires_at}`. `token`
  is the short-lived HS256 session JWT the engine verifies; every identity
  claim comes from the resolved caller, never from the request, so a caller can
  only ever mint a token for themselves. `chat_id` is Agnes's — the caller
  passes it to the engine as `body.id` so the engine's chat row and this
  session share one key (no cross-database join). Signed with
  `KAI_HOST_JWT_SECRET` and stamped with `KAI_HOST_JWT_ISSUER` /
  `KAI_HOST_JWT_AUDIENCE` / `KAI_TENANT_ID`, which must match the engine's
  `HOST_JWT_*` config. Lifetime is 12 h, inside the engine's 24 h `exp` ceiling.
- /api/kai/tickets — `POST`, authenticated by the opaque
  `downstream_credential` carried in that JWT (**not** user auth, and **not** a
  broker ticket — presenting a `main`/`mcp` ticket here is `401
  kai_credential_scope_mismatch`, so a sandbox that captured one turn's ticket
  cannot refresh itself). Called once per turn by the engine's server, never by
  the sandbox. Returns `{"llm": "<ticket>", "otlp": "<ticket>"}` (`otlp`
  carries broker scope `kai_otlp` and is issued whether or not a collector is
  configured), plus `"mcp"` when
  `KAI_BROKER_MCP_ENABLED` is set, and `"git"` (broker scope `kai_git`) when
  the session's agent holds a `git` credential. Minting retires the session's previous
  *egress* tickets only — one live set per chat, while the session credential
  in its own scope survives (the engine has no way to be handed a replacement).
- /api/broker/git/{host}/{owner}/{repo}/{path} — `GET`/`POST`, authenticated by
  a **`git`-scoped** (native relay) or **`kai_git`-scoped** (engine) broker
  ticket. The git broker for agents: git smart-HTTP (`info/refs` GET with
  `service=git-upload-pack|git-receive-pack`, `git-upload-pack` POST,
  `git-receive-pack` POST; `repo` with or without `.git`) relayed to `host`
  (`github.com` only) with the session's agent's own `git` credential attached
  server-side as `Basic x-access-token:<token>`. Streamed both ways, no
  redirects, request body capped at 512 MiB (`413`). `403
  git_credential_missing` / `git_repo_not_allowed` /
  `git_not_available_to_co_session`; audited as `agent.git.fetch` /
  `agent.git.push`. The engine reaches it at `HOST_BROKER_GIT_URL`. Full
  reference: [agent-credentials.md](agent-credentials.md#git-broker).

- /api/kai/mcp — `POST`, authenticated by a **`kai_mcp`-scoped broker ticket**
  (an `llm` ticket is rejected, and so is the native sandbox's `mcp` — see the
  scope split below). Note the asymmetry with the response key: `/api/kai/tickets`
  returns this ticket under `"mcp"`, which is the engine's wire name for it, while
  the broker scope it carries is `kai_mcp`. Forwards the sandbox's verbatim
  Streamable-HTTP MCP request to Agnes's own MCP server under the ticket's
  real identity, and streams the response back chunk by chunk over a real
  HTTP self-call to `AGNES_MCP_INTERNAL_URL` — an in-process ASGI dispatch
  buffers the whole reply and applies no timeout, which would trip the
  engine relay's time-to-headers bound on any slow tool (a Streamable-HTTP
  server may
  answer as SSE). The brokered identity is a short-lived `mcp-oauth` access
  token minted for the ticket's user, so the engine reaches exactly the tools
  and RBAC a Claude Desktop connector would — the broker adds no authority.
  A session bound to a scope-limited agent (or an agent whose session user is
  not its owner) instead gets a registered `agent_session` token: the
  resolver rebuilds owner-grants ∩ agent-scope live per request
  (`AgentPrincipal`), the same narrowed identity the native broker replay
  mints. A co-session is refused (`403 mcp_not_available_to_co_session`)
  rather than resolved to its stored owner. Point the engine's
  `HOST_BROKER_MCP_URL` here and set `KAI_BROKER_MCP_ENABLED`.
- /api/broker/agnes-foundation — `POST`, authenticated by a
  **`foundation_mcp`-scoped broker ticket**, minted per native (`docker`)
  sandbox session next to `main`, `mcp` and `data_apps` and pushed to the
  in-sandbox relay, whose `/agnes-foundation` prefix is the only thing that
  carries it. The route is the native twin of `/api/kai/mcp`: the same
  streamed hop to the Streamable-HTTP foundation MCP server, so a docker
  agent sees the same HTTP foundation tools (`whoami`, …) the `kai-agent`
  engine does, beside the stdio `agnes mcp` server's local tools. No other
  broker or kai route accepts the scope (`401 ticket_scope_mismatch`), and
  `foundation_mcp` is accepted nowhere but here; the `main`, `mcp`, `llm`,
  `kai_mcp` tickets are refused here the same way. The forwarded request runs
  as the chat's own user on the stack data surface (the same `scope=chat`
  identity the `agnes-api` replay uses, so the per-session scan budget and the
  wallet's session resolution apply unchanged); a scope-limited agent session
  runs as its `AgentPrincipal`; a co-session is refused
  (`403 mcp_not_available_to_co_session`). Every `require_admin` route is
  closed to the brokered token — an admin's chat agent gets
  `403 Admin access required` from the `admin_*` tools exactly as the broker
  refuses admin mutations over `agnes-api` and `agnes-mcp`. Not served by the
  Streamable transport: a `GET` or `DELETE` answers `405`, which MCP clients
  accept. Design: [ADR 0012](adr/0012-native-sandbox-foundation-mcp.md).
- /api/broker/otlp/v1/{signal} — `POST`, authenticated by a **`kai_otlp`-scoped
  broker ticket** — the one `/api/kai/tickets` returns under the `otlp` key
  on every turn. `signal` is exactly `traces`,
  `metrics` or `logs` (anything else is `404 otlp_signal_not_supported`). The
  body is the sandbox SDK's OTLP protobuf batch, forwarded under the
  content-export policy to `observability.otlp.endpoint` + `/v1/<signal>`
  through the SSRF-safe client (a public https address, or a private network
  address when the deployment pins the endpoint), with the `otlp/headers` vault row injected
  server-side; the collector's 2xx response comes back as-is, an
  error only as its status code plus `Retry-After` (`502
  otlp_collector_refused` / `otlp_collector_unreachable` when the egress
  guard refuses it or it cannot be reached). Without a collector (the
  endpoint unset, unreadable or refused, or the vault row unreadable or not
  a safe header set) the batch is accepted and dropped: `200` with the
  signal's empty OTLP success response, nothing sent upstream. Batches above
  8 MiB are refused with `413`. This is how the embedded engine's own spans (turn →
  step → tool) reach the same collector as the broker's completion spans —
  see `docs/observability.md`.
- /api/kai/workspace — `GET`, authenticated by the session credential (the
  engine's *server* calls it once per SDK process spawn; the sandbox never
  sees it). Returns `200` with a gzipped tar of the caller's workspace tree,
  or `204` for "no workspace" — the engine treats any other status as a
  failed turn. The tree is the admin-registered Initial Workspace Template
  when one is synced, else the bundled default: `CLAUDE.md`, the org
  `PreToolUse` safety hook, and `.claude/skills/*`. Agnes's own sandbox-image
  build assets (`docker-sandbox/`) are excluded — they
  describe how to build a sandbox, not how to work in one.

  `CLAUDE.md` is the **rendered** Workspace Prompt, not the template's static
  copy — the same document `WorkdirManager` writes over that file when it
  prepares a native chat sandbox, and the same one `agnes init` fetches from
  `GET /api/welcome`, RBAC-filtered for the caller. Two exceptions, both
  inherited from `run_init` rather than specific to the engine: in
  git-template override mode the registered template's `CLAUDE.md` wins
  verbatim (the git override and the admin Workspace Prompt are mutually
  exclusive by design — see
  [initial-workspace-override.md](initial-workspace-override.md)), and a
  co-session gets the un-filtered bundled text, because the rendered document
  describes one identity's reachable tables and skills and a co-session has
  no single one. A session bound to an agent additionally carries the agent
  overlay — the persona `CLAUDE.md` (which replaces the rendered prompt,
  native parity with `WorkdirManager._materialize_profile`), the identity
  skill, and the active memories at `.claude/rules/agent_memory.md`; its flattened
  marketplace components are intersection-filtered for a scope-limited
  agent. The payload is therefore per-session, but stays
  byte-stable for a given session and configuration, which is what the
  engine's re-fetch on every SDK respawn relies on. Per *session* rather than
  per caller because the rendered document carries a date (`{{ today }}` in
  the shipped template), so its clock is pinned to the session's `started_at`
  — otherwise a conversation straddling midnight would rewrite the whole
  sandbox tree over a date string.

The LLM upstream needs no new route: the engine's in-sandbox relay speaks plain
pass-through, which is exactly what `/api/broker/anthropic/{subpath}` already
is. Point the engine's `HOST_BROKER_LLM_URL` at it and the `llm` ticket
authenticates there in its own dedicated `llm` broker scope — **not** the
native sandbox's `main`, which also authenticates `/api/broker/agnes-api` and
would expose the caller's whole non-admin `/api/*` replay surface to the
sandbox. The real credential is injected there, model-gated, budgeted and
metered server-side.

### `/api/knowledge` — Unified knowledge search

- /api/knowledge/search — one query fanned out across document Collections
  (hybrid lexical+vector), corporate memory items (lexical),
  table catalog cards, business metrics and the glossary; typed results
  (`chunk | knowledge | decision | table | metric | glossary | plugin`) with
  citations, RBAC fail-closed per source (an agent or session sees only glossary terms of semantic models it can read).
  `decision` hits are active company decisions in the caller's audience: binding,
  with `id`, `title`, `snippet`, `domain`, `decided_by`, `decided_at`; the full
  record is `GET /api/decisions/{id}`. They are recorded as `retrieved`
  (`company_decision_usage`), and a failing decision leg answers
  `degraded: {"decision": "search_unavailable"}`.
  `knowledge` hits are the memory items that reach the caller and carry
  `revision`; there are none while `corporate_memory_v2.enabled` is off or on
  the DuckDB backend. Every `knowledge` hit carries `origin` and
  `origin_label`: `organisation` / `organisation` for those items, and the
  caller's own Memory Notes as `personal` / `your note` (no `revision`, never
  recorded as retrieved). Notes are searched for the person's own sign-in or
  personal access token (never a connector token, never while an admin views
  as the person), and inside a chat session only when it is a Private
  Conversation on an agent they own; the session's agent notes come back as
  `agent` / `agent note`. A note never reaches another person's search, and
  admins get no exception.
  Params: `q` (required, 1–2,000 characters; longer queries answer `422`
  validation error), `k` (1–50,
  default 10), `client_session_id` (optional, `[A-Za-z0-9_-]{1,150}`, else
  `422`): the Claude Code session the search runs in. `agnes search` and the
  laptop MCP tool send it from `CLAUDE_CODE_SESSION_ID`; the `knowledge` hits
  are then recorded as `retrieved` by that analyst conversation
  (`memory_item_usage`, `source='analyst'`). Honored only on a request
  authenticated with an `Authorization: Bearer` token, never a browser
  cookie, and only while the session's rows belong to the caller (the first
  user to write a session id owns it). A chat sandbox's own session binding
  wins over it. Triple-surface: `agnes search` + MCP tool `knowledge_search`.
  The CLI's scope is `auto` by default (`--scope auto|server|local`; the
  older `--local` is a frozen alias for `--scope local`): the server
  answers, because only it holds the knowledge base, catalog, metrics,
  glossary and plugins, and when it cannot be REACHED the workspace's own
  pulled documents answer instead, with the fallback named on stderr. Any
  HTTP status from the server is an answer, not an outage, so a 401 or 400
  fails rather than silently degrading. Every body carries `source`
  (`server` | `local`) so a `--json` caller can tell which half answered.
  The chunk leg is bounded server-side (`collections.search_max_chunks`,
  see `/api/collections` above); a chunk-engine failure or an over-broad
  query on an oversized corpus degrades that ONE leg to empty (`degraded:
  {"chunk": "search_unavailable"}` + `degraded_note`) rather than failing
  the whole combined search — the other legs keep answering. Every hit also
  carries `open` (spec §5.9): `{"native": {"destination": "library", "key":
  "<kind>:<id>"}}` when the hit's type is a Library kind
  (`app.library_model.LIBRARY_DISPATCH`; today only `plugin` hits qualify),
  else `{"path": "<web path>"}` — a `chunk` hit's own Library file page
  (`/library/{slug}/f/{file_id}`, via the shared `app.library_model.
  library_file_href` builder; falls back to the bare `/library` only when
  its corpus cannot be resolved) and every table/metric/glossary/knowledge
  hit's browser destination, mirroring the rail combobox's `hrefFor`.
  Exactly one of `native`/`path` is present.
- /api/knowledge/artifacts/{corpus_id}/download — streams the per-collection
  `knowledge.duckdb` artifact (chunks + embeddings) built by the K3 local
  packaging pass; listed in the sync manifest's `knowledge_artifacts` array
  and fetched by `agnes pull`. ETag/304 support. RBAC = collection grants or
  ownership via `require_collection_access`: an analyst with neither on a known collection → 403;
  unknown corpus or a not-yet-built artifact → 404. REST-only (no CLI/MCP
  analogue — mirrors `/api/data/{table_id}/download`).
- /api/knowledge/digests — the maintained digests THIS caller can read:
  `{digests: [{id, slug, title, status, status_reason, generated_at}]}`,
  sorted by slug, never the markdown itself. The enumeration a WEB surface
  needs (TCRD-250): the content endpoint below has been readable since K4 and
  `agnes pull` writes every granted digest to `.claude/rules/ka_<slug>.md`,
  but nothing could list them, so a page had no way to show a reader which
  digests exist without already knowing an id. Filtered by the SAME
  fail-closed `_caller_can_read_digest` predicate the manifest builder uses
  (`app/api/sync.py::_digest_entries`), so the web list and the pulled files
  can never disagree about entitlement. A digest that has never generated is
  omitted, matching the manifest — listing it would promise a page that
  404s. Staleness travels per row, so a stale digest is visibly stale rather
  than silently so. REST-only by design (see the triple-surface exemption):
  the CLI and a chat agent already RECEIVE digests as pulled files, so an
  enumeration call is a browser's need, not theirs.
- /api/knowledge/digests/{digest_id}/content — serves one maintained
  digest's markdown (K4, #799): `{id, slug, title, output_md, status,
  status_reason, generated_at}`. Listed in the sync manifest's
  `knowledge_artifacts` array as `kind: "digest"` entries (co-existing with
  the K3 `kind: "chunks"` entries) and fetched by `agnes pull` into
  `.claude/rules/ka_<slug>.md`. RBAC = `ResourceType.KNOWLEDGE_DIGEST`
  grants via `require_resource_access` — same house style as the artifact
  download above: ungranted analyst on a known digest → 403; unknown id or
  a digest that has never generated (`pending`, empty `output_md`) → 404.
  REST-only (no CLI/MCP analogue — pull-consumed, mirrors the artifact
  download and `/api/memory/bundle` channels).

### `/api/library` — Unified Library (spec §5.1–§5.2)

The same rows the web `/library` page renders for the caller — one read/write
surface across governed data, documents, memory, recipes, hosted apps,
skills, plugins and connections to external systems (MCP
sources, kind `mcp_source`). `app.library_model.build_library_model`
is the single derivation both the page and this API call; `agnes library
list|show|add|remove` is the CLI façade, and `library_list`/`library_show`/
`library_add`/`library_remove` are its MCP tool siblings.

- `GET /api/library` — the caller's Library. Query params: `tab`
  (`knowledge` | `capabilities`, omit for both), `section` (a section key,
  e.g. `data_package`), `query` (server-side search over the caller's rows
  — the ONLY name the route reads; a `q` parameter is silently ignored, not
  an alias), `filter` (repeatable), `sort`, `in_stack` (bool), `limit`
  (default 50, capped — over-ceiling answers `400 invalid_query`), `cursor`
  (opaque paging token from `next_cursor`; unrecognized answers `400
  invalid_cursor`). Response: `{generated_for: {account_id, instance_id,
  credential}, definitions: {semantic_models, metrics, glossary_terms,
  browse_path}, counts, tabs: [{key, label, sections: [{key, label, lede,
  total, rows: [<row>]}]}], next_cursor, load_errors: [{section, error}]}`.
  Each row carries exactly the ten spec fields (`kind`, `id`, `name`,
  `description`, `owner`, `sharing`, `access`, and the rest) — never the
  page-only template vocabulary (search blobs, stack endpoints, facet keys)
  `library.html` also carries internally. A row of kind `mcp_source`
  carries one more field, `connection: {scope, state, connect_path}`:
  `scope` is `shared` or `per_user`; for a `per_user` source `state` is
  `connected`, `sign_in_needed` or `expired` and `connect_path` is where
  the caller signs in, and both are `null` for a shared source (and `state`
  for a restricted principal, which has no sign-in of its own). Such a row
  is always a member with no membership action: it lists an MCP source the
  caller has at least one passthrough tool on that they may actually call,
  which an admin grants. A source whose only granted tools change data,
  while none of the caller's groups is allowed to write, is not listed. `load_errors` is additive: a
  non-empty list means one or more sections failed to enumerate and the
  response is genuinely partial, not wrong. `counts.knowledge`/
  `.capabilities`/`.in_stack` are computed over the caller's WHOLE
  authorized Library and do NOT change with `query`/`filter`/`section`:
  they are the inventory, the same numbers the web page is rendered with
  server-side (it asks for every row it may see and filters in the browser)
  and the scope its "Agents use it" badge deliberately keeps. Each
  `sections[].total` is the other scope — authorized matches for THIS
  request's query, independent of the page window — which is what the web
  recomputes client-side as the reader narrows (its tab badges count
  matches under every facet except the tab itself, as faceted search
  conventionally does). A client building "N results" text reads `total`; a
  client drawing an inventory or tab bar reads `counts`.
  `next_cursor` is a KEYSET position (the page's last row plus a
  fingerprint of the query that produced it), not an offset: the Library is
  rebuilt per request, so a row installed or removed mid-traversal would
  otherwise duplicate or skip rows. Continue with the SAME query parameters
  plus `cursor`. The token fails CLOSED: a cursor replayed against a
  different `tab`/`section`/`query`/`filter`/`sort`/`in_stack`, an offset
  cursor from an older build, and one that is corrupt, short, or carries
  unusable coordinates all answer `400 invalid_cursor` — never a silent
  restart at page one, which a paging client cannot distinguish from a
  legitimate first page. Traversal is not a snapshot: a row
  that moves ahead of the boundary between pages is not chased, but no row
  is served twice.
- `GET /api/library/page` — the render model of the `/library` page for an
  interactive session (a personal access token answers `403`). Same rows and
  RBAC as the page; each row is the wire row plus a `page` object projected
  from an explicit allowlist. Visiting it records the "explored your library"
  onboarding step, as the page does.
- `GET /api/library/folders/{collection_id}/files` — the files of one
  collection as Library child rows (`q`, `limit`): the first ten without `q`,
  the matching files (capped at 25) with it, plus `total` and `hidden`. `404`
  for a missing collection and for one the caller cannot access.
- `GET /api/library/facets/{facet}` — typed alias of the page's facet
  typeahead (`q`, `limit`): `{values: [{value, label, count}]}`.
- `GET /api/library/{kind}/{item_id}` — one row's detail model plus its
  access block: `{row: <row>, detail: <kind-specific fields>, access:
  <row.access>}`. `detail` varies by `kind` (a plugin's version/tagline/use
  cases/inner skills-agents-commands-MCP-servers, a data package's tables
  with per-table `display_name` (the catalog's name, the list is sorted by it)
  and `sync_state`/`last_synced_at`, a memory
  domain's active items that reach the caller (`{id, title, content, status,
  revision, scope, audience}`, `audience` deprecated, empty while `corporate_memory_v2` is off), a hosted
  app's state and URL, a connection's `scope`, `auth_kind`, `state` and
  `tools: [{name, description, mutating, allowed}]` (`allowed` is `false`
  for a tool that changes data when no group of the caller is allowed to
  write, by the same check the call gate runs), and so on — spec §3.3) via each
  kind's own existing
  detail builder, never a second projection of the same row. `item_id` uses
  a path converter because a plugin id is `<marketplace_id>/<plugin_name>`
  (a literal `/`); every other kind's id has none. An unknown kind, an
  unknown id, and an id this caller cannot see all answer the same `404
  not_found` — existence must not leak (spec §5.2). `detail` is `null` — never
  a 404 — when the caller is a restricted principal (an `AgentPrincipal`
  from a live `agent_session` token, e.g. the `library_show` MCP tool
  inside an agent turn) on a kind whose detail builder is owner-oriented:
  that builder would re-derive access from the agent OWNER's human
  identity and exceed the agent's intersection, so the detail model is
  withheld while `row` and `access` still answer from the agent's own
  scope.
- `POST /api/library/{kind}/{item_id}/membership` — add the row to what the
  caller's agents can use, dispatched to the SAME underlying service each
  specialist page already calls (data packages/memory domains via
  `/api/stack/subscribe`, skills/plugins via the store or
  curated marketplace install). `201` when this call actually changed
  membership; `200` with the row unchanged when it was already a member
  (idempotent). An action the row's own `access.actions.add` does not offer
  answers `403 unsupported_action` (reason `interactive_session_required`,
  for a credential that structurally cannot act) or `409 unsupported_action`
  (a business-rule refusal — `admin_only`, `required_by_admin`,
  `unsupported_kind` — on an otherwise-usable credential). Response:
  `{row: <row>}` — always the freshly re-read, authoritative row, never the
  request's own optimistic guess.
- `DELETE /api/library/{kind}/{item_id}/membership` — the mirror of the
  `POST` above. Always `200`: a row already not a member is returned
  unchanged (idempotent), same as one this call actually removed. Same
  refusal shape as `POST` when `access.actions.remove` does not offer it.

An agent-scoped PAT is refused on every `/api/library*` route (`401
agent_pat_wrong_surface` — `/api/library` is deliberately absent from
`app.auth.pat_resolver._AGENT_PAT_ALLOWED_PREFIXES`). An agent turn reaches
the Library only through the `library_list`/`library_show`/`library_add`/
`library_remove` MCP tools, which call these routes with the CALLER's own
credential, never the agent's.

### `/api/marketplace` and `/api/marketplaces` — Marketplace

- /api/marketplace/categories
- /api/marketplace/curated/{marketplace_id}/{plugin_name}
- /api/marketplace/curated/{marketplace_id}/{plugin_name}/agent/{agent_name}
- /api/marketplace/curated/{marketplace_id}/{plugin_name}/asset/{path}
- /api/marketplace/curated/{marketplace_id}/{plugin_name}/doc/{path}
- /api/marketplace/curated/{marketplace_id}/{plugin_name}/install
- /api/marketplace/curated/{marketplace_id}/{plugin_name}/mirrored/{key}
- /api/marketplace/curated/{marketplace_id}/{plugin_name}/skill/{skill_name}
- /api/marketplace/flea/{entity_id}/agent/{agent_name}
- /api/marketplace/flea/{entity_id}/detail
- /api/marketplace/flea/{entity_id}/skill/{skill_name}
- /api/marketplace/format-guide
- /api/marketplace/items
- /api/marketplaces
- /api/marketplaces/sync-all
- /api/marketplaces/{marketplace_id}
- /api/marketplaces/{marketplace_id}/plugins
- /api/marketplaces/{marketplace_id}/sync

`POST /api/marketplaces` and `PATCH /api/marketplaces/{marketplace_id}` accept
`token_expires_at` (a date or ISO 8601 timestamp, in the future) beside
`token`; the listing returns `token_expires_at`, `token_expires_in_days` and
`token_expiry_status` (`ok`, `expiring` within seven days, `expired`) next to
`token_set_by` / `token_set_at`, never the token. Storing an expiry needs the
Postgres app-state backend (typed `501 requires_postgres_backend` otherwise).
`agnes admin marketplace set-token <slug> --expires-at` is the CLI form; the
token is read from a hidden prompt.

### `/api/mcp` — MCP passthrough and per-table query

Successful passthrough calls forward text and structured data on SSE, Streamable HTTP and CLI stdio. With configured PII fields and structured data, the existing redaction policy replaces the text summary with serialized redacted records. MCP responses include `content` and `structuredContent`; the latter is the upstream object (or parsed JSON data), with configured PII redaction applied before forwarding. Non-object parsed JSON is carried as `{"data": <value>}` because MCP structured content is an object; absent data omits the structured channel and empty objects are retained. REST continues to return its existing `{is_error, text, data}` envelope.

Outbound MCP OAuth connect flow (2026-07-30 spec §3, PR 2): `GET
.../oauth/authorize` (human-only, grant-gated) 302s the caller's browser to
the upstream authorization server; `GET /api/mcp/oauth-client/callback`
(deliberately outside the `/api/mcp/sources/*` prefix — see the spec's
routing note) redeems the code and redirects to `/settings/connections`; `DELETE
.../oauth/connection` drops the caller's stored token. `agnes mcp connect` /
`agnes mcp disconnect` are the CLI equivalents.

A tool that declares an `outputSchema` is held to it: the result's `structuredContent` is
checked against the schema the upstream published in its own `tools/list`, and a result that does
not satisfy it fails the call (`502 upstream call failed: RuntimeError: Invalid structured content
returned by tool …`), as does a schema that is not valid JSON Schema (`Invalid schema for tool …`).
That schema is the upstream's code, so it is never evaluated in the API process
(`src/schema_evaluation.py`, through `connectors/mcp/bounded_session.py`): a separate process,
held to 5 seconds of CPU time (which does not move with the host's load; the wall clock, 30
seconds, is only a backstop for a starved process) and capped in memory (Linux), that resolves
nothing outside the schema it was given. A schema that has not finished within that, outgrows its
allowance, or refers to a document outside itself by URL or `file:` path (`#/$defs/…`, `$anchor`
and `$id` still resolve), a result too large to be checked in that time (roughly 20 MB of JSON on
a fast machine, less on a slower CPU, and the same whether or not the host is busy), and an
evaluator that is itself down (it could not start or crashed after three tries, or the pool has no
room for another evaluation right now — shared with every `response_format` check, so a burst of
either kind turns away the other too instead of queueing without bound), fail the call the same
way: `502 upstream call failed: RuntimeError: Could not
check the structured content returned by tool … against its output schema: <reason>`. The check
covers the passthrough route below, the SSE and Streamable-HTTP MCP transports, and scheduled
materialization; a tool that declares no schema, and a result the upstream flags as an error, cost
no evaluation.

The `upstream call failed: …` detail above is what an admin sees. Any other caller gets the same
failure as `upstream call to <source name> failed: …`, on the passthrough route's 502 and in the
tool error on the SSE and Streamable-HTTP transports. That includes an agent session, except an
admin's own default chat agent. The source's configured url, its origin and its host (also in
IDNA form) are replaced by the source's name (its id when it has none), and the error type and
message are kept. A single-label host such as `mcp` is replaced only together with its scheme or
port, so a tool or argument of the same name stays readable. Only those forms are recognised: an address the upstream's text gives in another
form, such as an address a hostname resolved to or a redirect target, is not replaced. The server
log keeps the full detail.

`GET /api/mcp/passthrough/instructions` — `200 {instructions}`: the approved MCP Source
instructions of every source whose tools `GET /api/mcp/passthrough/tools` lists to the caller,
under the same agent-aware authority, composed into one block. Each source's text sits between
two fence lines that name the source and its tools (`<source>.<tool>`) and share a nonce; a
fence marker inside the text is broken up, and the whole block is capped at 12000 characters
(sources past the cap are named as left out). A preamble says the text comes from that source,
applies only to its tools and cannot override Agnes's instructions or the user. Empty string
when nothing approved is visible. The stdio MCP server (`agnes mcp`) adds it to its own server
instructions at startup; the Agnes MCP server (`/api/mcp/http`, `/api/mcp/sse`, and
`/api/kai/mcp` behind it) adds the same block to its `initialize` and `server/discover` replies for the authenticated
caller. `404` while the `mcp_source_instructions` switch is off.

`GET /api/mcp/passthrough/sources/{source_id}` — one MCP source as the caller can reach it, the
read model of the `/connections/{id}` page. `200 {id, name, scope, auth_kind, state, tools: [{name,
description, mutating, allowed, agents_allowed, agents_refusal}]}`: `scope` is `shared` or `per_user`; `auth_kind` (`oauth` or
`secret`) and `state` (`connected`, `expired` or `sign_in_needed`) are set only for a `per_user`
source; `allowed` says whether the caller may run that tool (a mutating tool needs its grant);
`agents_allowed` says whether agents the caller creates get it, and `agents_refusal` says why not
(`no_grant` or `mutating_not_allowed`, otherwise `null`). They differ from `allowed` only for an
admin while the `connection_agent_tool_grants` switch is on: a named agent runs under its owner's
group grants (the admin's own default chat does not), so a tool granted to none of the admin's
groups is `false` with `no_grant`.
Listed under the same authority as `GET /api/mcp/passthrough/tools`, so a call made for an agent
sees only what that agent may reach. `404 connection_not_found` when the source is unknown,
disabled, or has no tool the caller may run.

- /api/mcp/oauth-client/callback
- /api/mcp/passthrough/instructions
- /api/mcp/passthrough/sources/{source_id}
- /api/mcp/passthrough/tools
- /api/mcp/passthrough/tools/{tool_id}/call
- /api/mcp/query-table/{table_id}
- /api/mcp/sources/{source_id}/my-secret
- /api/mcp/sources/{source_id}/my-secret/test
- /api/mcp/sources/{source_id}/oauth/authorize
- /api/mcp/sources/{source_id}/oauth/connection

### `/api/mcp-connect` — Headless MCP client setup

Issues a PAT for headless AI editors (Cursor, GitHub Copilot) that cannot complete the
interactive OAuth browser flow. The token is returned once and must be saved by the caller.

`GET /api/mcp-connect` returns what the `/mcp-connect` page renders around that token:
`endpoint_url` (this instance's MCP SSE endpoint, from `PUBLIC_URL` / `server.public_url`, else
the request's proxy-aware origin) and one `editors[]` entry per editor in the agent registry
(`id`, `label`, `language`, a `snippet` holding `token_placeholder` where the token goes, and a
Markdown `hint`). It never carries a token. `404 mcp_connector_ui_disabled` when the
`mcp_connector_ui` switch is off.

- /api/mcp-connect
- /api/mcp-connect/token

### `/api/me` — Current user self-service

`GET /api/me` (spec §5.5) also carries `telemetry.required`: `true` when the
caller is in a group named by `session_telemetry.required_for_groups`, which is
what makes `agnes onboard` and `agnes update` turn session telemetry on (and,
for a member, re-mint a deleted token and put a hand-edited setting back);
`false` when they are not; `null` when the policy could not be read, which the
CLI treats as "not checked", never as an exemption. It
composes the caller's identity — account id, display
name (plus `first_name`, its leading word), email, `is_admin`/`admin_elevated`,
`is_super_admin` (true only for a super admin while super admin mode is on;
equal to `is_admin` while it is off) and `credential` kind (`session` | `user_pat` | `stack_pat` | `agent_pat`, from
`app.auth_context.build_auth_context` — an agent PAT never actually reaches
this route: `get_current_user` refuses it 401 before a body is produced,
matching `/api/library`'s ruling, so `agent_pat` documents the wire enum, not
an observed response) — with what this instance offers them: the rail's own
feature flags (`can_chat`, `can_agent_profiles`, `can_news`, `can_agnes_features`,
`password_auth`, `data_apps` — the SAME predicates the web chrome evaluates, `can_chat`
through the rail's own `_compute_can_chat` (chat enabled AND an explicit
`chat` grant), so a client never lights up a surface the web hides and the
route refuses), the destinations the rail offers this caller
(`can_agent_conversations`, `can_agent_topics`, `can_chat_channels`, `can_agent_panel`,
`can_notifications`, `can_personal_agent`, `can_artifacts`, `can_wallet`,
`can_user_memory`, `can_review_memory` — booleans from `app.web.router.rail_capabilities`, the one
function the web rail's chrome context also reads, so the two cannot disagree;
topics and channels are false whenever agent conversations are; never an
allowlist or a setting; a client that finds a key absent is talking to an older
server and must treat that destination as unknown, not as off), `brand.name` / `brand.short` (the mid-sentence form, `get_instance_brand_short`), `instance.id` / `instance.web_url` (the configured
`PUBLIC_URL` / `server.public_url` when set — the only value that is right for
a proxy whose public name differs from what one request reports; when neither
is set it falls back to this request's own proxy-aware origin
(`app.auth.public_url.public_base_url`) rather than answering an empty string,
so a client always has an absolute URL to open), onboarding
`journey` progress (`started`, `completed_steps`, `total_steps`, the same
counters `app.services.journey.resolve_journey_rail` gives the web rail's
onboarding card), and `external_identity` (nullable — the same shape as
`GET /api/me/external-identity` below, `null` when unresolvable or when this
instance's app-state backend does not support it), and `conversations`
(`{running, limit}` — how many of the caller's conversations currently count
against the per-person cap `ChatManager.create_session` enforces, and that
cap as resolved now; the same numbers Slack's `/agnes-status` reports and
`agnes status` prints as `Conversations: 2/5 running`; `null` when this process
has no chat state to count from). Backs `agnes whoami --json`
(a top-level alias of `agnes auth whoami`) and the `whoami` MCP foundation
tool — the desktop's one bootstrap read to learn who it is signed in as and
which instance it is talking to.

`GET /api/me/profile` → the caller's own profile page in one read: `account`
(`id`, `email`, `name`, `active`, `created_at`), `memberships` (each group with
its `origin` and shortened `display_name`), `is_admin`, `elevation_paused`,
`voice_enabled` + `preferred_language`, `telegram` (`linked`, `bot_username`),
`external_identity` (`null` when none or on a DuckDB-backed instance),
`google_group_prefix`, `sharepoint_access_refresh` (whether *Refresh my access*
is offered: SharePoint on, the `document` read model, a linked Entra identity
whose tenant a SharePoint connection reads), `debug_auth_enabled`, and the
browser-session diagnostics `session_claims` + `token_fingerprint` (`null` for a
personal access token) and `group_sync` (`google_sync_count`, `last_added_at`).

`POST /api/me/sharepoint-access/membership-refresh` → `202 {jobs: [{connection_id, job_id,
deduped}]}`: marks the caller's own SharePoint Membership Snapshot due now and
starts the users refresh of every SharePoint connection in the tenant of their
linked Entra identity (the self-service twin of `POST
/api/admin/sharepoint/users/{user_id}/membership-refresh`). Once a minute per
person: `429 {"detail": {"error": "rate_limited", "retry_after_seconds": N}}`
with a `Retry-After` header. `409` with `feature_disabled` (SharePoint off),
`document_read_model_off`, `no_linked_entra_identity` or
`no_sharepoint_connection_for_tenant`; `403` for a co-session token or in
view-as. Audit `sharepoint.membership_refresh_self`. CLI: `agnes auth
sharepoint-refresh`.

- /api/me
- /api/me/connections
- /api/me/display-name
- /api/me/effective-access
- /api/me/elevation
- /api/me/external-identity
- /api/me/home-stats
- /api/me/onboarding-status
- /api/me/onboarded
- /api/me/profile
- /api/me/setup-code
- /api/me/sharepoint-access/membership-refresh
- /api/me/stats/queries
- /api/me/stats/sessions
- /api/me/stats/summary
- /api/me/stats/sync
- /api/me/stats/tokens

### `/api/me/home` — Home layout and pins

Behind the `home_dashboard` switch (default off): every route answers `404 {"error": "not_found"}` while it is off. A person's own session or personal token only (`require_person_credential`); an agent credential is refused. Postgres app-state only. Everything here is scoped to the caller and never reads another person's Home.

`GET /api/me/home/layout` — `200 {layout, updated_at}`: the caller's saved arrangement of Home, or `layout: null` when nothing is saved (the client uses its default). `PUT /api/me/home/layout` — body `{layout, if_updated_at?}`. `layout` is an opaque JSON object with an integer `version` and optional `sections` (object), `widths` (object) and `order` (array), at most 16 KiB; a wrong shape is `422 {"error": "invalid_layout"}`, too large is `413 {"error": "layout_too_large"}`. When `if_updated_at` is sent and a newer arrangement was saved since, the write is refused with `409 {"error": "layout_conflict"}` instead of overwriting the other tab's change. `DELETE /api/me/home/layout` — `204`, back to the default. Audited as `home.layout.save` and `home.layout.reset`.

`GET /api/me/home/pins?with_values=` — `200 {pins, limit}`: the caller's pinned live-data queries in their order, at most 8. Each pin is `{id, artifact_id, query_name, position, artifact_title, query_description, available, unavailable_reason, last_value}`; a pin whose artifact was trashed, unshared or lost the query stays listed with `available: false` and a reason, so the tile can say why. `with_values=true` adds each available pin's last stored result as the caller may read it; it never runs the query. Also needs the artifacts feature.

`POST /api/me/home/pins` — body `{artifact_id, query_name}`: pin one named query of a live-data artifact the caller can open. `201` with the pin, or `200` with the existing pin when it was already pinned. `404 artifact_not_found` (missing, trashed or not readable), `400 no_live_data`, `400 unknown_query`, `409 pin_limit`. Audited as `home.pin.add`.

`POST /api/me/home/pins/from-query` — body `{sql, title?}`: pin a chat answer's single number. Runs the read-only statement as the caller (never more than they could query in chat) and refuses a result that is not one row with one number (`422 not_a_single_number`). It then creates a private, script-free live-data artifact owned by the caller and pins it. While that artifact stays private to its owner and script-free its value shows without the live-data author approval and code review; sharing it or adding code ends that exemption. The same statement pinned again reuses the artifact and the pin (`200`). `403 view_as_read_only` in a view-as session, `409 pin_limit`, `409 chat_pin_artifact_limit` (at most 20 numbers pinned from chat), `429 rate_limited` with `Retry-After`. Removing the pin trashes the artifact it created. Audited as `artifact.create` and `home.pin.add`.

`PUT /api/me/home/pins/order` — body `{ids}`: the caller's pin ids in their new order; `400 ids_mismatch` unless it is exactly the current set. Audited as `home.pin.reorder`. `DELETE /api/me/home/pins/{pin_id}` — `204`, or `404 pin_not_found`. Audited as `home.pin.remove`.

`GET /api/me/home/tile-candidates` — `200 {candidates}`: live-data queries the caller could pin, newest artifact first, at most 200, each `{artifact_id, artifact_title, query_name, description, data_mode, pinned, artifact_updated_at}`.

`GET /api/me/home/day/{kind}?tz=&fresh=` — `kind` is `meetings` or `tasks`. `200 {state, items, message, more_url}`: today's meetings from the caller's Google Calendar connection, or their open assigned Linear issues, read through the caller's own connection with the same grant, sign-in, rate-limit and audit path as a passthrough tool call. `state` is `ready`, `not_connected`, `expired` (sign in again), `unavailable` (the connection offers nothing Home can list) or `error` (the upstream read failed; `message` says so). `tz` is the viewer's IANA zone and sets what today means (UTC when omitted, `422 unknown_time_zone` when not recognised); a successful answer that isn't a readable list is reported as `error`, Linear results are followed across up to four pages, and access is rechecked before a kept answer is served; answers are kept two minutes per user, zone and day unless `fresh=true`. Each item is `{id, title, url, start, end, all_day, join_url, context, organizer, location, attendees, description, status, status_name, labels, due, project}`: `attendees` are the other people invited (by name or email, up to 20), `description` is the agenda or issue text as plain text (up to 1,500 characters), and `status` is `todo`, `in_progress` or `blocked` (a Linear status or label named Blocked); all-day events start and end at local midnight. `404` while Home is off.

`POST /api/me/home/day/brief {kind, id, tz, fresh, numbers}` — `kind` is `meeting` or `issue`, `id` the item's id from today's day list, `numbers` up to 8 `{label, value, change}` the page shows from the caller's Home numbers. `200 {state, bullets, sources, nothing_new, prepared_at, message}`: a brief of at most 4 bullets, each `{text, sources}` citing ids from `sources` (`{id, kind, label, url}`, `kind` `meeting`, `issue`, `previous` or `number`), written by the instance's server-side model from what the caller's own Calendar and Linear connections return (the item, the meeting's previous occurrence in the last 35 days, related issues or meetings) and the numbers sent. A bullet without a known source is dropped; no bullets means `nothing_new`. Kept per caller, item and day unless `fresh=true`. `state` is `ready`, `not_found` (no longer on today's list), `not_connected`, `expired`, `unavailable`, `not_configured` (no server-side model) or `error`. `429 rate_limited` past 6 a minute; `404` while Home is off.

REST + web UI only: Home is a page a person arranges for themselves, so there is no CLI or MCP surface.

- /api/me/home/day/{kind}
- /api/me/home/layout
- /api/me/home/pins
- /api/me/home/pins/from-query
- /api/me/home/pins/order
- /api/me/home/pins/{pin_id}
- /api/me/home/tile-candidates

### `/api/me/knowledge-repository` — Personal Knowledge Repository

A person's own git copy of their Scout vault, hosted by Agnes for them alone,
behind the `knowledge_repository` switch (Postgres only). Every route resolves
the caller's own repository from their own credential: there is no user id in
the path, so nobody can address another person's. Agent tokens, chat-sandbox
and connector tokens, service accounts and view-as answer `404`, as does an
admin for anyone's repository but their own. Creating one needs membership of
`knowledge_repository.include_groups`. With the switch off, every route under
`/api/me/knowledge-repository` answers `404 knowledge_repository_disabled` to
any signed-in caller, and the git route below answers a plain-text `404`.

- `GET /api/me/knowledge-repository` — clone address, size, last push, head,
  Local-Only Paths; `exists: false` with `can_create` when there is none.
- `POST /api/me/knowledge-repository` — create it (`201`); `403
  knowledge_repository_not_available` outside the rollout groups, `409
  knowledge_repository_exists`.
- `DELETE /api/me/knowledge-repository` — delete it for good (`204`).
- `PUT /api/me/knowledge-repository/local-only-paths` — body `{"paths": [...]}`;
  replaces the list (`422 invalid_local_only_path`). Files already on `main`
  that the new list covers are removed from `main` in a server commit and listed
  in `removed_from_head`; older commits still hold them.

The repository itself is `GET|POST /knowledge-repository.git/{path}`, git
smart-HTTP with the person's own token as the Basic-auth password. A push is
refused, with nothing written, when it is not a fast-forward of `main` alone
(`repository_ref_refused`), touches a Local-Only Path (`local_only_path_pushed`
with the path's top folder; the machine plumbing in `always_local_paths` plus
the paths the person added, matched ignoring case), carries a secret file such as `.env*`,
`.mcp.json`, `*.pem` or `id_rsa*` (`secret_file_pushed`), or passes
`max_blob_mb`/`max_repository_mb` (`repository_too_large`). A git client shows
the code as the `[remote rejected]` reason.

The owner reads the repository through an index Agnes keeps of it, refreshed
after every change of `main` (a push, or a server commit that removes newly
Local-Only files). The three reads below work with the person's own token or
browser session, or inside a chat session that is theirs alone: no agent or an
agent they own, origin `session`, `user_pat`, `schedule` or `slack_dm` (a Slack DM reads non-private notes only, `private_notes_excluded: true`), never an
agent-to-agent origin (`cos_thread`, `cos_helper`), not a co-session, not a
channel or Slack channel thread, and not delegated from a session private to
someone else. The first read in such a session makes it private to them (as a
passthrough read does) and marks it as having read the repository; anywhere
else the answer is `403 session_not_private` and nothing is marked. Admins
never see the messages of a marked session on any admin transcript route
(`403 transcript_withheld`), and such a session exports no prompt or completion
content over OTLP whatever `observability.content_export` says.

- `GET /api/me/knowledge-repository/search?q=&path_prefix=&type=&k=` — hits
  with `path`, `title`, `section`, `snippet`, `type`, `visibility`, `commit`,
  each labelled `origin: knowledge_repository` ("your repository"). Private
  notes are included.
- `GET /api/me/knowledge-repository/files/{path}?offset=` — one file at the
  latest commit, 20,000 characters per page (`next_offset`), with its
  frontmatter and privacy label (`visibility`, `federation_scope`, read exactly
  as Scout's per-note privacy rules define them).
- `GET /api/me/knowledge-repository/links?path=` — the note's `[[wikilinks]]`
  (`outgoing`, each with the path it resolves to or `null`) and its backlinks
  (`incoming`).

**Repository Writer Lease.** One place at a time, the person's laptop or a run
in Agnes, may write the repository.

- `GET /api/me/knowledge-repository/lease` — holder kind, ref and label,
  `generation`, `expires_at`, and `enforced`; never the token.
- `POST /api/me/knowledge-repository/lease` — body `{"holder_kind":
  "laptop"|"agnes", "holder_ref", "holder_label"}`. Granted (`201`) when the
  lease is free or expired: a new `token`, and `generation` grows (`took_over:
  true` when an expired lease was replaced). The same `holder_ref` renews it
  with a new token (`200`), and the token it held before stops working: a
  second process of the same holder reuses the first one's token instead of
  acquiring again. Anyone else gets `409 repository_lease_held` with the holder's
  kind, label and expiry. The lease lasts `knowledge_repository.lease_ttl_minutes`
  (default 20).
- `POST /api/me/knowledge-repository/lease/renew` — the token in the
  `X-Agnes-Lease-Token` header; `409 repository_lease_lost` once it expired,
  was released or was taken over.
- `DELETE /api/me/knowledge-repository/lease` — the token in the same header
  (`204`); `?force=true` frees it without the token and bumps `generation`,
  so the old holder can never push again. Admins cannot release anyone's lease.

The first lease ever taken on a repository switches enforcement on for good:
from then on a push must carry the current lease in the `X-Agnes-Lease-Token`
and `X-Agnes-Lease-Generation` headers (`git -c http.extraHeader=...`), or it
is refused, `409 repository_lease_not_held` without one and `409
repository_lease_lost` with an old one. A repository that never had a lease
accepts lease-free pushes. Pushes, lease changes, the erase and Local-Only
Path edits are serialised on one lock per repository, held across replicas, so
an unleased push lands wholly before the first lease or not at all.

- /api/me/knowledge-repository
- /api/me/knowledge-repository/local-only-paths
- /api/me/knowledge-repository/search
- /api/me/knowledge-repository/files/{path}
- /api/me/knowledge-repository/links
- /api/me/knowledge-repository/lease
- /api/me/knowledge-repository/lease/renew

### `/api/admin/knowledge-repositories` — Personal Knowledge Repository counts

Admins see counts and sizes and can erase one; they never read a repository's
content or its paths (the second content exemption from the Admin
short-circuit, [`docs/RBAC.md`](RBAC.md)). `GET` lists owner, size, created
and last push; `DELETE /api/admin/users/{user_id}/knowledge-repository` erases
one person's repository without reading it.

- /api/admin/knowledge-repositories

### `/api/me/phone-numbers` and `/api/me/phone-calls` — Phone Enrolment and phone-call history

A person's verified phone numbers: a phone call to an agent is accepted only
from one of them and runs as that person (caller ID). Session token or user
PAT, own rows only; adding, verifying and removing a number needs a browser
session (a personal access token gets `403`), because the number is what the
phone channel trusts as the caller. Postgres-only (`501
requires_postgres_backend` on DuckDB). Errors are `{"error": ...}`.

`GET /api/me/phone-numbers` → `200 {numbers: [{id, e164, verified_at}]}`.

`POST /api/me/phone-numbers` with `{"number": "+<country><number>"}` → `202
{challenge_id, expires_at}`: Agnes calls the number from
`voice.enrolment_from_number` and reads a six-digit code three times, slowly, in
the person's preferred language (`/api/me/preferences/language`, English when
unset; the code is never returned). `400 invalid_phone_number`, `409 number_taken` (verified to
someone else), `429 enrolment_rate_limited` (three calls a day), `502
enrolment_call_failed`, `503 voice_enrolment_not_configured` (no from-number),
`503 voice_not_configured` (voice off or no Twilio credentials).

`POST /api/me/phone-numbers/{challenge_id}/verify` with `{"code": "123456"}`
→ `200 {id, e164, verified_at}`. `400 wrong_code` (with `attempts_left`),
`410 challenge_burned` (five wrong codes), `410 challenge_expired` (10
minutes), `409 number_taken` (someone else verified it first).

`DELETE /api/me/phone-numbers/{number_id}` → `204`; calls from it stop
reaching agents at once. `404 phone_number_not_found`.

`GET /api/me/phone-calls` → `200 {calls: [{id, agent_id, agent_name,
caller_number, state, end_reason, started_at, ended_at, consumed_seconds,
reported_at}]}`, the person's recent phone calls, newest first.

`POST /api/me/phone-calls/{call_id}/report` — the person did not make this
call → `200 {id, reported_at, session_deleted}`; its chat session is deleted.
`404 phone_call_not_found`.

`GET /api/me/phone-pin` → `200 {is_set, locked, updated_at}`, the person's
Phone PIN status; the PIN itself is never returned.

`PUT /api/me/phone-pin` with `{"pin": "4 to 6 digits"}` → `200`, same shape.
Sets or changes the Phone PIN a phone call to a PIN-protected agent asks for;
it is stored as an argon2id hash, and setting it lifts a lock. `422` on a
malformed PIN. `DELETE /api/me/phone-pin` → `204`; `404 phone_pin_not_set`.
Both are session-only (`403` for a personal access token).

Audit actions `phone.enrolment.*`, `phone.number.*`, `phone.pin.*` and
`phone.call.report` carry the number, never the code or the PIN. No CLI or MCP
surface in this release; the page is `/settings/profile`.

- /api/me/phone-numbers
- /api/me/phone-numbers/{challenge_id}/verify
- /api/me/phone-numbers/{number_id}
- /api/me/phone-calls
- /api/me/phone-calls/{call_id}/report
- /api/me/phone-pin

### `/api/v1/me/push-devices` - iPhone push registrations

The iPhones that receive a person's push notifications (an answer is ready, an approval or a
question is waiting). Postgres-only (`501 requires_postgres_backend` on
DuckDB); errors are `{"error": ...}`.

`PUT /api/v1/me/push-devices` with `{"device_token": "<hex, 64 to 200
characters, an even number>", "environment": "sandbox" | "production"}` → `200 {id, registration_generation}`,
the generation read in the same transaction that registered the token. Needs the
signed-in person's own personal access token: a browser session, an agent PAT,
the scheduler token and a chat-session credential answer `403 user_pat_required`.
The caller and the registering token are taken from the credential, the bundle ID
(topic) from the `push.apns.topic` setting. Registering the same token again
returns the same `id`; a token already bound to another account is rebound to the
caller and the earlier account stops receiving its alerts. `409
push_device_limit` (`push.max_devices_per_user`, default 10 active per person),
`429 push_registration_rate_limited` (`push.registrations_per_hour`, default 30),
`503 push_not_enabled` (the push switch is off, or `push.apns` has no team ID, key ID or vault
signing key for the requested environment). Revoking the registering
token, by its owner or an admin, disables its devices at once.

`GET /api/v1/me/push-devices` → `200 {devices: [{id, environment, topic,
registration_generation, created_at, last_seen_at}]}`, the caller's active devices; never a device token.

`DELETE /api/v1/me/push-devices/{device_id}` → `204`. The personal access token
that registered the device removes it; any other credential of the owner must
send `?registration_generation=<the device's current generation>`, which `GET`
lists. A token that a newer registration replaced removes nothing and, like
another person's device, answers `404 push_device_not_found`.

An alert carries the agent's name and one of "Answered", "Needs your approval",
"Needs your answer", plus `session_id`, `kind`, `registration_id` and `registration_generation` for the app;
never message content. Audit actions `push.device.register` (environment, whether
it rebound, binding generation) and `push.device.remove`. CLI: `agnes push-devices
list|remove`. Deliberately not MCP-exposed.

- /api/v1/me/push-devices
- /api/v1/me/push-devices/{device_id}

### `/api/me/preferences/language` — Preferred language

The language a person wants to hear: it sets the language of the phone-number
verification call and, unless the agent's owner pinned a language for the
agent, of voice calls with agents (ahead of the browser language and the
`+420` heuristic). Session token or user PAT, own value only. Postgres-only
(`501 requires_postgres_backend` on DuckDB).

`GET /api/me/preferences/language` → `200 {"language": "cs" | "en" | null}`
(`null` = not set).

`PUT /api/me/preferences/language` with `{"language": "cs" | "en" | null}` →
`200 {"language": ...}`; `null` clears it. Any other value → `422`. Audit
action `user.language.update` carries the new value. No CLI or MCP surface;
the page is `/settings/profile`.

- /api/me/preferences/language

### `/api/me/preferences/artifact-comment-emails` — Artifact comment emails

Which artifact comments email the caller: `all` (mentions, and replies in
threads they started or replied in), `mentions` or `none` (no comment email;
the in-app mention notice still arrives). Session token or user PAT, own value
only. Behind the rollout switch `artifact_comment_emails`: while it is off both
methods answer `409 artifact_comment_emails_disabled`. Postgres-only
(`501 requires_postgres_backend` on DuckDB).

`GET /api/me/preferences/artifact-comment-emails` →
`200 {"artifact_comment_emails": "all" | "mentions" | "none"}` (`all` until set).

`PUT /api/me/preferences/artifact-comment-emails` with
`{"artifact_comment_emails": "all" | "mentions" | "none"}` → `200` with the
stored value. Any other value → `422`. Audit action
`user.artifact_comment_emails.update` carries the new value. No CLI or MCP
surface; the page is `/settings/notifications`.

- /api/me/preferences/artifact-comment-emails

### `/api/memory` — Corporate memory (knowledge base)

- /api/memory-domain-suggestions
- /api/memory-domain-suggestions/mine
- /api/memory/admin/detection-runs
- /api/memory/bundle
  The token-budgeted bundle of memory items that reach the caller, selected
  from memory items — see `docs/corporate-memory-v2.md` → *Delivery (M3)*;
  `mandatory` is always empty (kept for older clients) and each `approved`
  entry carries `revision`. `?domain=<slug>` returns the per-domain markdown
  `agnes pull` writes (`403 no_grant` without a `memory_domain` grant). While
  `corporate_memory_v2.enabled` is off, or on the DuckDB backend, both are
  empty: there is no legacy fallback. `?include=personal` adds `personal`:
  `{notes, text}`, the caller's own Memory Notes within the personal share of
  the memory budget, rendered as `agnes_memory.md` for `agnes pull` to write;
  `null` for a chat session's token, a connector token, any other credential
  that is not the person's own sign-in or personal access token, an admin
  viewing as the person, a person whose memory is off, or while user memory is
  unavailable; the key is left out when the notes could not be read, so a
  client keeps the copy it has. Without the parameter the response is
  unchanged.
- /api/memory/checks
- /api/memory/checks/{check_id}
- /api/memory/domains
- /api/memory/curated-questions
  The open knowledge questions in the domains the caller curates, read-only
  (no conversation samples, no merge suggestions); `404 not_found` while
  `memory_curator_tools` is off, `403 not_a_curator` without a curation
  grant. An admin with transcript access sees every question with a domain.
- /api/memory/domains/{slug}
  The domain's metadata and the active memory items in it that reach the
  caller (an admin sees every active item), each
  `{id, title, content, status, revision, scope, audience, disputed}` (`audience` is the
  deprecated name of `scope`, kept for one release; `disputed` is true while an
  open proposal contradicts the item). Empty while `corporate_memory_v2` is off.
- /api/memory/impact
- /api/memory/items
- /api/memory/items/{item_id}
- /api/memory/items/{item_id}/retire
- /api/memory/items/{item_id}/usage
- /api/memory/open-questions
- /api/memory/open-questions/merge
- /api/memory/open-questions/{question_id}
- /api/memory/open-questions/{question_id}/answer
- /api/memory/open-questions/{question_id}/dismissal
- /api/memory/reach
- /api/memory/open-questions/{question_id}/domain
- /api/memory/open-questions/{question_id}/split
- /api/memory/overview
  Browse/Yours memory-domain overview (`entries`, `stack_entries`), each
  domain with `items_count`, the number of its active memory items that reach
  the caller.
- /api/memory/pipeline
- /api/memory/proposals
- /api/memory/proposals/{proposal_id}
- /api/memory/proposals/{proposal_id}/cosign
  `PUT {domain_id}`: a curator of one domain of a proposal that no one
  curator may decide records that it looks right for that domain; it shows in
  the proposal's `cosigns`, and an admin still decides. `404 not_found` while
  `memory_curator_tools` is off; `409 curator_decides`, `409 admin_decides`,
  `409 proposal_not_open`, `403 not_a_curator`.
- /api/memory/proposals/{proposal_id}/evaluations
- /api/memory/proposals/{proposal_id}/merge
- /api/memory/proposals/{proposal_id}/promotion
- /api/memory/proposals/{proposal_id}/retargeting
- /api/memory/proposals/{proposal_id}/statement
- /api/memory/received
- /api/memory/received/{item_id}/dismissal
- /api/memory/received/{item_id}/reports
- /api/memory/signals

`GET /api/memory/received` lists the memory items that reach the signed-in
person (any person's session or own PAT; an agent or co-session token gets
`403`): `{items: [{id, revision, title, statement, domain_ids, domain_names,
scope, audience, evidence_count, dismissed, disputed, updated_at}]}` (`audience` is the
deprecated name of `scope`, kept for one release), where `evidence_count` is
the number of conversations whose evidence taught the item and `disputed` is
`true` while an open proposal contradicts the item and nobody has decided it.
A disputed item is still delivered, marked disputed in the chat rules, the
`agnes pull` bundles (`disputed: true` on the item) and `knowledge_search` hits. It is the same
selection their chat rules, `agnes pull` bundles and `knowledge_search` use.
`include_dismissed=true` also lists the items they dismissed, with `dismissed:
true`. `PUT /api/memory/received/{item_id}/dismissal` dismisses an item for the
caller alone and returns it; `DELETE` restores it (`204`). In a co-session or an
agent session an item is left out only when every person behind the session
dismissed it. `POST /api/memory/received/{item_id}/reports` with `{"note"}`
(1-2000 characters) records the note as a `user_corrected` memory signal for
the improvement agent and answers `202 {"status": "queued_for_review"}`; the
item itself is unchanged until a reviewer approves a proposal. At most five
reports per person per day (`429 report_limit`). An item that does not reach
the caller is `404 item_not_found`. Empty while `corporate_memory_v2.enabled`
is off; the typed `501` on the DuckDB app-state backend. No MCP tool.

The legacy `knowledge_items` routes (list, create, vote, my-votes,
my-contributions, personal, dismiss, provenance, stats, tree, every
`/api/memory/admin/*` route except `detection-runs`, and
`/api/memory/items/{item_id}/mark-mandatory|mark-unmandatory`) were removed
with the legacy store in M7 part B (#3838).

`GET /api/memory/signals` lists the memory signals session analysis records
when `corporate_memory_v2.enabled` is on — admin only, and with super admin mode on it needs Transcript access (`403 transcript_access_required`), because a signal quotes people's words. Query params: `limit` (1-200,
default 50) and `kind` (one of `user_taught`, `user_corrected`,
`source_gap`, `knowledge_missing`; an unknown value is a `422`).
Response: `{signals: [...], counts: {kind: n}}`, both limited to signals from
the current signals prompt version. Postgres-only: the typed
`501` on the DuckDB app-state backend.

`GET /api/memory/open-questions` (`include_decided`, default `false`;
`limit`, 1-200, default 50) lists open knowledge questions, admin only, one
row per group of paraphrased questions, most people first. A question gathers
the `knowledge_missing` memory signals whose subject matches once case and
spacing are ignored; questions join one group when their conversations share
a dominant Conversation Topic and their wording overlaps, when an admin merged
them, or because a closed group keeps the questions it closed. The response is
`{questions: [{question_id, subject, status, reopened, signals,
distinct_users, conversations, versions, topics, paraphrases, wordings,
group_id, split, domain, first_seen_at, last_seen_at, samples, decided_by,
decided_at, answer_signal_id, note, decision_id, decision_title,
suggested_merges}]}`.
`question_id` and `subject` are the most-asked wording's; `signals`,
`distinct_users` and `conversations` count the whole group, each person and
conversation once. `wordings` lists every question in the group as
`{question_id, subject, status, signals, distinct_users, conversations,
last_seen_at, split}`, most-asked first, and `paraphrases` the other
wordings' ids. `group_id` is the stored group id once the group was closed or
merged (`null` while it is only grouped by Topic and wording); `split` is
`true` on a question an admin split out. `domain` is the group's owning domain
as `{domain_id, name, owners: [{user_id, name}]}` (`owners` are the people
with decision rights on it, empty when nobody has them yet, so admins decide),
or `null`. `suggested_merges` lists `{question_id, subject}` of other open
groups worded alike that the grouping above did not join, also across
Conversation Topics: two wordings
are alike when they share at least two content words and those make up at
least 60% of the shorter one's content words, after common question words are
dropped and simple plural and tense endings stripped, and a wording with a
negation (not, no, never, without) is never alike one without. A row names
only questions alike one of its own wordings, at most six, closest first. Nothing is merged until an admin merges it; empty
otherwise. History carries across signals prompt versions: each conversation
counts with the signals of the newest prompt version that captured it, and
`versions` maps a prompt version to the signals it contributes. `topics` lists
`{topic_id, topic_name, conversations}` for the Conversation Topics the
group's conversations fall in, most first. `status` is `open`, `answered`,
`dismissed` or `decided`, the group's latest decision; a closed group is
`open` again with `reopened: true` once a conversation no decision considered
asks one of its questions in a signal recorded after the decision
(re-analysing a conversation a decision saw does not reopen it, a paraphrase
asked before the decision joins the closed group, and older history joining
on a prompt bump reopens nothing). `samples` holds up to three `{source,
thread_id, conversation_end}`.
`GET /api/memory/open-questions/{question_id}` returns the group of any of its
wordings as `{question, conversations, paraphrase_group}`: `question` as in
the list, `conversations` holds the group's most recent conversations, newest
first and at most 200 (compare with `question.conversations` to tell a cut
list), as `{source, thread_id, conversation_end, prompt_version, topic_id,
topic_name}`, and `paraphrase_group` repeats the group's `{question_ids,
signals, distinct_users, conversations}`. `404 question_not_found` for an
unknown id; audited as `memory.signals_browse`, like the list.
`POST /api/memory/open-questions/{question_id}/answer` (`{"answer"}`, 1-4000
characters) records the answer as one direct memory signal (origin and source
`open_question`, kind `user_taught`, contact details masked), marks every
question in the group `answered` and queues a direct improvement run, so the
answer reaches review as an improvement proposal; it writes nothing to memory
itself. `PUT /api/memory/open-questions/{question_id}/dismissal` (`{"note"?}`)
dismisses the whole group and `DELETE` on the same path reopens it (`204`). A
company decision made on a decision request filed from a question closes its
whole group as `decided` too. Answer and dismissal return the group
(`OpenQuestionOut`); all three answer `404 question_not_found` for an unknown
id, and an answer is refused with `422 empty_answer` when blank and `409
question_decided` when the group is already closed (reopen it first).
`POST /api/memory/open-questions/merge` (`{"question_ids"}`, 2-200 ids) puts
the groups of those questions into one stored group and returns it (`422
nothing_to_merge` when the ids name fewer than two groups); a closed group
keeps its decision, so an open question merged into it closes unless it was
asked after the decision. `PUT /api/memory/open-questions/{question_id}/split`
takes that question out of its group for good (it is never grouped by Topic
and wording again, and a question split out of a closed group is open on its
own) and returns it; `DELETE` on the same path lets it group again (`204`). `PUT /api/memory/open-questions/{question_id}/domain`
(`{"domain_id"}`, `null` clears it) sets the owning domain of the question's
group and returns the group; `422 unknown_domain` for a domain that does not
exist. All of these need an admin's own credential and are audited as
`memory.open_question_answered`, `memory.open_question_dismissed`,
`memory.open_question_reopened`, `memory.open_questions_merged`,
`memory.open_question_split`, `memory.open_question_unsplit` and
`memory.open_question_domain_set`. Postgres-only: the typed `501` on the
DuckDB app-state backend.

`GET /api/memory/pipeline` (`days`, 1-90, default 7) is the improvement
loop's health, admin only: `stages` (one per job kind — `session-facets`,
`corporate-memory-improve`, `corporate-memory-check`,
`corporate-memory-recheck` — with queued/running `counts` and the last ten
runs' `status`, `created_at`, `finished_at`, `error` and a `summary` of their
counters), `cost` (corporate-memory LLM spend per purpose in the window),
`check_budget_usd` and `check_spent_today_usd`, `check_budget_state`
(`off` when the budget is 0, `ok`, `near` from 80% spent, `spent` when no
further check can start today, `over` when today's spend passed the budget, `too_small` when one check costs
more than the whole budget), `check_budget_too_small` (one check costs more than the whole budget, also
while the state is `over`), `check_estimate_usd` (what one check attempt is
expected to cost),
`check_budget_resets_at` (the next UTC midnight), `checks_waiting` (memory
proposals waiting for their checks, including those stopped by a spent
budget), `signals` (`by_kind`,
`by_origin`), `judgement` (per signal kind, the memory proposals approved as
they were, approved with edits and rejected in the window, plus those still
open), `embeddings` (`available`, and `fallback: "lexical"` when they are
not), `kai` (active and withdrawn Kai-note signals), `captures` (the
knowledge-signal references found in the window's conversations, `refs`, and
the buckets that add up to it: `stored`, `questions`, `dropped` by reason,
`pending`, `abandoned` and `untracked`, all counting references, plus
`pending_conversations` and `abandoned_conversations`) and
`unbacked_evidence` (`count` of open memory proposals with live signal evidence no
stored signal backs, and the oldest hundred as `proposals` with `id`,
`subject` and `status`).
`GET /api/memory/impact` (`days`, 1-90, default 14) is the improvement loop's
impact, admin only, over chat and analyst conversations:
`proposals_created`, `proposals_open`, `share_approved` (applied ÷ decided
among the window's proposals), `share_verified` (verified ÷ checked by their
memory checks), `items_delivered`, `conversations_attributed` and
`attributed_success_rate`, a `comparison` with conversations that used no
item (`basis` is `same_topics` when topic clustering has an active run, else
`all_conversations`), and `topics`, `categories` and `themes`: every
Conversation Topic with an attributed conversation, by its durable taxonomy
`node_id` with `name` and `parent_id`, and the same comparison rolled up to
Conversation Categories and Themes. A node's `unattributed` conversations
are those under it in a Topic that has an attributed conversation, so a
Category compares only the Topics where memory was used. `corpora` lists
`chat` and `analyst` with `conversations`, `conversations_attributed` and
`attributable`: an `analyst` corpus with no attributed conversation in the
window is not attributable yet (its clients may not report usage), and its
conversations are left out of every comparison rather than counted as
unattributed. Probe conversations are never counted. A share is `null` when
there is nothing to divide. Both are Postgres-only: the typed `501` on the
DuckDB app-state backend.

`GET /api/memory/proposals` (`status`, `limit`, `action` — one of `create`,
`update`, `retire` or `resolve_conflict`), `GET /api/memory/proposals/{proposal_id}`
and `PATCH /api/memory/proposals/{proposal_id}` are the rebuilt memory's review
queue, for an admin or a holder of a `memory_domain_curation` grant. A curator
sees the proposals that touch a domain they curate. A curator rejects only a
proposal whose domains are all domains they curate, and approves only when they
also curate every domain an edit sets, every current domain of the item an
`update` or `retire` changes, and every current domain of each item a
`resolve_conflict` retires; a proposal or item with no domain is the admins'.
Each proposal carries `audience_hint`, the scope the improvement agent's
signal suggested (`org-wide`, `team` or `engagement`; `null` when the proposal
did not come from the agent): a `team` or `engagement` proposal arrives with
scope `all` and is never auto-applied, so the reviewer sets the
`group:<id>` scope when approving it. A memory proposal waiting for its checks
carries `check_wait` (`null` otherwise, and always while the check budget is 0):
`position` (its place in the instance's check queue, oldest first, from 1),
`budget_spent` (today's check budget has no room for another check),
`budget_too_small` (one check costs more than the whole budget, so no reset
helps until an admin raises it) and
`runs_at` (the UTC midnight its checks resume when the budget is spent, `null`
when they run on the next check run). Every proposal, item and revision carries `scope`, the
Memory Scope: `all` or `group:<group id>` (a group by its id). `audience` is its deprecated
name: it is returned with the same value and still accepted on input for one more release.
A scope that does not parse, names an unknown group, or names a person or an agent is
refused with `422 invalid_scope`. A reject ignores edits. PATCH takes `{"decision": "approve" | "reject", "note"?,
"title"?, "statement"?, "entities"?, "scope"?, "domain_ids"?, "expected_statement"?, "expected_title"?, "as_new_item"?}` (or the
deprecated `audience`) and returns `{proposal, item}`; an approval applies the proposal in one transaction, and a
decided proposal answers `409 proposal_not_open`. `expected_statement` and `expected_title` are the wording the
approver was looking at: when someone edited the statement meanwhile, the approval answers `409 statement_changed`
and applies nothing. An `update` or `resolve_conflict` whose current item was retired answers `409 target_not_active`
unless the approval sends `"as_new_item": true`, which adds its statement as a new item instead (a
`resolve_conflict` still retires the other items it names); a `retire` whose item is already retired closes as
applied without changing the item. An unknown body field is a
`422`, and `entities` and `domain_ids` take at most 50 entries. Errors are
`{"detail": {"error": <code>}}`; a caller with no curation gets
`403 not_a_curator`, and an admin who paused their admin elevation and holds no
curation grant gets `403 admin_elevation_paused` (re-enable elevation, or a
curation grant gives them curator scope while paused).

Every proposal summary carries `target_scope`, the current scope of the item an
`update` or `resolve_conflict` revises (`null` for other actions). Approving a
proposal whose `scope` reaches more people than `target_scope` (a `group:` item
approved as `all`, or for another group) widens the item: only an admin may do
it, and anyone else gets `403 widening_needs_admin` and may approve it with
`scope` set back to `target_scope`. The `auto` policy never widens an item.

Every proposal summary also carries `evaluation`, the latest memory-check
evaluation in short (`{status, reason, baseline_rate, candidate_rate,
finished_at}`, `null` when never evaluated), and `retargeted_from`, the id of
the semantic-layer proposal it was moved over from (`null` otherwise). An
approval records on the proposal's payload `edited_fields`, the sorted list of
`title`, `statement`, `entities`, `scope` and `domain_ids` whose approved
value differs from the proposed one (empty when approved as proposed). A
proposal moved over from the semantic layer is admin-only: a curator neither
lists, reads nor decides it, even in a domain they curate, because its evidence
may quote conversations about data they cannot read.

`GET /api/memory/proposals/{proposal_id}` (and the `proposal` in a PATCH
response) carries `verification`: the proposal's latest memory-check
evaluation as `{evaluation_id, status, reason, baseline_rate, candidate_rate,
runs_per_arm, margin, cost_usd, started_at, finished_at}`, or `null` when it
was never evaluated. `POST /api/memory/proposals/{proposal_id}/evaluations`
(no body) puts an `unverified` or `verified` proposal back in the queue and
answers `202 {proposal_id, status: "drafted"}`; the next check tick (within
ten minutes) evaluates it again, past the limit the automatic retries keep.
Any other status answers `409 proposal_not_reevaluable`, an unknown proposal
`404 proposal_not_found`, and a curator outside the proposal's domains
`403 not_a_curator`. The request is audited as
`memory_check.evaluation_requested`.

`GET /api/memory/checks` (`proposal_id`, `item_id`, `status` — `active`
(default), `superseded` or `retired` — and `limit`, 1-200, default 50) lists
memory checks oldest first as `{checks: [{id, title, question, expectations,
expected_answer, must_not_say, origin, proposal_id, item_id, status,
runs_per_check, created_at}]}` (`expected_answer` is what a right answer says,
in plain words; `must_not_say` lists what only a wrong answer asserts); a
curator sees a check only when its proposal and its item (whichever it has)
are each in a domain they curate.
`GET /api/memory/checks/{check_id}` adds `runs`, the check's latest 20 runs
newest first (`arm`, `role`, `verdict`, `passes`, `attempts`, `detail`,
`cost_usd`, `created_at`, `evaluation_id`, and `label` and `outcome`, the run's
side of the comparison and how its attempts went or what failed, in plain
words), and `latest`, the check's most recent proposal or re-check evaluation
as `{evaluation_id, verdict, answers: [{label, outcome, answer, answer_right}]}`:
a one-sentence verdict ("helps" only when the lift reaches the evaluation's
margin) and, for each side, one answer whose grade matches most of that side's
answers, with that grade; regression runs never crowd it out; an unknown check answers
`404 check_not_found` and one outside a curator's domains `403 not_a_curator`.
No MCP tool exposes these three routes: an agent never runs or reads the
checks that decide what goes into its own memory.

Every proposal, item and check route here needs a person's own credential: a browser session or the
person's own personal access token. A credential acting for someone — a web-chat
runner or brokered chat token, an MCP-OAuth connector token, an agent or
co-session token, an agent PAT, a delegated PAT, a service account, the
scheduler's identity, or the `X-StorageApi-Token` header — gets `403` with a
plain-string `detail` naming the person-credential requirement, even when its
owner is an admin, so an agent never decides what goes into its own memory.

`GET /api/memory/items` (`status`, `domain_id`, `limit`),
`GET /api/memory/items/{item_id}` (with its `revisions` and `evidence`, the
evidence rows of the proposals behind those revisions, newest first, at most 50;
both carry `disputed`, true while an open proposal contradicts the item, and
`retired_at`; the single item also carries `open_proposals`, `[{id, action, title,
statement, role}]`, the open proposals the reader may see whose `role` is
`target` (it changes or retires the item) or `conflict` (it names the item as conflicting)),
`GET /api/memory/items/{item_id}/usage` (`limit`, 1-200, default 50: the chat
conversations that were delivered or retrieved the item, newest first, as
`{usage: [{source, thread_id, revision, kind, user_id, first_seen_at,
task_succeeded, outcome_type}], totals: {conversations, delivered, retrieved,
succeeded, with_facets}}`; `task_succeeded` and `outcome_type` come from session
analysis and are `null` for a conversation it has not analysed, and `totals`
counts distinct conversations) and
`POST /api/memory/items/{item_id}/retire` (`{"note"?}`, an unknown field is a
`422`) are the rebuilt memory's item store, under the same rules: a curator
reads the items that touch their domains, sees only the revisions written while
the item was in a domain they curate, and retires only one whose domains they
all curate. Retiring an item also closes its open `retire` proposals as applied, decided by
the person who retired it. A retired
item answers `409 target_not_active` on a second retire (which still closes a retire proposal left open), and an unknown one
`404 item_not_found`. Every one of these routes is
Postgres-only: the typed `501` on the DuckDB app-state backend.

While the `memory_decision_effects` switch is on, decisions state their effect
and leave a record. Every memory proposal (list and detail) carries `effects`:
`{retires: [{id, title, active}], reason, result: {item_id, revision}, moved_to_memory, moved_to}`
(`retires` names the items an approval retires, with `id` and `title` null for an
item in a domain the reader cannot see; `reason` is a retire proposal's reason;
`result` is the item and revision an applied proposal produced; `moved_to_memory`
marks a semantic-layer finding an admin moved to memory, and `moved_to` names the
memory proposal for an admin). A retired item's detail carries `retirement`,
`{retired_by_name, note, proposal_id}`: who retired it, the retire note or the
retire proposal's reason, and the proposal whose approval retired it when the
reader may open it. `GET /api/memory/reach` (`scope`, default `all`, and
repeated `domain_id`; admins, or a curator of every domain asked about) answers
`{shared_with, reaches_almost_no_one}` for a scope and domains before they are
approved, the same `shared_with` proposals and items carry;
`reaches_almost_no_one` is true when the scope's group cannot read the domains.
It answers `404` while the switch is off, when `effects` and `retirement` are
`null`. The retire `note` is kept on the item either way.

Source gaps found in conversations are kept apart from it as
`target_kind=source_gap`: the improvement agent writes every proposal it draws
from a `source_gap` signal there, never as a memory proposal, so `GET
/api/memory/proposals` lists them only with `target_kind=source_gap`
(admin-only; a curator gets `403 not_a_curator`). A source gap is never checked
and never auto-applied. A PATCH may reject (dismiss) it; an approval answers
`409 source_gap_needs_promotion`.

Each source gap's summary carries `gap_kind`: `fix` when it describes something
someone must correct in the data or documents, `knowledge` when it states lasting
knowledge. The improvement agent sets it from its typed `statement_kind`
(`finding` is a fix). A fix gap that names exactly one registered metric records
its `metric_id`, and `routed_to` says where the gap went: `{"to":
"metric_owner", "metric_id", "owner_user_id", "owner_name"}` while metric
governance is on and that metric has a live owner, else `{"to": "admins"}`. The
metric owner sees and dismisses that fix gap like an owned semantic-layer
finding (the evidence summary, never the excerpts), and `GET
/api/metric-catalog/{metric_id}/waiting` lists it with `target_kind:
"source_gap"`.

`POST /api/memory/proposals/{proposal_id}/promotion` promotes an open source gap
into a proposal reviewers decide, for an admin only (a curator gets
`403 not_a_curator`). Body: `{"to": "memory" | "semantic_model", "statement"?,
"domain_ids"?, "address"?, "op"?, "new_text"?}`. With `to: "memory"` (the
default) the gap itself becomes a memory proposal: same id, its evidence and its
rule statement kept (`statement` and `domain_ids` replace them when given),
status `drafted` so its memory checks run, and `promoted_from_source_gap: true`
on the summary. Like a proposal retargeted from the semantic layer, it stays
admin-only, because its evidence may quote conversations about data a domain's
curators cannot read; a blank `statement` is `422 empty_statement`, and a fix
gap is `422 fix_gap_not_knowledge`, since a fix someone must make is never
corporate memory. With
`to: "semantic_model"`, `address` and `op`
(`append_caveat` or `replace_text`) are required (`422
address_and_op_required`) and `new_text` is the proposed text: a semantic-layer
proposal opens as `POST /api/admin/semantic-findings` would open it, with the
gap's live evidence copied onto it, and the gap closes as `rejected` with
`policy_decision` `promoted`; the semantic finding's own errors apply
(`409 feature_disabled`, `404 model_not_found`, `422 model_not_source_owned`,
`422 volatile_count` with `counts`, …). The gap stays locked for the whole
promotion, so a concurrent dismissal or evidence withdrawal waits for it. Answers `200` with the proposal that now waits for
review. Errors: `404 proposal_not_found`, `422 not_a_source_gap`, `409
proposal_not_open`, `422 empty_statement`. Audited as
`memory.source_gap_promoted`.

The same queue also holds semantic-layer findings (`target_kind=semantic_model`,
opened by `POST /api/admin/semantic-findings` above). `GET /api/memory/proposals`
lists memory proposals unless `target_kind=semantic_model` is passed, and a
summary of a semantic proposal carries a `semantic` object: `model_id`,
`address`, `op`, `base_text` (the source's text), `current_text` (what readers
receive now), `new_text`, `probe_verdict`, `probe_reason` and
`supersedes_memory_item_ids`. Semantic proposals are admin-only: a curator
gets `403 not_a_curator` for the list, one proposal or a decision. A PATCH that
approves one may edit only `new_text`; any other edit field is `422
fields_not_editable`. An approval needs a `note` saying how the finding was
verified (`422 verification_note_required`), re-checks the text (`422
volatile_count` with `counts`, `empty_text`, `text_too_long`), the proposal
(`404 model_not_found` when its model is gone or no longer valid, `422
model_not_source_owned` when the model is no longer owned by a source, `422
unsupported_action`, `422 invalid_payload` when its stored address or `op` is
malformed) and the source (`409 base_changed` when the source's text under the address changed since
submission, `409 address_not_found` when it is gone, `409
duplicate_live_annotation` when another `replace_text` annotation is live at
the address, ignoring letter case, `409 annotation_not_live` when the annotation an `update` or
`retire` targets is no longer live, `422 effective_document_invalid` when the
result would not validate), and answers `409 feature_disabled` while the
switch is off. The response's `annotation` is the annotation written (or
retired), in the admin shape of `GET /api/admin/semantic-annotations`, and
`item` is null. A rejection writes nothing to the model.

`POST /api/memory/proposals/{proposal_id}/retargeting` moves an open
semantic-layer proposal to memory, for an admin only (a curator gets
`403 not_a_curator`). Body: `{"to": "memory", "statement"?, "domain_ids"?}`;
`to` accepts only `memory`, because moving a memory proposal to the semantic
layer needs an address and a data probe. In one transaction the semantic
proposal is closed as `rejected` with `policy_decision` `retargeted`, and a
memory `create` proposal opens with every live evidence row copied, the given
`statement` (default: the proposed `new_text`), the given `domain_ids` and
audience `all`; it answers `201` with that proposal, whose `retargeted_from`
names the semantic one, and queues its memory checks. The new proposal is
admin-only. Errors: `404 proposal_not_found`, `422 unsupported_target_kind`
for a memory proposal, `409 proposal_not_open` for a decided one and
`422 empty_statement`. Audited as `memory.proposal_retargeted`.

`PUT /api/memory/proposals/{proposal_id}/statement` rewrites the statement of a
waiting memory proposal and checks it again. Body: `{"statement",
"expected_statement", "title"?}`; `expected_statement` is the statement the
editor started from. It needs a person's credential (an agent credential is
refused) and the right to decide the proposal: an admin, or a curator of every
one of its domains; the owner of a metric a semantic-layer finding is about
cannot edit, because that finding has no statement. In one transaction the
proposal's statement (and title) is replaced, its directive findings are
scanned again, the checks the check runner drafted are retired (checks a
reviewer wrote are kept) and the proposal goes back to `drafted`. Then the
check run is requested. Answers `200 {proposal, retired_checks, checks}` where
`checks` is `queued`, `waiting` (the next check tick picks it up) or
`budget_spent` (it runs once the daily check budget resets) or `disabled` (checks are off or the budget is 0). `expected_title`, when sent, must match the current title or the answer is `409 statement_changed`. Errors:
`404 proposal_not_found`, `403 not_a_curator`, `422 unsupported_target_kind`
(not a memory proposal), `409 proposal_not_open` for a decided one,
`409 proposal_evaluating` while its checks run, `409 statement_changed` when
the current statement is not `expected_statement` (someone edited it first),
`422 empty_statement` and `422 nothing_to_edit` when neither statement nor
title differs. Evaluations from before the edit no longer count: `verification` and
`evaluation` are `null` until the new run starts, and an approval before then
is recorded `unverified`. The new statement and title have contact details redacted, as a new proposal's do. The proposal then carries `original_statement`, the wording as first proposed, in the detail answers an admin reads and never for a curator or in a list; `discard_original: true` deletes it (admins only; a curator gets `403 admin_only_option`; the audit event records only that it was discarded). It is never copied into the approved item. Audited as `memory.proposal_statement_edited`; the
text itself is not logged.

`POST /api/memory/proposals/{proposal_id}/merge` merges another waiting memory
proposal into this one, for two proposals that state one piece of knowledge,
such as a recipe and its caveat. Body: `{"other_id", "statement",
"expected_statement", "expected_other_statement", "title"?}`; `statement` is
the combined statement the reviewer wrote, and the two `expected_*` fields are
the statements they saw. It needs a person's credential and the right to
decide both proposals: an admin, or a curator of every domain they name. Both
must be waiting memory proposals of the same domains and the same scope, and
the same action on the same target: two `create`s, or two `update`s of one
item. In one transaction this proposal takes the statement (and title), both
entity lists, the narrower audience hint (a team hint is never loosened to
organisation-wide, so a merge never makes a proposal auto-apply that would not
have), upstream approval only when both proposals had it, the other proposal's
evidence (rows it already had live are not repeated) and the checks
a reviewer wrote for the other proposal; the checks the check runner drafted
for either are retired, this proposal goes back to `drafted` and lists the
other in `merged_from`, and the other closes with status `merged`, its
`merged_into` naming this one, so it is never approved or delivered. Then the
check run is requested. Answers `200 {proposal, merged, moved_evidence,
retired_checks, checks}`, with `checks` as for a statement edit. Errors:
`404 proposal_merge_disabled` while the `memory_proposal_merge` switch is off,
`404 proposal_not_found`, `403 not_a_curator`, `422 same_proposal`,
`422 unsupported_target_kind`, `409 proposal_not_open`, `409 proposal_evaluating`
while either's checks run, `422 different_domains` (or a proposal in no
domain), `422 different_scope`, `422 not_mergeable` (another action, a
different target, or a proposal naming a contradicted item), `409 statement_changed` and `422 empty_statement`. The
statement has contact details redacted. Every proposal carries `can_merge`,
whether the signed-in reviewer may merge it, and `merged_from` / `merged_into`;
`status=merged` lists the merged ones. Audited as `memory.proposals_merged`;
the text itself is not logged.

With the same switch on, the improvement agent keeps knowledge about one task
in one proposal: before it opens a new `create` proposal it asks a model
whether the knowledge belongs in one of the nearest open `create` proposals of
exactly the same domains and scope (at most three), and if so writes one
combined statement into that proposal, adds the new evidence and entities,
keeps the narrower audience hint and requeues its checks, instead of opening a
second one. A proposal whose checks are running,
or that carries a conflict, a reopened rejection or upstream approval, is
never combined into.

### `/api/metrics` — Metric catalog (user-facing)

- /api/metrics
- /api/metrics/{metric_id}
- /api/metric-approvals/{metric_id}
- /api/metric-approvals/{metric_id}/preview
- /api/metric-approvals/{metric_id}/reference
- /api/metric-approvals/{metric_id}/revoke

Everything on this family that concerns approvals sits behind the `metric_governance` switch
(`features.metric_governance_enabled`, off by default): while it is off,
`/api/metric-approvals/*` and `/api/admin/metric-owners/*` answer `404 feature_disabled`, and
`GET /api/metrics` and `GET /api/metrics/{metric_id}` carry no `approval` or `capabilities`.

`GET /api/metrics` keeps its default envelope (`{metrics, count}` with full rows).
Two opt-ins turn it into the catalog the Metrics page reads: `view=summary` drops SQL
and contract from each row, adds `domain` (empty for a metric projected from a semantic
model, whose `category` is the model's name) and `model` (the declaring model with its
object link, only when the caller can read it) and returns `facets` counted over the
readable metrics matching `q`; `include=approval` adds each row's `approval` block and
`capabilities` (`can_manage`: the owner or an admin with a person's own credential;
`can_assign_owner`: an admin with one). `q` searches name, display name, synonyms,
description and exact id; `domain`, `source`, `owner` (`mine`, `unassigned`, `all`)
and `state` (`approved`, `lapsed`, `none`) narrow the rows; `preset=attention` keeps
the metrics the caller must act on: their own `none` or `lapsed` metrics and, for an
admin, also unassigned and every `lapsed` one. On the DuckDB app-state backend the
catalog still answers: rows carry `approval.state` `unavailable`, capabilities are
false, `governance` is false and the governance filters are ignored.

`GET /api/metrics/{metric_id}` also carries `capabilities`, `domain` and `model`, and an `approval` block: `state` is `approved`
(the live definition still hashes to a non-revoked approval), `lapsed` (an
approval exists but the definition changed since) or `none`, with `approval_id`,
`definition_hash`, `owner`, `approved_by`, `approved_at`, `admin_override`,
`max_age_s` and the approved `contract`. `scope` is always `contract`: the approval certifies the contract's
calculation, which is what verified numbers use, not the metric's canonical `sql`
text. The contract `aggregate` must equal the metric's own `expression` when it has
one (`422 aggregate_mismatch`); predicates, dimensions and grains are the approver's
explicit additions. Deleting a metric through `DELETE /api/admin/metrics/{metric_id}`
revokes its approvals and removes its owner. On the DuckDB app-state backend `state`
is `unavailable`.

A metric is approved under an explicit contract: one registered `table`, one
`aggregate` expression, the `required_predicates` that always apply, the
`time_column`, `timezone` (`UTC` only), the `dimensions` a caller may break down
or filter by and the `grains` (`day`, `week`, `month`). Only column references,
literals, arithmetic, CASE/COALESCE/NULLIF/CAST, comparisons, IN, BETWEEN,
IS NULL and the aggregates SUM, COUNT, COUNT(DISTINCT), AVG, MIN, MAX are
accepted; anything else is refused with `422 metric_not_eligible` and a list of
`findings`. Every column the contract references must exist in the table's
profiled columns (`unknown_column`); a table with no column metadata yet is not
eligible (`columns_unknown`; refresh the table's profile and retry). The contract's time
column must be a DATE or TIMESTAMP column of the registered table's current
schema (`time_column_not_temporal`, checked identically by the preview and by
the approval) unless the contract sets `time_column_cast` to `DATE` or
`TIMESTAMP`, which makes the compiler use `TRY_CAST` on the time column. With a
cast, every verified run also counts rows whose non-null time value does not
convert; any such row makes the run unverified with reason `invalid_time_values`,
and the reference comparison refuses with `422 invalid_time_values`. Approval mutations need a person's own session or
personal access token; sandbox and agent credentials get 403.

- `GET /api/metric-approvals/{metric_id}/preview` (owner or admin) returns a
  contract prefilled from the metric row, its `definition_hash`, the
  `metric_definition_hash` of the row alone, `eligible`/`findings`, the metric's
  `canonical_sql` and warnings: the prefilled predicates come from the metric's
  `filters` and must be checked against `canonical_sql`. The optional query
  parameter `time_column_cast` (`DATE` or `TIMESTAMP`) previews a contract with
  that cast and adds a warning with the count of unconvertible time values.
- `POST /api/metric-approvals/{metric_id}/preview` (owner or admin) takes the draft
  being edited (`time_column`, `time_column_cast`, `required_predicates`, `dimensions`,
  `grains`) and returns the same preview computed from the draft instead of the metric
  row. It saves nothing.
- `PUT /api/metric-approvals/{metric_id}` (owner or admin) takes `contract`,
  `max_age_s` (at least 60) and `expected_definition_hash` and creates a new
  immutable approval. `409 definition_changed` (with `current_definition_hash`)
  means the metric changed since it was reviewed; `409 owner_required` means no
  owner is assigned yet; `422` carries the contract findings. An admin who is
  not the owner approves with `admin_override` recorded.
- `POST /api/metric-approvals/{metric_id}/revoke` (owner or admin) takes a
  `reason` and revokes the metric's non-revoked approvals.
- `PUT /api/metric-approvals/{metric_id}/reference` (metric owner or admin, and also the
  certification's reference owner or an admin: `403 reference_owner_required`; person credential)
  couples the metric to a certified query's result. The body is
  `certified_query_id` (an id or a slug) and `reference_request`: `from` and `to`
  (ISO dates, a half-open period), optional `filters`, `dimensions` (must be empty)
  and `grain` (must be null); the comparison is scalar only. The metric must be
  `approved` (`409 approval_required`) and the query certified and current
  (`409 certification_required`, `409 certification_stale`). The metric's approved
  contract is compiled with the request and run as the certification's reference
  owner through the same authorized query path as the certification; its `value` is
  compared with the certification's expected result, which must hold exactly one
  row with a `value` column (`422 reference_not_scalar`), under the certification's
  tolerance. A NULL equals only a NULL, and an empty result equals only an expected
  empty result. A difference answers `422 reference_mismatch` with a bounded `diff`,
  a failed run `422 reference_execution_failed`, which carries a `category`
  (`bind_error`, `conversion_error`, `timeout` or `other`) for the reference owner
  or an admin only. A successful call replaces any
  earlier coupling and answers the approval block, whose `reference` member holds the
  link, `last_comparison` and `last_compared_at`. `DELETE` on the same path answers
  `204` and removes the coupling (`404 reference_not_set`); existing approvals are kept.

- `PUT /api/metric-approvals/{metric_id}/policy` (owner or admin) takes
  `refresh_on_open` and sets whether reports may refresh the metric's verified
  numbers when a reader opens them. It returns the `approval` block, which
  carries `refresh_on_open`. The policy is outside the definition hash.

Approving a coupled metric repeats the comparison against the candidate contract
before the approval is created (a mismatch shows its `diff` only to the reference owner or an admin) and records `reference_certification_id` and
`reference_request_hash` on it; `409 reference_changed` means the certification or
the coupling moved while it ran. `approval.reference.state` is `ok` or `lapsed`; it
lapses, with a `reason`, when the certified query is deleted, its certification is
revoked, stale or replaced by a newer one, or its scheduled check last failed.
This is informational: a lapse never revokes the approval. The association lives on
the metric; `metric_id` on a certified query is an informational label that couples
nothing, and `linked_metric_ids` on the query's detail lists the metrics that
reference it.

Audited as `metric.approve`, `metric.revoke`, `metric.policy_update`, `metric.reference_set` and
`metric.reference_clear`. Postgres app-state only.

### `/api/my-stack` — User stack subscriptions

- /api/my-stack
- /api/my-stack/curated/{marketplace_id}/{plugin_name}

### `/api/notifications` — Notification inbox (user-facing)

- /api/notifications
- /api/notifications/unread-count
- /api/notifications/{notification_id}
- /api/notifications/{notification_id}/read
- /api/notifications/{notification_id}/unread
- /api/notifications/read-all
- /api/notifications/seen

  The caller's own notification inbox: what happened, why they got it, and
  where to act. Only the caller's rows; no admin view of anyone else's inbox.
  Auth: an interactive session or the caller's own PAT (full or `stack`
  surface, so `agnes` and the MCP connector work); an agent profile's
  principal or PAT, a scheduler token and a Storage API token are refused
  (`403`), because an inbox reaches beyond any agent's scope. Postgres-only:
  typed `501 requires_postgres_backend` on the DuckDB app-state backend.

  `GET /api/notifications?unread=true&limit=50&before=<cursor>&section=needs_you|updates`
  — `200 {items: [{id, kind, title, body, url, reason, target_type, target_id,
  created_at, read_at, resolved_at, resolution, resolved_by_you, needs_you}], next_cursor}`,
  most recent activity first (`coalesce(resolved_at, created_at) desc, id
  desc`, so a handled item sorts by when it was handled). `needs_you` is
  true while the item asks the caller to do something not done yet;
  `section=needs_you` lists only those, `section=updates` everything else.
  `resolved_at`/`resolution` say when and how the work was handled; when the
  caller handled it, `resolved_by_you` is true and a resolution naming the
  actor reads "... by you" instead of the caller's own name. `limit` is 1-200; pass the previous page's `next_cursor` as
  `before` (null on the last page; a malformed cursor is `400
  invalid_cursor`). `reason` is derived from `kind` ("You own this
  artifact", "You were mentioned", …). `url` is an in-app path or an
  `https://` link on this instance's own host or its artifacts reader host;
  any other link is dropped when the item is stored. `target_type`/`target_id`
  name the record the item is about (e.g. `artifact_access_request`) so an
  agent can act through that domain's own tools. Reading an item resolves
  nothing; `unread=true` leaves handled items out.

  `GET /api/notifications/unread-count` — `200 {count, needs_you,
  needs_you_new, updates_unread}`: the bell's numbers. `needs_you` counts
  open to-dos, `needs_you_new` the open to-dos that arrived or came back
  after the caller last called `POST /api/notifications/seen` (every one
  until the first call), whether read or not, `updates_unread` unread
  updates; `count` is every unread, unhandled item.

  `POST /api/notifications/seen` — `204` with no body: records that the
  caller has just looked at the Inbox. Only `needs_you_new` moves; no item
  becomes read. Idempotent, caller-scoped, no request body. Audited as
  `notification.seen`. CLI: `agnes notifications seen`; no MCP tool.

  `POST /api/notifications/{notification_id}/read` — `200 {id, read: true}`;
  idempotent; `404 notification_not_found` for an id that is not the
  caller's. Audited as `notification.read`.

  `POST /api/notifications/read-all?section=needs_you|updates` — `200
  {marked}`: marks the caller's unread items created up to the moment of the
  request, only in `section` when given; items arriving meanwhile stay
  unread. Audited as `notification.read_all`.

  `POST /api/notifications/{notification_id}/unread` — `200 {id, read:
  false}`; idempotent; `404 notification_not_found` for an id that is not the
  caller's. Audited as `notification.unread`.

  `DELETE /api/notifications/{notification_id}` — `204` with no body;
  `404 notification_not_found` for an id that is not the caller's; `409` with
  a plain sentence when the item still waits on the caller (work that needs
  them cannot be deleted until it is handled). Audited as
  `notification.delete`.

  `DELETE /api/notifications?section=updates&read=true` — `200 {deleted}`:
  deletes every update the caller has already read; unread updates and work
  that still needs them are kept. `section` must be `updates` and `read`
  must be `true` (`422` / `400` otherwise). Audited as
  `notification.delete_read`.

  Items are kept 90 days. CLI: `agnes notifications list [--unread]
  [--needs-you|--updates] [--limit N] [--before CURSOR] [--json]`,
  `agnes notifications read <id>|--all [--needs-you|--updates]`,
  `agnes notifications unread <id>`,
  `agnes notifications delete <id>|--read --updates`,
  `agnes notifications count [--json]` (`GET /api/notifications/unread-count`,
  all four counters plus `source: server`),
  `agnes notifications seen [--json]` (`POST /api/notifications/seen`; moves
  only the "new" count, never read or handled state). MCP:
  `notifications_list` (with `before` and `section`), `notification_mark_read`
  (with `section` alongside `all`), `notification_mark_unread`. Deleting has
  no MCP tool.

### `/api/query` — Data queries

Successful internal-table queries write `query.internal` under the original
principal's audit identity: agent owner, data-app viewer, or no individual user
for a shared session. `params.principal` names `kind`, `session_id`, `agent_id`,
`owner_user_id`, `caller_user_id` and `viewer_user_id` (absent identifiers are
`null`). The shared-session and agent row filters continue to return no
internal rows; audit attribution does not grant the owner's access.

Execution uses the live admin setting `query.timeout_s` (default 600 seconds).
Interrupted local and internal queries return `400` with
`detail: "Query error: query timed out"`. When the client disconnects, the
running local or internal statement is interrupted at once (except a data-app
query that enters the shared query cache's single flight) and the audit row records
`query cancelled because the client disconnected`. Direct remote transports receive
the remaining deadline and retain their shorter engine limits. BigQuery
extension interruption is best effort, with its job timeout as a backstop.
The limit covers statement execution, not the preparation of catalog routing,
BigQuery dry runs or internal-table copies. It does not cap concurrent queries.

A non-admin statement is refused `503 catalog_gate_unavailable` when Agnes
cannot list the attached source catalogs. A refusal of a direct table path
names a registered table only when the caller is granted it:
`bq_path_access_denied`, `sf_path_access_denied`, `kbc_path_access_denied`
and `databricks_access_denied` carry no `registered_as`, and a path whose
policied registered row the caller is not granted answers that
`*_access_denied` reason rather than `bq_path_policied`, `sf_path_policied`,
`kbc_path_policied` or `dbx_path_policied`. The `*_path_policied` answers,
with `registered_as` and a hint, are for a policied row the caller is granted.
A policy that fails on a table the caller is not granted answers like any
table they cannot read (`403 bq_path_access_denied` for a BigQuery path);
`500 policy_error` carries `table` only when the caller is granted it.

The rows of one answer are capped by `query.max_result_bytes` (approximate
bytes, default 256 MiB) as well as by `limit`: once the next row would pass
the cap, the answer holds the rows that fit and `truncated: true`, so
`row_count` can be lower than `limit` on a truncated answer. The same cap
applies to `POST /api/query/hybrid`.

A statement longer than `query.max_sql_bytes` (UTF-8 bytes, default 1 MiB)
is refused `413` with `detail.error: "sql_too_long"`, `sql_bytes` and
`max_sql_bytes`, before it is parsed. The same cap and answer apply to
`POST /api/query/hybrid` (the statement and each `register_bq` sub-query) and
to the `where` and `from_query` of `POST /api/v2/scan` and
`/api/v2/scan/estimate`.

With `features.access_policy_remote_surfaces` on, `POST /api/v2/scan/estimate`
with `from_query` prices that statement after the same guards and access-policy
rewrite `POST /api/v2/scan` applies to it (a BigQuery dry run with the policy
body bound as query parameters; on Databricks a `COUNT(*)` over the policied
plan with `estimated_scan_bytes: null`), and `engine` names which branch priced
it. With the switch off the estimate ignores `from_query` and prices the whole
table named by `table_id`.

Before a statement runs, Agnes parses it with DuckDB and checks every table and
function it uses. Refusals:

| Status | `error` | Meaning |
|---|---|---|
| 400 | `sql_not_parseable` | DuckDB cannot parse the statement; `message` carries DuckDB's error. |
| 400 | `sql_not_inspectable` | The statement cannot be checked (a `PIVOT`/`UNPIVOT` statement); rewrite it with `CASE WHEN` and `GROUP BY`. |
| 400 | `sql_empty` | The statement is empty: blank, only whitespace or comments, or only `;`. |
| 400 | `sql_not_select`, `sql_multi_statement` | Not a single read-only `SELECT`. |
| 413 | `sql_too_long_to_inspect` | Longer than `query.max_inspected_sql_bytes` (default 256 KiB). |
| 400 | `sql_function_not_allowed` | `function` is not on the allowlist. |
| 400 | `sql_file_reference` | `path` is read by DuckDB as a file, including database files such as `.duckdb`, `.db`, `.ddb` and `.sqlite`. |
| 400 | `sql_reference_not_found` | Admins only: `table` does not exist. |
| 400 | `sql_catalog_metadata` | Catalog listings (`information_schema`, `duckdb_*`, every `SHOW TABLES`/`SHOW SCHEMAS`/`SHOW DATABASES` form, also inside a subquery), for every caller; `detail` is a plain string. Use `agnes catalog` or the `catalog` MCP tool instead. |
| 503 | `catalog_gate_unavailable` | `detail` is `{reason, hint}`; the catalog inventory could not be read, retry later. |

A table outside your stack, or one that does not exist, answers a non-admin
`403` with the same text. Direct paths into the `bq`, `sf`, `kbc` and `dbx`
catalogs keep their per-engine refusals above; named Keboola connection
catalogs `kbc_<id>` are refused for non-admins. A statement that runs whole on
BigQuery or the Databricks warehouse is not inspected by this check; the
BigQuery and Databricks guards above apply to it.

`POST /api/query/hybrid` (admin-only) applies the same check to its statement:
literal file paths, functions off the allowlist and unparseable SQL are
refused `400`, a statement over the inspection limit `413`
(`sql_too_long_to_inspect`), and an unreadable catalog inventory `503`
(`catalog_gate_unavailable`).

A statement that runs on BigQuery is refused `400` with
`detail.reason: "bq_sql_read_differently"` when BigQuery would read one of its
strings or comments differently than Agnes's checks, which read it as DuckDB
does: a backslash inside a quoted string, a `#` comment, a `/* */` comment
nested in another, or a quote or comment marker inside another string or
comment. The same applies to `agnes snapshot create --from-query` and
`POST /api/v2/scan` with `from_query`. Write such a statement without
backslashes in strings, with `--` comments, and without nesting.

`POST /api/query/hybrid` refuses a statement that calls `bigquery_query`,
`bigquery_scan`, `bigquery_execute`, `bigquery_jobs`, `query_table` or
`query` (`Blocked SQL pattern`, `details.blocked_keyword` names the
function): each takes a SQL string or table name built at run time, which
cannot be checked.

`POST /api/query` and `agnes snapshot create --from-query` refuse, for
admins too, a statement that calls any BigQuery extension function
(`bigquery_query`, `bigquery_scan`, `bigquery_execute`, `bigquery_jobs`, or
any other `bigquery_*` function) with `400`: such a call runs under the
service identity, outside the registry and RBAC. Name the registered table
instead.

A read of a BigQuery table whose enforcement mode Agnes cannot work out (the
registry, the connections or the project settings unreadable, a stored mode
that is not `service` or `passthrough`, a pin to a non-BigQuery connection)
answers `503 enforcement_unresolvable` with `Retry-After: 5` and runs nothing;
so do a mode-changing admin write and `GET /api/sync/manifest`.

A statement that reads passthrough and service BigQuery tables together is
refused `400 mixed_enforcement_unsupported` (`passthrough_tables`,
`service_tables`). While any BigQuery table reads as passthrough, a statement
run under the service identity is checked against the objects it names and
the base tables BigQuery reports it reads; one that reads as passthrough is
`403 passthrough_path_unsupported` (`tables`), and a statement Agnes cannot
parse or BigQuery cannot dry-run is `passthrough_path_unsupported` too. A
non-admin's statement on that path names BigQuery objects by catalog name
only: a backtick-quoted path (a quoted name holding a dot, dash or space, or
followed by a dot), a multi-part table name or a project number is refused
`403 passthrough_path_unsupported` (`found`) before anything runs, while a
plain quoted identifier such as a column `` r.`orders` `` is allowed; the same
applies to the `where` of `POST /api/v2/scan` and `/api/v2/scan/estimate`.
BigQuery pipe syntax (`|>`) is refused on that path for everyone, admins and
`/api/query/hybrid` included (`403 passthrough_path_unsupported`). A
materialized table built from tables that now read as passthrough, or with no
record of what it read, is refused the same way. See
[`source-permissions.md`](source-permissions.md#service-statements-while-any-table-reads-as-passthrough).

`POST /api/query` accepts `dry_run: true`, which answers what a real run
would do and executes nothing. The statement goes through every check a real
run applies (SELECT-only, access and stack, catalog names, access policies,
cross-engine, the BigQuery guards) and, for a statement the server's DuckDB
runs, binds it with `EXPLAIN` so an unknown table or column is refused too, so
a statement a real run refuses is refused the same way with the same status
and reason (the excerpt of the statement DuckDB quotes in a bind error starts
with `EXPLAIN`); the only engine calls are the BigQuery dry run the scan cap
already needs and that bind. A statement on the internal tables
(`agnes_sessions`, `agnes_audit`, ...) is bound the same way, over the same
tables a real run reads. Where a real run first copies the readable rows into
a per-request database (always on Postgres; on DuckDB for every caller except
an admin who reads every referenced table with no row filter or column mask),
the dry run builds that copy too, up to the 1,000,000-row cap, and is refused
over the cap as a real run is. The `200` body is
`QueryDryRunResponse`, not `QueryResponse`: `dry_run: true`; `engine`
(`duckdb`, `bigquery` or `databricks`), where a real run would execute it;
`estimated_bytes` (BigQuery's dry-run scan size; `null` for DuckDB and
Databricks, which has no dry run, with `estimated_bytes_note` saying why);
`scan_cap_bytes` and `would_exceed_scan_cap` (the verdict of the
`data_source.bigquery.bq_max_scan_bytes` cap, reported instead of refused so
the estimate stays readable, with `scan_cap_suggestion` when it would refuse);
`rewritten_sql`, the engine-native statement after catalog names are resolved
to physical tables, without the row-limit wrapper Agnes adds; and `row_scope`
as on a real run. When any table the statement touches carries an access
policy, `rewritten_sql` is `null` and `rewritten_sql_withheld` is
`"access_policy"`, for admins too. A statement that reads BigQuery under the
caller's own identity (passthrough) makes no BigQuery call: `estimated_bytes`
is `null`, `would_exceed_scan_cap` is `null`, and `scan_cap_bytes` is the cap
BigQuery enforces when the statement runs. Neither the daily byte quota nor
the chat-session budget is charged. Each dry run writes the audit action
`query.dry_run` (SQL hash, engine, estimate; never the SQL text); refusals
write it with an error result. A server that predates the field would ignore
`dry_run` and run the statement, so the server advertises the `query-dry-run`
token in `X-Agnes-Accepts` and clients check it against the live server
before every dry run, never from a cached value (the CLI and the stdio MCP
server do). CLI: `agnes query --dry-run [--scope auto|local|server] [--json]`;
a statement that would run on the caller's machine is reported with
`check_note` and not checked. MCP: the `query` tool's `dry_run` argument.

- /api/query
- /api/query/hybrid

### `/api/recipes` — Recipes (user-facing)

- /api/recipes
- /api/recipes/{slug}
- /api/recipes/{slug}/detail — typed JSON sibling of the `/catalog/r/{slug}`
  Jinja/SPA page (#3132); same RBAC as `GET /api/recipes/{slug}` (admin sees
  every recipe incl. drafts, non-admin needs a `resource_grants` row on a
  `prod` recipe), 404 on no access or an unknown slug. Adds the recipe's
  related tables resolved to id + name. `exempt:ui_support` audit posture —
  web-page-only, no CLI/MCP surface.

### `/api/scripts` — Scheduled scripts

With super admin mode on, `POST /api/scripts/deploy`, `POST /api/scripts/run` and `POST /api/scripts/{script_id}/run` need a super admin (`403 super_admin_required`), because a script runs code on the server. `GET`, `DELETE` and `run-due` stay admin-only, so scripts deployed before the mode was turned on keep running on schedule; the operator reviews `GET /api/scripts` when enabling it.

- /api/scripts
- /api/scripts/deploy
- /api/scripts/run
- /api/scripts/run-due
- /api/scripts/{script_id}
- /api/scripts/{script_id}/run

### `/api/settings` — User settings

- /api/settings
- /api/settings/dataset

### `/api/setup-advanced` — Advanced setup guide (user-facing)

The `/setup-advanced` page as Markdown, with the instance's brand and the
analyst's local workspace folder name (`workspace_dir`) filled in. Shipped
reference text; nothing in it depends on who asks and no secret is in it. Any
authenticated user.

- /api/setup-advanced

### `/api/setup/install` — CLI install page data (public)

What the `/setup` page shows: this server's URL, the release version (`null`
on a development build), the CLI profile name suggested for a second instance,
whether the caller is signed in and, for a signed-in caller only, the setup
script the page copies for Claude Code (the admin override from
`/admin/initial-workspace` when one is set). The script carries no token.
No authentication required; a signed-out caller gets `script: null`.

- /api/setup/install

### `/api/slack` — Slack integration

- /api/slack/bind
- /api/slack/commands
- /api/slack/events
- /api/slack/interactivity

### `/api/source-credentials` — Your own source accounts

When a source reads with each person's own credential (a BigQuery connection
or table in `passthrough` enforcement mode, Postgres app-state only;
the DuckDB backend answers the typed `501`), a person connects their own
Google account here. Every route acts for the signed-in person only: service
accounts, system identities, agent and data-app PATs, Keboola header users
and view-as are refused.

Modes, prerequisites, which paths serve passthrough data and every refusal
reason (`credential_missing`, `protected_in_source`, `session_not_private`,
`session_private`, …) with its next step:
[`source-permissions.md`](source-permissions.md).

- `GET /api/source-credentials/{connection}/connect` — browser navigation;
  302 to Google's consent screen (offline access, PKCE, `login_hint` = your
  email). Without a session it bounces through `/login`. This is the
  `connect_url` a `credential_missing` / `credential_expired` refusal carries.
  Only `bigquery` in Phase 1 (else 404). Lands on `/settings/connections` with
  `connect_error=passthrough_not_enabled` (or `enforcement_unresolvable`) and
  parks nothing when no BigQuery table reads as passthrough; six starts a
  minute per person, counted through the coordination backend
  (`rate_limited`). Optional `next` (a same-origin path, signed into `state`):
  the callback returns there on success and on every failure instead of
  `/settings/connections`; sign-in through a provider other than Google redirects
  here with it.
- `GET /api/source-credentials/callback` — Google's redirect target
  (`<public URL>/api/source-credentials/callback` must be an authorized
  redirect URI of the instance's Google sign-in client). Verifies the signed
  `state` (600 s, bound to the signed-in user) and consumes its single-use
  flow, exchanges the code, and requires the verified id_token `email` to
  equal your Agnes email (`email_verified` true; domain exact, non-ASCII in
  IDNA form, the part before `@` case-insensitive only when ASCII) and the
  granted scopes to include the BigQuery scope. 303 to
  `/settings/connections?connected=bigquery`, or `?connect_error=<code>` with a fixed
  code (`state_invalid`, `flow_consumed`, `session_mismatch`,
  `identity_mismatch`, `scope_not_granted`, `public_url_unset`, …); nothing is
  stored on failure.
- `GET /api/source-credentials` — `[{"connection", "connected", "status"
  (active|expired|not_connected), "display_key", "updated_at", "required"}]`;
  never token material. CLI `agnes sources status [--json]`, MCP
  `source_credentials_status`.
- `DELETE /api/source-credentials/{connection}` — 204; revokes at Google
  (best effort, never blocks) and deletes your credential. CLI
  `agnes sources disconnect bigquery`.

`agnes sources connect bigquery` prints the connect URL and, in a terminal,
opens it and waits for the connection.

- /api/source-credentials
- /api/source-credentials/callback
- /api/source-credentials/{connection}
- /api/source-credentials/{connection}/connect

### `/api/stack` — Stack subscriptions

`resource_id` on `POST /api/stack/subscribe` and `DELETE /api/stack/subscription/{resource_type}/{resource_id}` accepts the resource id or its slug; an unknown reference answers `404 no_such_resource` to an admin and `403 no_grant` (subscribe) to anyone else, and a reference matching two different resources answers `409 ambiguous_resource_reference`. For a non-admin, the reference is resolved only among the resources `GET /api/stack` lists for them, so a resource it does not list is answered exactly like an unknown one (`403 no_grant` on subscribe, a silent `204` on unsubscribe) even when its slug equals a listed resource's id; an unsubscribe of an unlisted reference still drops the caller's own subscription to it, so a resource hidden after the subscription does not download again once shown.

- /api/stack
- /api/stack/browse
- /api/stack/subscribe
- /api/stack/subscription/{resource_type}/{resource_id}
- /api/stack/artefacts/candidates
- /api/stack/artefacts/{corpus_id}

### `/api/store` — Marketplace flea-market store

`POST /api/store/entities/builder/turn` runs one turn of the `/skills`
builder's conversation. It takes `{type, message, history, draft}` and returns
`{reply, patch, suggestions}` — and it writes **nothing**: a Library entity has
no row until the author saves it, so the draft lives in their browser and the
patch is merged there for them to review. The model's output is untrusted:
only the fields that type allows survive (a `plugin` patch can never carry a
`body` — its contents are an uploaded archive), a category must be one the
server actually offers, and everything is length-capped. With no AI credential
configured it answers `503 builder_llm_unavailable` and the form stays fully
usable by hand.

`POST /api/chat/sessions` accepts an optional `preview_skill` (`{name, body}`)
that backs the `/skills` builder's Preview for SKILLS. The skills catalog
reports what is on disk in a session's project scope, so previewing a skill
that exists nowhere but the author's browser means writing it there: the draft
is materialized into that one session's own `.claude/skills/`, which is forced
to be a copy so it can never reach the author's shared workspace. Both fields
are untrusted — the name becomes a directory name and is *replaced* rather
than sanitized, and the body is length-capped. Nothing is persisted beyond the
session. Both delivery paths carry it: native providers mount the session
directory, and the kai-agent provider packs the same bytes into its workspace
tarball, so the preview cannot work on one provider and silently do nothing on
the other.

`POST /api/chat/sessions` accepts an optional `attach_upload_ids` (at most 8
of the caller's own upload ids, as `POST /api/chat/uploads` returns them in
`upload_id` or `GET /api/chat/uploads` lists them) and answers with
`attached_upload_ids`, the ids it actually attached. The uploads are made visible in the new conversation
before the response, so they are part of the workspace its sandbox is built
from, whatever their size; attaching them after the conversation opened would
limit them to the per-turn upload cap. Each id is checked like
`POST /api/chat/uploads/{id}/attach`: an upload that is not the caller's, or
whose file is gone, is a `404`, and two uploads with the same file name are a
`409`. Nothing is created when any id is refused. The web chat uses it when a
message moves to a new conversation (an agent pick on an empty one) with files
attached.

`POST /api/chat/sessions` and every row of `GET /api/chat/sessions` carry a
nullable `subject` — what the conversation is about. Today only an
`artifact-discuss` session has one: `{"kind": "artifact", "title", "version",
"url"}` (the artifact's title truncated to 120 characters, its head version and
its reader-host link), resolved as the caller under the same rule as the
session's context (a grant, or a public link addressed by its current share
id), so a caller who has lost access gets `null`. The web chat shows it as
"Discussing: <title> (vN)"; the title is author-written text.

`POST /api/chat/sessions` with `profile: "artifact-discuss"` and
`profile_context: {"artifact_id": <id or share id>, "ask": true}` creates a
conversation BOUND to the artifact's chat settings — its pinned agent's
instructions, closed when chat is turned off or the pin changes. Web surface
only (`400 companion_surface_unsupported`), no `agent_slug` (`400
companion_agent_slug_unsupported`), exactly those two keys (`400
profile_context_invalid`), `404 artifact_not_found` / `409
artifact_chat_disabled` from the artifact's gates, and `501
requires_postgres_backend` on the DuckDB app-state backend. The response and
every `artifact-discuss` / `artifact-companion` listing row carry
`artifact_chat: {"bound": bool}`. See [`docs/artifacts.md`](artifacts.md) →
*Artifact-bound Discuss conversations*. This is what "Ask Agnes" opens:
`GET /artifacts/{ref}/ask` (a web page, not an API) redirects an askable
artifact to `/chat?artifact=<ref>&ask=1[&v=N]`, and the chat page upgrades a
plain `/chat?artifact=<ref>` ("Discuss in Agnes") the same way when the
artifact is askable for the reader on the Postgres app-state backend.

`POST /api/chat/sessions` with `profile: "artifact-companion"` answers
`410 {"kind": "profile_retired"}`: the separate Ask Agnes companion session is
retired in favour of the bound conversation above. Companion sessions created
earlier keep working under their own gates and are listed in the history.

`POST /api/chat/sessions/{chat_id}/feedback` records a thumbs up/down on one
completed chat turn (`{turn_id, verdict: "up"|"down", comment?}`) — the LLM
observability design's quality signal (§3.5). Gated like the session's other
routes: the owner or a live participant, 404 for a stranger (never 403), and
the turn must be one of THIS session's turns — one the session's own
messages carry — else 404 as well, so rating one conversation never lets a
caller attach feedback to another's turns. One
row per `(turn_id, user_id)` — resubmitting for the same turn UPDATEs it
rather than adding a second opinion. Postgres-only (A3 ratchet): the feedback
repository is resolved as a dependency, so a DuckDB-backed instance answers
the typed `501 requires_postgres_backend` before the body is even validated.
The comment never enters the audit trail or the structured log line — only
`session_id`, `turn_id` and `verdict` do.

`GET /api/chat/sessions/{chat_id}/cost` is the self-service counterpart of
the admin-only `GET /api/admin/telemetry/chat-cost` — what one of the
caller's OWN conversations has cost so far, priced by the same builder
(`src/chat_cost.py::build_payload`). Ownership-gated like pin/rename/archive
(404 for anyone else's session or an unknown id, never 403; unlike
`feedback` above, a live co-drive participant is NOT granted access — a
conversation's spend is the owner's business alone). `?window=` accepts
`1d`/`7d`/`30d`/`all` (default `all`, the whole conversation's lifetime).
Postgres-only, same as the admin route. CLI: `agnes chat cost <chat_id>`.

`POST /api/chat/sessions/{chat_id}/next-actions/accept` records that the
reader sent a suggested follow-up (`{turn_id, text, source: "model", item_id?,
edited}`; `source` accepts only `"model"`, and any other value is a `422`).
Gated like feedback (owner or live participant, 404 for a stranger, the
turn must be the session's own). The text must be one of the answer's own
`next_actions` lines, else `400 next_action_unknown`; the reader's own words
never travel, only the `edited` boolean. Writes one `chat.next_action.accept`
usage event. Postgres-only (typed `501` on DuckDB: the signal keys on
`turn_id`). The memory-sourced follow-ups and their
`GET /api/chat/sessions/{chat_id}/next-actions/memory` route were removed with
the legacy corporate memory (#3838).

`POST /api/store/entities/builder/preview-agent` backs that builder's Preview
tab for agent TEMPLATES. A template is a system prompt, so trying one means
running an agent with it — which needs a row, because a chat session runs as
an agent id. This points the caller's single scratch agent (fixed slug
`template-preview`, `status='scratch'`) at the draft and returns its slug.
Those rows are filtered out of every agent listing, so the author never sees
machinery they did not create; fetch-by-slug still resolves, which is how the
session binds. Idempotent per user — one row however many templates they try
— so a browser that dies mid-preview leaves at most one invisible row behind.
The scratch agent inherits none of the author's own knowledge or plugins: a
template carries no data access, and a preview that quietly ran with theirs
would flatter it.

`POST /api/store/entities/from-components` composes a **plugin** out of store
entities the caller can already see, instead of out of an uploaded `.zip`.
Every entity is baked into a one-plugin tree on save, so a published skill is
already served to Claude Code as a single-skill plugin — this endpoint exists
for the case that shape cannot express: one install handing someone several
skills and agent templates at once.

Body: `{name, description?, category?, components: [entity_id, …], access?,
publisher_kind?, dry_run?}`. Each component's baked subtree is merged (minus
its own `.claude-plugin/`, since the composite gets one synthesized manifest),
zipped in memory, and handed to the same `POST /entities` path — so a composed
plugin is indistinguishable downstream from an uploaded one and pays the same
guardrail review. Component directory names keep their `-by-<username>`
suffix: it is what the component's own frontmatter says, and it is what lets
two owners' same-named skills coexist in one composite.

`dry_run: true` returns the `PreviewResponse` shape (200) that the `.zip`
route's `POST /entities/preview` returns, and writes nothing.

Refusals, all typed under `detail.code`: `no_components`,
`too_many_components` (cap: `MAX_COMPONENTS`), `duplicate_component`,
`component_not_found` (**404 for an entity the caller cannot see, never 403** —
a composite must not be a probe for someone's private item),
`component_type_unsupported` (a plugin cannot contain a plugin — that would
mean merging two manifests), `component_bundle_missing`,
`component_path_conflict`, `components_too_large`.

`POST /api/admin/mcp-sources/builder/turn` is the fourth builder-turn
endpoint (after the agent, entity and package builders) and backs
`/admin/mcp-sources/new`. It proposes into the panel and writes nothing.

Two refusals in its sanitizer are specific to what it configures. A `url` the
admin has not already typed is dropped — the model may not choose which host
the instance dials, and "correcting" a URL is the same act as choosing one. An
`auth_secret_env` that is not shaped like an environment-variable name is
dropped, which is what stops a pasted token being written into a field that is
stored and displayed.

`POST /api/admin/mcp-sources/preview-introspect` dials a connection the admin
has typed and returns its tool list, writing nothing — the same relationship to
`POST /mcp-sources` that `/entities/preview` has to `POST /entities`. The
builder needs it because you cannot sensibly choose which tools to grant, or
name the source, without seeing what it exposes; the alternative was registering
a disabled row first and introspecting that, which puts a source in the list the
admin never agreed to create. It builds a row-shaped dict and runs the SAME url
guard (`_check_source_url_or_400`) and the SAME introspection the registered
path does, because a probe dials with a credential attached whether or not a row
exists. The optional `secret_value` is the credential the admin typed and has
not saved yet: it travels in the JSON body, is used for that one dial and is
never stored, logged, audited or echoed (an upstream error that repeats it is
redacted). Without it the credential resolves from the env var `auth_secret_env` names;
a stored vault secret is never borrowed.

- /api/store/bundle.zip
- /api/store/categories
- /api/store/entities
- /api/store/entities/builder/turn
- /api/store/entities/builder/preview-agent
- /api/store/entities/content-system
- /api/store/entities/dryrun
- /api/store/entities/from-components
- /api/store/entities/from-markdown
- /api/store/entities/preview
- /api/store/entities/{entity_id}
- /api/store/entities/{entity_id}/content-system
- /api/store/entities/{entity_id}/docs/{filename}
- /api/store/entities/{entity_id}/files
- /api/store/entities/{entity_id}/from-markdown
- /api/store/entities/{entity_id}/install
- /api/store/entities/{entity_id}/markdown
- /api/store/entities/{entity_id}/photo
- /api/store/entities/{entity_id}/publisher
- /api/store/entities/{entity_id}/rate
- /api/store/entities/{entity_id}/status
- /api/store/entities/{entity_id}/verification
- /api/store/entities/{entity_id}/verification/request
- /api/store/entities/{entity_id}/versions/{version_no}/restore
- /api/store/guardrails
- /api/store/import-bundle
- /api/store/owners

#### Content systems in the Store

`POST /api/store/entities/content-system` (`{payload, category?, access?,
publisher_kind?}`) and `PUT /api/store/entities/{id}/content-system`
(`{payload, category?}`) publish a content system as a skill from its
`content-system.json` payload alone; the server renders `SKILL.md` and runs
the ordinary Store pipeline. `422 content_system_invalid` carries schema
`findings` (or `issues` from the integrity check), `413
content_system_too_large` an oversized render, `409
content_system_rename_refused` a changed `skill.name`. Every Store write that
carries a content system — these two, the zip upload and update, the
from-markdown paths and restore — is refused from an agent session (`403
not_available_to_agent_session`); a personal access token may publish. See
[`STORE_GUARDRAILS.md`](STORE_GUARDRAILS.md) for the integrity check.

#### Publisher & verification (the card's trust line)

Two orthogonal axes on a store entity, both separate from `visibility_status`:

| Endpoint | Who | What |
|---|---|---|
| `PUT /api/store/entities/{id}/publisher` | admin | Sets `publisher_kind` to `organization` or `user`. `organization` makes the item speak for the org (label: *Your organization*) and clears any verification state. |
| `PUT /api/store/entities/{id}/verification` | admin | Sets `verified`, `changes_requested` (with an optional `note` sent to the author), or `none`. `409 publisher_is_organization` on an org-published item. |
| `POST /api/store/entities/{id}/verification/request` | owner | Asks the org to review. `409 not_discoverable` while nobody else can see the item. |

Both verification endpoints return `404 verification_disabled` unless
`store.verification_enabled` is true (**default false** — upgrade parity: an
existing instance does not grow a verification workflow out of a routine
upgrade). Enable it together with `library.show_unverified_trust`; with it off
no user-authored item can ever leave the Community trust level, since there is
no admin action to verify one.

`publisher_kind` is **stored**, never derived from the owner's Admin-group
membership: group membership is mutable and re-synced from the identity
provider, so a derived value would silently reclassify already-published skills
when an author changes groups.

**Verification never gates a read.** It feeds the card chip and the
`?verification=verified|unverified` filter only; an unverified item is fully
readable by anyone otherwise entitled to see it. `?publisher=organization|me|
other_users` filters the listing the same way (`me` / `other_users` split
user-published items against the caller).

Marking a `store_entity` grant `requirement='required'` ("In stack, locked")
requires `publisher_kind='organization'` — otherwise `422`. Required items are
fanned out into group members' installs and cannot be uninstalled
(`409 entity_required`).

### `/api/sync` — Data sync (CLI)

- /api/sync/manifest
- /api/sync/pull-confirm
- /api/sync/settings
- /api/sync/status
- /api/sync/table-subscriptions
- /api/sync/trigger — a queued sync run includes remote-view rebuild failures
  in its collected errors and operator alert. The affected rows in
  `GET /api/admin/registry` expose `last_sync_status: "error"` and
  `last_sync_error`; both analytics storage modes use the same behavior.

### `/api/telegram` — Telegram integration

- /api/telegram/status
- /api/telegram/unlink
- /api/telegram/verify

### `/api/telemetry` — Client-side telemetry ingest

- /api/telemetry/web-journeys

  `POST /api/telemetry/web-journeys` is the client-side half of #2951 phase
  1 (see [`observability.md`](observability.md) → *Web journey metrics*):
  the browser measures four web-chat journeys (`chat_load`, `chat_new`,
  `chat_open`, `chat_first_token` — duration, long-task count/time, summed
  layout shift; no content, no user id) and posts 1-20 samples per call.
  Same auth as the chat API (restricted/agent principals refused), rate
  limited (60/minute), `extra="forbid"` so no extra key can smuggle content,
  `204` on success. Returns `204` and stores nothing when
  `features.web_journey_metrics` is off, and typed `501` on the frozen
  DuckDB app-state backend (storage is Postgres-only, A3) — resolved before
  the body is even validated. The `/chat` page only sends this when both
  are true, stamped as `data-web-journey-metrics` on `<body>`.

### `/api/otlp/v1` — Session telemetry ingest

- /api/otlp/v1/{signal} — `POST`: OTLP/HTTP protobuf export from Claude Code and Codex (`logs`, `traces`; `metrics` accepted and discarded). A person's sign-in session token, a person's or a service account's personal access token, or a `telemetry`-scoped token (which works only here); a chat, MCP-OAuth, agent or data-app credential gets `401`. 8 MB after decompression, 8 concurrent requests per process; a request that finds no free slot within 4 s gets `503` + `Retry-After: 1`, so the exporter's retry fits inside its 10-second export timeout. Postgres only (`501` on DuckDB). With the `otlp_store_first` switch on, the request is answered after one insert into the telemetry inbox (a synchronous commit, no session, event, identity or owner work): `200` with the empty export response, also for a body that is not valid gzip or protobuf (it is kept as a failed inbox row for seven days, not answered `400`) and for `metrics`, which are not stored; `413` and `415` are unchanged; `503` + `Retry-After: 1` while pending inbox rows hold more than 512 MiB. The worker's `ingest` lane then processes the row with its received time and removes it in the same transaction. Off: the request does that work itself, as before. An optional `X-Agnes-Folder` header carries a fingerprint of the folder the session runs in: the first 32 lowercase hex characters of SHA-256 over `agnes-folder-v1:` followed by the folder's path in UTF-8, the path taken as the operating system reports it, with trailing `/` removed (except a root), and for a Windows path (drive letter or `\\`) `\` turned into `/` and ASCII letters lowercased (`src/session_telemetry/folder.py`). The first valid value a session sends is stored on it; anything else in the header is ignored. Projects on `/home` (`GET /api/me/home-stats`) counts these fingerprints together with the same fingerprint of the `cwd` of uploaded sessions; `projects_covered` is how many of the window's `sessions` have a known folder.
- /api/admin/telemetry/ingest — `GET` (admin): `{last_received_at, sessions: {total, last_24h}, batches_last_24h, unassigned_sessions, claimed_sessions, identities: {total, unassigned}, duplicate_summaries, store_first, inbox: {pending_rows, pending_bytes, oldest_pending_at, newest_pending_at, oldest_pending_age_seconds, failed}}`. `last_received_at` is the latest arrival, a processed session's or a batch still waiting in the inbox. `store_first` is the `otlp_store_first` switch; `inbox` is the telemetry inbox of batches stored but not yet processed: pending rows and bytes, when the oldest and the newest pending row were received and how many seconds ago the oldest was (`null` when none is pending), and `failed`, the failed rows by reason (`undecodable`, `error`, `unavailable`, `abandoned`; `{}` when none). `duplicate_summaries` counts sessions that still have a second summary row, never a merged session. CLI `agnes admin telemetry ingest-status`; MCP `admin_telemetry_ingest_status`.
- /api/admin/telemetry/required — `GET` (admin) `?stale_after_days=<1-365>` (default 7) → `{stale_after_days, groups: [{name, found, members}], members: [{user_id, email, name, groups, last_telemetry_at, telemetry_token, stale}], stale_members}`: the active human members of the groups named by `session_telemetry.required_for_groups`, with when telemetry for one of their sessions last arrived (`client_sessions.last_telemetry_at`, advanced by every telemetry batch for the session and never by an uploaded transcript or a merge) and whether they hold an active telemetry token; `stale` when no session arrived within the window, stale rows first. A group that does not exist on the instance is listed with `found: false`. Postgres-only (`501` on a DuckDB app-state backend). CLI `agnes admin telemetry required`; MCP `admin_telemetry_required`.
- /api/admin/telemetry/quiet — `GET` (admin) → `{quiet_after_hours, token_holders, members: [{user_id, email, name, token_minted_at, last_received_at, last_upload_at}]}`: the people whose session telemetry went quiet. A member holds an active telemetry token minted more than `quiet_after_hours` ago (`session_telemetry.quiet_after_hours`, 1-720, default 24; with several tokens, the oldest), had a Claude Code or Codex session transcript uploaded within that window (`last_upload_at`; CLI use alone does not count) and no telemetry for any session they own arrived in it (`last_received_at`, from `client_sessions.last_telemetry_at`; `null` when none ever did). `token_holders` counts every active person with a telemetry token. Nothing is stored for it. `404 quiet_telemetry_disabled` while the `quiet_telemetry` switch is off; Postgres-only (`501` on a DuckDB app-state backend). Audited `telemetry.quiet.read`. CLI `agnes admin telemetry quiet`; MCP `admin_telemetry_quiet`.
- /api/admin/telemetry/health — `GET` (admin) `?window=<1h|24h|7d|30d>` (default `24h`) → `{window, generated_at, period: {since, until, minutes}, ledger: {counting_since, covers_period, flush_interval_seconds, retention_days}, verdict: {state, loss_measured, headline, detail, evidence: [{code, count, text}]}, requests: {total, refused, by_outcome: [{outcome, requests, share}], by_signal: [{signal, requests}]}, series: [{bucket, outcomes: {<outcome>: n}, utilisation, wait_ms_max, lock_waiters}], headroom: {slots_per_process, wait_limit_ms, thresholds, requests_per_minute: {mean, peak}, utilisation: {peak, peak_at}, hot_minutes, busy_share, lock_waits: {peak_waiters, longest_ms, minutes, peak_at}, wait: {measured, mean_ms, p95_ms, p95_over, max_ms}, ingest: {…}, week: {utilisation_peak, wait_ms_max, ingest_ms_max, requests_per_minute_peak}}, freshness: {sessions_behind, oldest_behind_received_at, reports_current_until, lag_seconds, queued_jobs, running_jobs, overdue_seconds, failed_jobs_in_period, thresholds, behind}, coverage: {required: {setting, configured, groups, people, sent, never_sent, quiet, never_sent_people, quiet_people}, senders: {sent, new_senders}, sessions_without_account: {sessions_in_period, sessions_total, sessions_in_period_without_identity, identities}, rejected: {tokens: [{token_id, token_name, user_id, user_email, reason, reason_text, requests, first_seen_at, last_seen_at}], identified_requests, anonymous_requests}}, blind_spots: [{title, text}]}`: session telemetry health for one period. Every figure covers the same minutes (`period`) except `freshness`, which is the state now. `verdict.state` is `refusing` (the receiver refused requests, or turned away a known token, in the period), `missing_events` (batches stored by the `otlp_store_first` receiver that could not be processed and wait in the telemetry inbox now, counted in `evidence` as `processing_failed` / `processing_undecodable` and never in `requests`; like `freshness` this is the state now, not the period, so a batch processed on a later try or expired drops out; later also event completeness), `near_limit` (slots at least 60 % busy or a request waiting over 1 s for a slot in three or more minutes, or projection jobs for the usage reports more than two minutes past their scheduled time) or `ok`; `verdict.loss_measured` is `false` until event completeness is measured, so `ok` never means nothing was lost. The receiver counts each answer in memory per process and writes the counts every 10 seconds into `otlp_outcome_minutes` (kept 30 days), whatever the switch says; nothing is written per request. The same flush samples how many database backends wait on a lock (`lock_waits`; minutes with none are not stored). `freshness.overdue_seconds` is how long the oldest due projection job has waited past its `run_after`, so the deliberate delay of large sessions is not late. `404 telemetry_health_disabled` while the `telemetry_health` switch is off; Postgres-only (`501` on a DuckDB app-state backend). Audited `telemetry.health.read`. CLI `agnes admin telemetry health`; MCP `admin_telemetry_health`.
- /api/me/telemetry — `GET` (any signed-in caller, about themselves) → `{telemetry_token, token_minted_at, last_received_at, quiet, quiet_after_hours}`: when session telemetry for one of the caller's sessions last arrived (`null` when none ever did), whether they hold an active telemetry token (`token_minted_at` is the oldest one's), and `quiet` by the same rule as `/api/admin/telemetry/quiet`. `404 quiet_telemetry_disabled` while the `quiet_telemetry` switch is off; Postgres-only (`501` on a DuckDB app-state backend). CLI `agnes telemetry status`; MCP `telemetry_status`.
- /api/admin/telemetry/identities — `GET` (admin) `?unassigned=<bool>&limit=<1-500>` → `{identities: [{id, kind, value, user_id, user_email, assigned_by, assigned_at, first_seen_at, last_seen_at, sessions}]}`: the client identities seen through shared tokens. CLI `agnes admin telemetry identities`; MCP `admin_telemetry_identities`.
- /api/admin/telemetry/identities/{identity_id} — `PUT {user}` (an e-mail or user id; `404` for an unknown identity or user) assigns the identity to an account and moves its unassigned and admin-assigned sessions there (never token-, upload-, management- or client-owned ones) → the identity plus `reowned_sessions`; `DELETE` → `204` removes the assignment and returns its admin-assigned sessions to unassigned. CLI `agnes admin telemetry assign|unassign`; MCP `admin_telemetry_identity_assign`, `admin_telemetry_identity_unassign`. `422 user_not_assignable` for an inactive or non-human account. Postgres only (`501` on DuckDB).

### `/api/upload` — Session and artifact upload

- /api/upload/artifacts
- /api/upload/audit-events
- /api/upload/local-md
- /api/upload/private-sessions/{session_id} — `PUT`: marks the caller's own Claude Code or Codex session private. The session keeps its token counts, models, timing and which tools it called (tool name, timing, error flag, and from a tool's input only the skill name of `Skill` and the subagent type of `Task`/`Agent`); its content goes: prompts, responses, thinking, tool inputs and outputs, error messages and the `command` and `cwd` attributes of the events already received over `/api/otlp/v1` are erased, the session's folder fingerprint is cleared and later ones are not stored, the raw export batches carrying the session id are deleted, the facets, memory signals and improvement-proposal evidence derived from it are deleted, and later telemetry for the session is stored the same way and without a raw batch. → `{status, session_id, removed: {sessions, events, batches, facets, memory_signals}, failed}` (`failed` names a derived store that could not be cleared, or `telemetry_batches` when the background job that deletes the raw batches could not be queued; the client retries. The raw batches are deleted asynchronously by the `private-session-batch-purge` worker job, one session at a time per instance, so how soon depends on the worker's backlog, and `removed.batches` is 0). Idempotent. A session id not seen yet is recorded too and applies only to telemetry that arrives attributed to the caller. `404 session_not_found` when a stored copy of the session is not attributed to the caller (another account's, or not attributed yet). Called by `agnes mark-private` and retried by `agnes push` and `agnes update`; after a response with `failed`, they wait 1, 5 and 15 minutes, then an hour between attempts; servers that support it advertise `session-private` in `X-Agnes-Accepts`. Postgres only (`501` on DuckDB).
- /api/upload/sessions — `POST` a session transcript (JSONL; a `.gz` name means gzip). A transcript that holds no conversation (empty, or only Claude Code bookkeeping lines such as `last-prompt` or `cost-state`) is not stored: `200` with `"skipped": "no_conversation"`. Optional form field `memory_manifest` (at most 262,144 characters, else `422`): a JSON list of `{"id", "revision"}`, the corporate-memory items the workspace's `agnes pull` bundle carried when the session started (`agnes push` sends it). The items the caller can still receive are recorded as `delivered` to the session's conversation (`memory_item_usage`, `source='analyst'`, `thread_id` = the transcript's `sessionId`, the same key its facets use), and the response adds `memory_delivered` (rows newly written). A malformed manifest records nothing and never fails the upload; an upload without it behaves as before.
- /api/upload/sessions/{filename} — `DELETE` one of the caller's own uploaded transcripts and everything derived from it. It also deletes the caller's own analyst `memory_item_usage` rows for the session id the filename names, even when no transcript was ever uploaded, which is how `/agnes-private` erases the searches a never-uploaded session recorded. `removed.memory_usage` counts them.

### `/api/user` — User setup tokens

- /api/user/cowork-bundle
- /api/user/setup-tokens
- /api/user/setup-tokens/{token_id}

### `/api/users` — User administration

With super admin mode on, an admin who is not a super admin cannot act on a protected account (a super admin, or anyone holding Transcript access or Audit log access) or on an address listed in `access.super_admins`: delete, deactivate, activate, reset and set-password answer `403 super_admin_required`, and `set-password` for another person is super-admin only. `POST /api/users/{user_id}/identity-relink`, `DELETE /api/admin/sso/identities/{user_id}` and the Okta and Entra binding deletes need a super admin for every account, protected or not. A reset or invite link is never returned to such an admin: `POST /api/users/{user_id}/reset-password` and `POST /api/users` with `send_invite` email the link to the person and answer `reset_url: null` / `invite_url: null` (`email_sent` / `invite_email_sent` say whether it went out). Without email configured the answer is `409 link_needs_super_admin`, and only a super admin receives the link in the response. The list leaves out the `Super Admin` group chip for anyone who is not a super admin.

- /api/users
- /api/users/summary
- /api/users/{user_id}
- /api/users/{user_id}/activate
- /api/users/{user_id}/deactivate
- /api/users/{user_id}/identity-relink
- /api/users/{user_id}/reset-password
- /api/users/{user_id}/set-password

### `/api/v1/agents` — Agent management (owner-scoped CRUD, scope, agent PATs)

This is also the Agent builder's own CRUD surface (`/agents`, client-rendered
against this API) — `knowledge`/`plugins`/`connections`/`surfaces`/`role`/`tone`/`greeting`/
`status`/`template_entity_id` are the builder's wire fields, accepted here
directly, and `slug` is optional on create (auto-derived from `name` when
omitted). `connections` is a list of MCP source ids (`connection` scope rows),
returned on every agent read: omitted on a `PUT` it leaves the stored rows
untouched, a list (including `[]`) replaces them, and each id passes the same
write-gate as the other data items (`403 scope_item_not_accessible`, naming the item). The gate checks only items the agent does not already hold, so re-saving an unchanged attachment you have since lost access to is not refused. A dedicated `/api/agents` adapter router served the same shape
until the remediation-program's "one agent model" Track C1 folded it into
this API (Task C1.1) and deleted the router (Task C1.2). `GET /api/v1/agents`
and `GET /api/v1/agents/{agent_id}` are grant-aware (owner ∪ shared into one
of the caller's groups via `/api/sharing/agent/{id}`); a grant conveys *use*
only — mutations and token issuance stay owner-or-admin. For a caller who is neither owner nor admin, `knowledge`, `plugins` and `connections` come back empty, the row carries `attachments_withheld: true` (so `card.counts` and the empty lists don't read as a contradiction), `sign_in_modes` keeps only the connections the caller can see (whose login a connection uses is never hidden from someone who can use it), and the detail route omits `scope`. Attachment ids stay private; use `/reach` for names.

`action_policy` (create, update and every read) maps passthrough tool ids to per-argument constraints, `{"fixed": value}` or `{"allowed": [values]}`; a `PUT` with a map replaces the policy and `{}` clears it, and it is Postgres-only (`501 requires_postgres_backend` otherwise). An unknown or disabled tool is `400 unknown_action_tool`, a malformed constraint `400 invalid_action_policy`, and a constraint on an argument the tool's published schema does not have `422 unknown_action_argument` naming the valid arguments. When a tool publishes no argument schema the policy is accepted and the `PUT` response adds `action_policy_warnings` (a list of strings; absent otherwise). Recipients who are neither owner nor admin read `action_policy` as `{}`. A fixed or allowed value whose type does not match the tool's published argument schema (`string`, `integer`, `number`, `boolean`, or an `enum`) is `422 action_argument_type_mismatch`.

`GET /api/v1/agents/{agent_id}/action-tools` — owner or admin (session token or user PAT); a grantee gets `404`. `200 {tools: [{tool_id, source_id, source_name, name, description, input_schema, mutating, usable_in_action_mode}, ...]}` lists the passthrough tools the agent can reach today (its owner's grants narrowed to its connections), whatever its current action policy; `usable_in_action_mode` is false for a connection with one shared login, and saving such a tool in an action policy is `422 action_tool_needs_personal_sign_in`. An integer constraint beyond ±(2^53−1) is `400 invalid_action_policy`, with their input schemas, so a client can build an action policy. Postgres-only: `501 requires_postgres_backend` otherwise. Mirrored by `agnes agent action-policy <slug> --list-tools`; no MCP analogue by design.

- /api/v1/agents/{agent_id}/action-tools

On a row the caller does not own, `slug` carries the agent's id (the owner's slug is only unique inside the owner's namespace) and the additive `owner_slug` carries the real slug so a client can match what a person sees in the web UI; own rows and the admin-manageable system agents have no `owner_slug`.

Every single-agent read (the list endpoint omits it to stay cheap; the owner's own included) carries the run-start tool snapshot, labelled "Passthrough tools, checked at run start": `tools_label`, `tools_check` (`ok`, `failed` or `not_supported`), `tools_check_message` (set unless `ok`), `tools_checked_at`, `tools_engine`, `tools_unavailable` (tools the agent does not get for this person, each `{tool_id, name, source_id, source_name, reason, detail}`, where `reason` is a code of the effective-toolset resolver such as `no_grant_for_you`, `owner_only` or `source_hidden`, and `detail` is the sentence to show), `tools_limited` (offered but a call may be refused, each `{tool_id, name, source_id, source_name, code, message, remedy}`, for example `credential_missing`, `mutating_not_allowed_for_you` (a tool that changes data, which this person's own groups may not change with) or, on an unattended API run, `approval_required`) and `tools_hidden_unavailable` (how many unavailable tools the person may not be told about). `tool_id` and `name` are `null` where the person could not see the tool themselves, and a name or connection they cannot see is never revealed. The check is one snapshot taken when a run starts (a row read through this route is a fresh check) and the same fields ride the `POST /api/chat/sessions` response, the `POST /api/v1/agents/{slug}/responses` `200`, the result of a scheduled, triggered or queued run, and are written into the agent's instructions at spawn. A `failed` check is never an empty list: every renderer says the check failed. On the Docker engine the resolver answers `not_supported`; there the earlier warning for people who do not own the agent is carried in `tools_unavailable`, and nothing else is added. `agnes agent show` and `agnes agent ask` print the snapshot as a warning.

`PUT /api/v1/agents/{agent_id}` updates only supplied settings and accepts
an interactive session or the caller's own full-surface personal access token
(`surface='all'`). Stack-surface PATs return `403 stack_surface_credential`
with an `agnes auth import-token` hint; agent PATs also return `403`.
Ownership checks still apply. Other write routes, including create, delete,
scope and token issuance, remain interactive-session-only. CLI:
`agnes agent update <slug> [--name TEXT] [--description TEXT] [--prompt-file PATH|-]`
`[--model MODEL|--clear-model] [--budget INT|--clear-budget] [--role TEXT]`
`[--tone TEXT] [--greeting TEXT] [--status draft|ready]`
`[--memory-write-mode off|propose|auto] [--plugins-mode all|selected]`
`[--connections-mode all|selected] [--tables-mode all|selected]`
`[--memory-mode all|selected] [--graph-mode all|none] [--runtime sandbox|tools] [--json]`. An empty description clears it;
`--clear-model` restores the server default and `--clear-budget` removes the
budget limit. A git-bound prompt edit returns `409 source_owned`.

`status` accepts only `draft` or `ready`: an invalid supplied update value
returns `400 invalid_status`. Create (`POST /api/v1/agents`) validates the
normalized status the same way; omitted, null or blank create status defaults
to `ready`. `agnes agent create` supports an optional `--slug`, plus
`--description`, `--role`, `--tone`, `--greeting`, `--status`, `--graph-mode` and `--template`
(`template_entity_id`).

`name` (create and update) is 1 to 120 characters after trimming, with no line
breaks, control or invisible formatting characters (`400 invalid_name`), and
`description` is at most 500 characters (`400 invalid_description`). Update
checks them only when the value changes, so re-sending an agent's current name
or description is accepted. `token_budget_monthly` is null (no budget) or an
integer from 0 to 2^63 - 1; any other value is `422`. A name the caller did
not type is cleaned rather than refused: a copy made by
`POST /api/v1/agents/{agent_id}/duplicate` and an agent created from a template
with an empty `name` take the source name (the agent's, or the template's title)
with control characters turned into spaces and invisible formatting characters
removed, shortened to fit (the copy's `(copy)` suffix included). A copy keeps
the first 500 characters of the source description.

`graph_mode` (create and update, `all` or `none`, default `all`; any other
value is `400 invalid_mode`) decides whether the agent's runs get the
knowledge graph. With `none` they get no `graph_*` MCP tools in `tools/list`,
no knowledge graph section in the workspace prompt (a persona's rails and the
default template alike) and a `graph_*` tool or `/api/graph*` call made under
the agent's credential (its live session principal, its agent PAT, or an owner
token carrying the session's `chat_session_id`) is
`403 {"detail": {"error": "graph_disabled_for_agent"}}`. The instance's
`graph` switch still wins: `all` grants nothing while it is off. Every agent
row carries `graph_mode`; on the frozen DuckDB app-state backend it reads `all`
and setting `none` is `501 requires_postgres_backend`.

`runtime` (create and update, `sandbox` or `tools`, default `sandbox`; any
other value is `400 invalid_mode`) is where the agent's unattended runs (this
agent API, schedules, triggers, delegation) execute: `sandbox` starts a chat
sandbox per run, `tools` runs inside the Agnes process with only the agent's
Agnes MCP tools (see [`agents.md`](agents.md#agent-runtime-sandbox-or-tools)). Changing it to
`tools` is `409 tools_runtime_unavailable` while the `inprocess_llm_runtime`
switch or `chat.foundation_mcp_enabled` is off; sending the value an agent
already has is accepted either way, and an explicit `null` is `400 invalid_mode`.
Every agent row carries `runtime` and `effective_runtime`, the runtime its runs
use right now (`sandbox` whenever `tools` is set but cannot apply). On the
frozen DuckDB app-state backend `runtime` reads `sandbox` and setting `tools`
is `501 requires_postgres_backend`. `agnes agent create|update --runtime` sets
it and `agnes agent show` prints it. Create and update both read a prompt from stdin with
`--prompt-file -`. `agnes agent show` displays status, role, tone, greeting,
the system prompt and any template-repo prompt binding.

Every row returned by `GET`/`POST`/`PUT /api/v1/agents*` (list, detail,
create, update) carries an additive `card` key — `app.agents_model.
build_agent_card`'s projection of "what does this agent's status card show"
(spec §5.7): `{status: "ready"|"draft", role, counts: {knowledge, tools,
surfaces}, slug, ownership: {kind: "mine"|"shared"|"default", owner_name} (a `shared` row also carries `owner_active`, `via_groups` and `via_everyone` — see below),
management: {edit, delete}}`. `management.edit`/`.delete` are each `{available,
location: "native"|"browser", reason, path}` — `location: "browser"` with
`reason: "interactive_session_required"` for a PAT caller (the builder's
management actions require an interactive session; the settings PUT also
accepts a full-surface PAT through the CLI), `reason: "not_owner"` for
a grant that conveys use only, and `reason: "default_agent_undeletable"` for
the seeded default agent, which no caller may delete. This is the SAME
projection the `/agents` web page's cards render from and `agnes agent list
--json` passes through unchanged — one server-computed answer to "is this
agent ready" for the web page, the REST API, and the CLI alike.

`DELETE /api/v1/agents/{agent_id}` cascades: every PAT minted for the agent is revoked, every outbound webhook registration (`/api/v1/agents/{slug}/webhooks`) is removed, and every harvested sandbox artifact row + its object-store blob (`/api/v1/sessions/{id}/artifacts`) is deleted. The object-store blob deletes are best-effort — a single failed delete is logged and skipped rather than blocking the agent delete (an orphaned blob under a deleted agent's `agent-artifacts/` prefix is a cheap, non-sensitive leak).

`PUT /api/v1/agents/{agent_id}/scope` — replace an agent's resource-grant set. Each of `plugins_mode`/`connections_mode`/`tables_mode`/`memory_mode` is `'all'` (no narrowing on that axis — the agent's authority passes through as the owner's set) or `'selected'` (narrowed to the accompanying `agent_scope` rows for that axis, e.g. specific table/plugin/connection/memory-domain ids). **This is live-enforced, not advisory**: a `'selected'`-scoped agent's brokered requests are authorized against `(owner grants ∩ agent scope)` via a restricted `AgentPrincipal`, never the owner's full grants — see `docs/superpowers/specs/2026-07-25-agent-scope-live-enforcement-design.md`. An agent PAT is issuable only once every mode is `'selected'` (`403 agent_not_selected_mode` otherwise), so an issuable PAT is always a real restriction of its owner, never a copy of the owner's full authority. One item type is routing rather than authority: `('slack_channel', <channel_id>)` binds the channel's @mentions to this agent (the Slack surface creates the thread session with this agent's id, prefixes the first turn with a `[slack context: …]` header, and acks the mention with an 👀 reaction) — at most one non-deleted agent may hold a given channel (`409 slack_channel_taken`), and the binding grants no plugin/table/connection reach. **Trust model:** any channel member who passes the Slack gates (admin channel allowlist, identity binding, CHAT grant) invokes the agent, and the routed session belongs to that member: each person who mentions the bot in a thread gets their own session on the agent (one per person per thread), so the brokered authority is the agent's resolved authority ∩ the mentioner's own reach (`resolve_caller_authority`), row policies bind to the mentioner, and the sandbox, rails and limits are the mentioner's. A Slack user with no linked account is refused. Any gated member may join a routed thread; they get their own session on the thread's agent. Replies post in the thread, so everyone in the channel reads them. A binding requires a non-passthrough agent (at least one scope mode 'selected'; `400 binding_requires_selected_scope` otherwise, and widening a bound agent to all-'all' is refused with `409 agent_has_slack_binding`) so routed turns always carry the enforced AgentPrincipal — never the owner's plain identity. Bind only channels where that is intended, and narrow the agent's scope accordingly.

A `shared` ownership (a row the caller does not own) is `{kind: "shared", owner_name, owner_active, via_groups: [{id, name}], via_everyone}`. `via_groups` is the caller's own groups that hold an agent grant on the row, sorted by name, never the Everyone carrier; `via_everyone` is true when an Everyone-scoped grant exists; `owner_active` is false for a deactivated owner. These are display fields: a deactivated owner does not stop the agent, and nothing here changes who may run it.

`GET /api/v1/agents/{agent_id}/reach` — what the agent can reach, phrased for the caller. Owner, grantee or admin (anyone else gets the usual `404 agent_not_found`). `200 {agent_id, owner_name, areas: [{area: "data"|"skills"|"connections"|"memory", open_ended, items: [{type, name}], hidden_count, hidden_label}], acts_as_owner: [{name}], acts_as_owner_hidden, missing?}`. `missing`, present when above 0, counts attached data packages, memory domains and collections that no longer exist. It reuses the resolution behind `GET /api/admin/agents/{agent_id}/share-preview` (owner access intersected with the agent's scope). An item is named only if the caller could see it themselves (their own grants; an admin and the owner see every name); every other attached item is counted in `hidden_count` with a server-built `hidden_label` ("1 data package you can’t see") and never named, the same withholding rule as `tools_unavailable`. `open_ended` marks an area whose mode is `all` (everything the owner can reach; the listed items are capped). `acts_as_owner` lists the visible connections that run under the owner's login; `acts_as_owner_hidden` counts such connections the caller cannot see (never named; always 0 for the owner and admins). Connections whose sign-in the owner kept to themselves are omitted. Tables count as visible only through the caller's real table access (data packages), and a memory domain only when the caller holds a grant on it or can read at least one note in it. An area that cannot be resolved comes back with `items: []` rather than failing the call.

`GET /api/v1/agents/{agent_id}/panel` — what the agent panel shows (behind the `agent_panel` switch, off by default: `404 agent_panel_disabled` while off), scoped to the caller's relationship to the agent. `200 {agent_id, slug, name, kind: "default"|"personal"|"built"|"system", relation: "owner"|"recipient"|"admin", role, description, owner_name, can_manage, builder_path, personal_settings_path, reach, channels: [{id, name}], other_channel_count, tabs}`. `relation` and `tabs` are decided by the server (`tabs` is `["about"]`, plus `"schedules"` for the owner of a non-default agent, plus `"instructions"` for the owner or someone the agent is shared with on a non-default agent while the `standing_instructions` switch is on): the owner gets `builder_path`, the names of the team channels they belong to with the agent (`channels`; every other channel is only counted in `other_channel_count`) and, for a personal agent, `personal_settings_path`; someone the agent is shared with gets the details and `reach` only; an admin gets the inspection rights `GET /api/v1/agents/{agent_id}` already gives (`can_manage` only for the admin-manageable system profiles). A caller who may not see the agent, a channel-only member included, gets the usual `404 agent_not_found`. A person's own session or personal access token only; an agent credential gets `403`.

When an agent grant for a named group takes effect (an approved share request, a grant on the Access page, an instant share by an admin), each active member of that group receives an `agent_shared_with_you` notification (`/agents?open=<id>`), except the owner, the person who did it, and anyone who could already use the agent through another grant. Everyone grants, removals and later group joins send nothing.

- /api/v1/agents
- /api/v1/agents/{agent_id}
- /api/v1/agents/{agent_id}/panel
- /api/v1/agents/{agent_id}/reach
- /api/v1/agents/{agent_id}/scope
- /api/v1/agents/{agent_id}/tokens

### `/api/v1/agents/{agent_id}/memories` — memory management (V1c Task 5)

Owner-facing inspect/approve/archive/delete over an agent's private memory notebook — the management counterpart to the "remember" tool (`POST /api/v1/sessions/{id}/memories`, above). The notes are memory items in a person's scope (`user:<id>`, a default agent's notebook) or an agent's (`agent:<id>` for every caller, `agent:<id>/user:<caller>` for one caller). `GET` admits the owner, who sees every note of the notebook, and an admin, who sees only a named agent's shared notes (`agent:<id>`) and gets `404 agent_not_found` on someone else's default agent, exactly like any other non-owner; `PATCH`/`DELETE` require ownership (403 `agent_not_owned` for an admin on someone else's agent, 404 for anyone else). Every route 404s `agent_not_found` for a non-owner/non-admin caller, and `memory_not_found` for a memory id that doesn't exist or belongs to a different agent than the path. Postgres-only: on the DuckDB app-state backend every route answers `501 requires_postgres_backend`. `DELETE` erases the note for good, with its history and the personal signals linked to it.

While an admin views as someone, a default agent's notebook answers `404` and a named agent's lists only its shared notes: a person's notes and a caller's notes are never shown to anyone else.

**C4 — "active" ≠ "in effect".** A new session receives an agent's active memories newest first, up to the agent's share of the session's memory budget (the personal share for a default agent's notebook; `memory.rules_budget_tokens` and its shares, see `docs/corporate-memory-v2.md` → *One memory budget*); with enough active memories, older ones — including a just-approved one sitting behind newer content — never reach the session. `GET` marks every `active` row with `in_budget: bool`, computed against that guaranteed share (room another part leaves unused can still let more in at spawn). The key is omitted entirely for `pending`/`archived` rows (neither ever materializes, budget or not).

`GET /api/v1/agents/{agent_id}/memories?status=` — `200 {data: [{id, agent_id, content, status, source_session_id, created_at, activated_at, archived_at, written_by_user_id, shared_at, flags, in_budget?}], has_more, next_cursor}`. `status` (optional) filters to one value (`pending`/`active`/`archived`); omitted returns all statuses, newest-first.

`PATCH /api/v1/agents/{agent_id}/memories/{memory_id}` — `{action: "approve" | "archive" | "revert" | "undo" | "edit" | "restore" | "suggest" | "share" | "unshare", content?: string}` → `200` (the updated memory, same shape as a `GET` row). `approve` flips a `pending` row to `active` (no-op if it isn't currently `pending`); `archive` moves any row to `archived`. An unrecognized `action` is `400 {"code": "invalid_action"}`. `content` is accepted only with `approve`, `edit` and `suggest`; `edit` requires it and replaces the text of an `active` note (`409 memory_not_active` otherwise). With `approve` the note is stored with that text (as sent, not trimmed) in the same write that activates it and retires a note it replaces. With `suggest` the text is stored on the note, the note moves to `suggested` and the signal is written from that text, whitespace-normalised and with contact details masked; it neither activates the note nor replaces another. `content` with any other action is `400 content_not_allowed`; `approve` with `content` on a note that is not `pending` is `409 memory_not_pending`; blank text is `400 empty_content`; text over the instance's note size limit is `413 memory_too_large`. The audit row of an edited approval carries `edited` and `content_length`, never the text. `revert` takes an `active` note back to `pending` (clearing `activated_at`) and, in the same write, makes the note it replaced `active` again only when that note is still archived, belongs to the same agent, and was retired by this note's approval; `revert` of a note that is not `active` is `409 memory_not_active`. `undo` removes an `active` note (it moves to `archived`) and, in the same write, makes the note it replaced `active` again under the same conditions as `revert`; it is what the chat's **Undo** sends for a note saved automatically, and `undo` of a note that is not `active` is `409 memory_not_active`. `suggest` (optionally with `content`, stored as the suggested text) turns a `pending` note into a confirmed corporate-memory signal (`user_taught`, queued for the improvement agent) and moves the note to `suggested`, so it leaves the owner's notebook; `409 memory_not_pending`, `400 invalid_organization_note` for an `observed` note or one that replaces another, `501 organization_scope_unavailable` with corporate memory or session analysis off or on DuckDB, `429 memory_rate_limited` past the hourly per-user cap; an interactive session only. Every action on a `suggested` note is `409 memory_suggested`, since it is no longer in the owner's notebook; `DELETE` still removes it.

`POST /api/v1/agents/{agent_id}/memories` — `{content: string}` → `201` (the new memory, same shape as a `GET` row). The owner adds a note that is `active` at once, with `origin: "stated"`. The same size limit and `flags` apply as for any note: blank text is `400 empty_content`, text over the limit is `413 memory_too_large`. Audited as `agent.memory.create` (with `content_length`, never the text).

`PATCH` also accepts `edit` and `restore`. `edit` requires `content` and replaces the text of an `active` note (`400 content_required` without it, `409 memory_not_active` for any other status). `restore` brings an `archived` note back to `active` (`409 memory_not_archived` for any other status); when a newer note has replaced it, the answer is `409 memory_superseded`.

`PATCH` also accepts `share` and `unshare` (no `content`). A run receives the agent's shared notes, and a caller's own notes only when that caller is the run's one reader: the owner's runs do not receive a colleague's notes until the owner shares them, and a co-session or a Slack channel thread receives only the shared notes. `share` moves the note to the agent's scope for every caller and stamps `shared_at`; `unshare` moves it back to its writer's scope and clears it. `share` and `unshare` work only on a named agent's notes: a note in a person's own scope (a default agent's notebook) is `409 memory_not_shareable`. A note that came from the person's Personal Knowledge Repository is never shared (`422 repository_derived_note`), and a note whose source is private never leaves its owner (`422 private_source_note`); `suggest` refuses a private-sourced note the same way. Each refusal is audited as `agent.memory.<action>` with `denied:<code>`. `in_budget` is computed over the notes the caller of `GET` sees. Notes written before migration `0270` take the user of their source session as writer, and a note with no session takes the owner.

`DELETE /api/v1/agents/{agent_id}/memories/{memory_id}` — `204`.

Mirrored by `agnes agent memory list [--status pending|active|archived] [--json]`, `agnes agent memory approve [--content TEXT]/suggest [--content TEXT]/archive/revert/restore <slug> <memory_id>`, `agnes agent memory add <slug> <text>`, `agnes agent memory edit <slug> <memory_id> <text>`, and `agnes agent memory delete <slug> <memory_id> [--yes]` (V1c Task 7). No MCP analogue, permanently — see `tests/test_documentation_api_triple_surface.py`'s `_AGENT_MEMORY_ADMIN_REASON`.

- /api/v1/agents/{agent_id}/memories
- /api/v1/agents/{agent_id}/memories/{memory_id}

### `/api/v1/agents/{agent_id}/tool-approvals` — unattended tool approvals

An unattended run — the agent API with no card-capable client, a schedule, a trigger — answers every approval card `unattended`, which denies the call. An agent's owner can pre-approve specific tools for such runs; the chat manager then answers that card `allow` instead (both chat providers, one seam: `ChatManager._resolve_if_unattended`), audited as `chat.approval_auto_allowed` `{session_id, request_id, agent_id, tool, grant_key}`. An approval skips the card only: the forward seam still enforces `tool_grants`, `check_mutating` (a mutating MCP tool still needs `allow_mutating` on the owner's grant) and the agent's connection scope. Plan cards (`ExitPlanMode`) and questions are never auto-approved, a tool name that could mean two tools matches neither, and an attended session (a browser, or an interactive `StreamingSink`) never reaches this path.

Grant keys: `tool:<tool_registry.tool_id>` (one passthrough tool), `source:<mcp_sources.id>` (every passthrough tool of that source), `agnes:<foundation_tool>` (an Agnes MCP tool that is not read-only — a read-only one never asks).

`GET /api/v1/agents/{agent_id}/tool-approvals` — owner or admin (a grantee gets `404`); session token or user PAT. `200 {approvals: [key, ...], available: [{key, label, source, mutating, kind}, ...]}`. `available` lists what the agent can reach today: the passthrough tools its connection scope and its owner's grants allow (`kind: "passthrough"`, `source` = the MCP source's name) and the non-read-only, non-admin foundation tools (`kind: "agnes"`, `source: "agnes"`).

`PUT /api/v1/agents/{agent_id}/tool-approvals` — owner only, session token only (`403` for a PAT and for an admin on someone else's agent). Body `{approvals: [key, ...]}` (at most 500) **replaces** the set; duplicates collapse. `200`, same shape as `GET`. A key being added must mean something — an enabled passthrough tool the agent can reach, a registered source, an approvable foundation tool — or the whole PUT is `400 {"code": "invalid_grant_key"}`. A key the agent already holds is kept even if it no longer validates (it is inert, and refusing it would block every other edit). Audited as `agent.tool_approvals.update` with the added/removed keys.

Postgres-only (`agent_tool_approvals`, 0149); on a DuckDB-backed instance both routes answer the typed `501`, and the chat manager's lookup silently finds nothing. Mirrored by `agnes agent approvals list <slug> [--available] [--json]`, `agnes agent approvals set <slug> [KEY...]`, `agnes agent approvals add <slug> KEY...` and `agnes agent approvals remove <slug> KEY...`. No MCP analogue by design — granting an agent unattended write power stays a human-witnessed action.

- /api/v1/agents/{agent_id}/tool-approvals

### `/api/v1/agents/{agent_id}/execution-profile` — agent execution profile

An owner narrows how one agent's runs execute, inside the operator's `agents.execution` policy (`instance.yaml`): a sandbox template, extra egress hosts (kai engine only), a turn cap, a per-tool timeout and a per-run USD budget. Postgres-only: on the DuckDB app-state backend both routes answer `501 requires_postgres_backend`. Design: `docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md` §E.

`GET /api/v1/agents/{agent_id}/execution-profile` — owner or admin (session token or user PAT, stack surface included); a grantee of a shared agent gets `404`, like any non-owner. → `200 {agent_id, profile, effective, policy}`. `profile` is what the owner saved (`{sandbox_template, egress_allow, max_turns, tool_timeout_s, run_budget_usd, updated_by, updated_at}`) or `null`; `effective` is that profile clamped to the CURRENT policy (a ceiling lowered since the save lowers the value, a withdrawn template or host is dropped) or `null`; `policy` is `{allowed_templates, allowed_egress_hosts, egress_warnings, max_turns_ceiling, tool_timeout_s_ceiling, run_budget_usd_ceiling}`; `egress_warnings` are advisory messages about operator entries that can never match (an IP address, a DNS name embedding one, a scheme/port/path) — the entries stay in `allowed_egress_hosts` and matching is unchanged. `egress_host_not_allowed` names the instance ceiling `agents.execution.allowed_egress_hosts` (operator-set in `instance.yaml`, not editable in server-config today) and says whether it is empty.

`PUT /api/v1/agents/{agent_id}/execution-profile` — owner only, interactive session token (every PAT is refused; an admin gets `403` on a foreign agent). Body `{sandbox_template?, egress_allow?: [host], max_turns?, tool_timeout_s?, run_budget_usd?}` (unknown keys `422`) **replaces** the profile; a body that sets nothing deletes it. → `200`, same shape as `GET`. A value outside the policy is `422 {"detail": {"code", "message"}}` with `code` one of `sandbox_template_not_allowed`, `invalid_sandbox_template`, `egress_host_not_allowed`, `invalid_egress_host` (DNS names of at least two labels only — no IP literal or DNS alias embedding one (`127.0.0.1.nip.io`), bare `*`, single label, scheme, port or path; a leading `*.` needs at least two labels after it and an allowed pattern that admits every such host: `*`, `*.<suffix>` or `*<literal suffix>`), `too_many_egress_hosts` (50), `max_turns_above_ceiling`, `invalid_max_turns`, `tool_timeout_above_ceiling`, `invalid_tool_timeout`, `run_budget_above_ceiling`, `invalid_run_budget`. Audited as `agent.execution_profile.update` with the new values and the previous ones (`params_before`).

Where each field is enforced: `run_budget_usd` at the LLM broker — once the session's priced `llm_calls` spend reaches it — the larger of the ledger plus this replica's unflushed rows and a shared per-session counter every replica bumps in the coordination backend at pricing time (on a coordination outage the replica's own view is used, with a warning) — the next completion is `429 {"detail": {"code": "run_budget_exhausted"}}` with `x-agnes-run-budget-usd` / `x-agnes-run-spent-usd` headers, `x-should-retry: false` (the header the official Anthropic SDKs honour to skip their own retry) and no `Retry-After`. The refusal is also remembered for the session for five minutes, so when the kai engine reports its own generic failure for the turn the chat names the cause instead: the turn's error frame is `run_budget_exhausted` rather than `engine_error`, the synchronous `POST /api/v1/agents/{slug}/responses` answers `502 {code: "run_budget_exhausted"}`, a background job fails under the same code, and the run is recorded `failed` with `error_code: run_budget_exhausted` and a one-line `attention_reason`. The kai engine also enforces the budget itself, as the claim's `turn_budget_usd`, and usually pauses the turn before the broker refuses a completion; the engine's pause threshold is the lower of that claim and its own per-turn spend fuse ($15), so on an agent whose run budget is at or below $15 that pause is reported the same way, as `run_budget_exhausted` with the run-budget message, instead of the resumable `turn_paused` (which it stays when the run budget is above $15, so the pause was the engine's own fuse, when the agent's profile cannot be read, or when the turn already failed on an engine error, was stopped or ended on a question or approval timeout). How long the engine itself retries before it reports the failure is the engine's own behaviour and is not changed by Agnes; `max_turns` / `tool_timeout_s` as runner env on the native providers (`AGNES_MAX_TURNS`, `AGNES_PER_TOOL_CALL_SECONDS`) — the native runner's SDK cannot time an individual tool call, so there `tool_timeout_s` is a per-TURN wall-clock allowance (`tool_timeout_s` × the per-turn tool-call budget `AGNES_TOOL_CALLS_PER_TURN`), not a per-call limit; only the kai engine times each tool call; `sandbox_template` through `chat.docker_images` on the docker provider and `KAI_SANDBOX_IMAGES` on the kai sandbox gateway; the kai engine receives all of them as the `sandbox_profile` claim `{template, allow_out, max_turns, tool_timeout_ms, turn_budget_usd}` on its session JWT (unset limits omitted; the claim is absent without a profile). `egress_allow` is honoured by the kai engine's E2B backend only — the native docker provider does not support per-agent egress.

`max_turns`/`tool_timeout_s` reach an already-open native session too, not just a fresh one: a native runner reads its env once, at spawn, so `ChatManager` re-derives the effective profile at every turn boundary and — since a live sandbox process cannot be handed a new env mid-life the way the kai engine re-mints its session JWT claim — transparently respawns the runner (conversation history preserved via the restored-context transcript) before delivering a turn whose profile has changed since the sandbox booted. A profile read failure at that boundary keeps the sandbox exactly as it is and lets the turn proceed; it is never a reason to refuse a message.

Mirrored by `agnes agent profile show <slug> [--json]` and `agnes agent profile set <slug> [--template T] [--egress-host H ...] [--max-turns N] [--tool-timeout S] [--run-budget-usd X] [--clear] [--json]` (`set` merges its flags onto the current profile). No MCP tool by design: an agent must not be able to raise its own ceilings.

- /api/v1/agents/{agent_id}/execution-profile

### `/api/v1/agents/{agent_id}/credentials` — agent credential vault

Credentials an agent holds in its own right, so an unattended run acts under the agent's identity rather than its owner's (autonomous coding agents design §A). **Postgres-only** — on the DuckDB app-state backend every route answers `501 {"error": "requires_postgres_backend"}`. **Human-witnessed only:** every route refuses an agent-session or co-session token, a view-as session, and any token carrying a `chat_session_id` claim (the identity a sandbox's brokered calls run under) with `403`; there is no MCP tool. Values are write-only — never returned, logged, or audited.

`GET /api/v1/agents/{agent_id}/credentials` — owner or admin (session token or user PAT); a grantee `404`s like any stranger. `200 {data: [{kind, ref, label, config, created_at, created_by, updated_at, updated_by}]}`. `label` is the MCP source's name for an `mcp_source` binding, the host for a `git` one. Audit `agent.credential.read`.

`PUT /api/v1/agents/{agent_id}/credentials/{kind}/{ref}` — owner, interactive session token. Body `{value, config?}` → `204` (store or rotate). `kind`:
- `mcp_source` — `ref` is an `mcp_sources.id`. The source must exist (`404 mcp_source_not_found`), authenticate with `bearer` or `basic` (`409 oauth_source_not_supported` for OAuth sources, `409 source_auth_method_not_supported` otherwise), and be inside the agent's connection scope (`409 source_not_in_agent_scope`). No `config`.
- `git` — `ref` is a git host alias (`github.com`; anything else `422 unknown_git_host`); `config` must be `{"allowed_repos": ["owner/repo", "owner/*", …]}`, non-empty (`422 invalid_config`).

Other failures: `422 unknown_binding_kind`, `422 value_required`, `422 value_too_long` (16 KiB), `409 vault_key_not_configured` (set `AGNES_VAULT_KEY`), `403 agent_not_owned` for an admin on someone else's agent. Audit `agent.credential.set` with `{kind, ref}`.

`DELETE /api/v1/agents/{agent_id}/credentials/{kind}/{ref}` — owner, session token. `204`, or `404 credential_not_found`. Audit `agent.credential.delete`. Deleting the agent removes all of its credentials.

**What changes at the forward.** When a passthrough MCP call (`POST /api/mcp/passthrough/tools/{tool_id}/call`, or a tool call over the Streamable MCP transport behind `/api/kai/mcp`) runs for an agent — a scoped agent's session token, or the owner token a passthrough agent's sandbox runs under — and that agent holds an `mcp_source` credential for the tool's source, the upstream receives the **agent's** credential, whatever the source's `scope`; a `per_user` source counts as connected. Without one, the owner's/shared credential is used exactly as before. The `mcp.passthrough_call` audit row carries `credential: "agent"|"user"|"shared"|"env"|"none"` (never the value). A stored value is bound to its own row: ciphertext copied onto another agent's or another source's row reads as no credential.

CLI: `agnes agent credential list <slug> [--json]`, `agnes agent credential set <slug> --mcp-source <id> [--value …]` (value read from stdin or a hidden prompt when omitted), `agnes agent credential set <slug> --git-host github.com --allow-repo org/repo …`, `agnes agent credential remove <slug> (--mcp-source <id> | --git-host <host>) [--yes]`. No MCP analogue, permanently — see `tests/test_documentation_api_triple_surface.py`'s `_AGENT_CREDENTIALS_REASON`.

- /api/v1/agents/{agent_id}/credentials
- /api/v1/agents/{agent_id}/credentials/{kind}/{ref}

### `/api/v1/agents/{agent_id}/instruction-artifact` — instructions from an artifact

An agent can follow an Artifact's latest version as its instructions, in chat
and in voice calls, instead of its stored prompt. Owner or admin, session token
or user PAT; any other caller is refused like on the other owner routes.
Requires `agent_profiles` and the `voice_calls` switch (off: `404
{"kind": "voice_calls_disabled"}`); Postgres-only
(`501 requires_postgres_backend` on DuckDB). Errors are
`{"detail": {"error", "message"}}`.

`GET` → `200 {agent_id, source_mode, artifact_id, title, editors: [{kind, id, name}], warning}`.
`source_mode` is `editor` (the stored prompt), `git` or `artifact`; `editors` are the people and
groups who can change the agent's behaviour by editing the Artifact; `warning`
is set when the agent's owner can no longer read it (the agent then fails closed: its
text sessions run a fixed "instructions unavailable" persona and calls are
refused, never the old stored prompt). A viewer who cannot read the Artifact
gets `title: null`.

`PUT` with `{"artifact_id": "..."}` binds it → `200`, same shape. `404
artifact_not_found` (missing, trashed, or the caller cannot read it), `409
prompt_bound_to_git` (an admin must unbind the template-repo prompt first),
`422 instructions_too_long` (over 40 000 characters of text), `422
instruction_artifact_owner_cannot_read` (the agent's owner cannot read it; the
Artifact is read with the owner's access, not the agent's data scope), `422
instruction_artifact_unreadable` (the owner can read it but its published content
could not be read: a temporary storage failure or a broken version), `404 artifacts_disabled` when Artifacts are switched off.

`DELETE` unbinds → `204`; the agent goes back to its stored prompt.

Every session start for an artifact-bound agent (web chat, agent API, Slack)
refuses a caller without `read` on the Artifact with `403`, code
`instructions_not_accessible`, without naming it. Set on the `/agents` page or
with `agnes agent instruction-artifact <slug> [--set <artifact_id> | --clear]
[--json]` (no flag shows the binding). No MCP tool: binding an agent's
instructions is owner configuration, not an action an agent invokes.

- /api/v1/agents/{agent_id}/instruction-artifact

### Voice calls — `/api/v1/agents/{agent_id}/voice-settings`, `/api/v1/agents/{slug}/voice*`, `/api/v1/voice/calls/current`, `/api/voice/twilio/*`

Spoken calls to an agent from the browser or by phone (design
`docs/superpowers/specs/2026-10-08-agent-voice-calls-design.md`). Off by
default behind the `voice_calls` switch; needs `agent_profiles` and the
Postgres app-state backend (`501 requires_postgres_backend` on DuckDB). With
the switch on but no Gemini key in the vault (or, for phone calls, no Twilio
credentials), calls are refused with `503 voice_not_configured`. With the
switch off, `GET`/`PUT /api/v1/agents/{agent_id}/voice-settings`,
and `GET /api/v1/agents/{agent_id}/instruction-artifact` answer
`404 {"kind": "voice_calls_disabled"}` and no Agent Extension is allocated. A
call already in progress when the switch goes off keeps running, and
`GET /api/v1/voice/calls/current` still returns it to the caller. A call and
its transcript are private to the caller; after it ends the caller gets a chat
session with the transcript (its id, a UUID derived from the call id, is the
call's `chat_session_id`) and, from the `voice-call-post`
worker job, a summary.

`GET /api/v1/agents/{agent_id}/voice-settings` — owner or admin. → `200
{agent_id, enabled, voice_name, language_hint, twilio_number, require_pin,
extension, switchboard_number, dial_string, updated_at, usage:
{calls_this_month, minutes_this_month, active_calls}, limits:
{max_concurrent_calls, monthly_minutes, max_call_minutes}}`. Usage never names
a caller. `extension` is the agent's permanent four-digit Agent Extension
(`null` until calls are first turned on); `dial_string` is
`<switchboard_number>,,<extension>`, what a phone contact dials, and is `null`
when `voice.switchboard_number` is not set.

`PUT /api/v1/agents/{agent_id}/voice-settings` — owner, or admin on any agent.
Body `{enabled, voice_name?, language_hint: "auto"|"cs"|"en", twilio_number?,
require_pin?}` (`twilio_number` in E.164; `422` on a malformed value; an absent
`require_pin` keeps the current value) → `200`, same shape. `409
twilio_number_taken` when another agent answers that number. Turning calls on
for the first time allocates the agent's extension, which is never reassigned
(not after turning calls off, not after the agent is deleted); `409
agent_extensions_exhausted` when all 9000 are used. Turning calls off stops new
calls; running calls finish. `require_pin: true` makes every phone call to the
agent ask for the caller's Phone PIN; browser calls do not.

`POST /api/v1/agents/{slug}/voice/ticket` — anyone who may run the agent
(owner, grantee, admin), session token or user PAT. Body `{lang?, chat_session_id?}` (the
browser's language, used when the agent's hint is `auto`; `chat_session_id` is
the open chat the call starts from — its recent messages are given to the voice
agent as context and the transcript is written into that chat instead of a new
one). Admits the call and
→ `201 {call_id, ticket, ws_url, allowance_seconds, agent: {id, slug, name}}`;
the ticket is single-use and lives 60 seconds. Refusals are `{"error",
"message"}`: `403 agent_not_accessible`, `403 instructions_not_accessible`, `404 chat_session_not_found` (unknown, or not
the caller's chat), `409 chat_session_agent_mismatch` (the chat is with a
different agent), `409 chat_session_not_attachable` (the chat has other participants), `409 agent_voice_disabled`,
`409 instructions_too_long`, `409 line_busy` (instance, agent or caller at its
concurrency limit, or less than two minutes left under a minute cap), `503
instructions_unavailable`, `503 voice_not_configured`, `503
coordination_unavailable`.

`WS /api/v1/agents/{slug}/voice` — the call's audio socket, browser
only: PCM16 16 kHz up, 24 kHz down, JSON control frames. `{slug}` is the same
identifier the ticket was issued for (the agent's id for a shared agent). The
ticket never travels in the URL: the first message must be the text frame
`{"type": "auth", "ticket": "…"}`, sent within 5 seconds. The `Origin` must be
the instance's own origin. Close codes: `4401 missing_or_invalid_auth` /
`invalid_or_expired_ticket`, `4403 forbidden` / `call_not_ringing` /
`agent_not_accessible`, `4503 voice_gateway_unavailable` (not a gateway-role
process, or draining). Closing the socket ends the call (`client_disconnected`).

`GET /api/v1/voice/calls/current` — the caller's own ringing or connected call
→ `200 {call_id, agent_id, agent_slug, agent_name, channel, state, started_at,
connected_at}` or `200 null`, so a reloaded page restores a phone call's
presence. Live updates arrive as `{"type": "voice_call", call_id, agent_id,
agent_slug, channel, state, connected_at, end_reason, chat_session_id, at}`
frames on `/api/chat/status/stream`; a terminal frame carries the call's
transcript conversation in `chat_session_id` when one was written. An agent
that hangs up after its goodbye ends the call `ended` / `agent_hangup`.

`POST /api/voice/twilio/incoming` — Twilio's voice webhook for an agent's
number. Authenticated by `X-Twilio-Signature` over the instance's public URL
(`AGNES_BASE_URL`, then `SERVER_URL`, else the request host) and the
account SID; `403 invalid_signature|account_mismatch|twilio_not_configured`,
`400 missing_call_sid`. Answers TwiML: a stream to `/api/voice/twilio/stream`
for a caller whose number passed Phone Enrolment, otherwise a spoken refusal
and hang-up (unregistered number, failed caller-ID attestation, an agent that
does not take calls, no access, line busy). A retried webhook for the same
`CallSid` gets the same answer and creates nothing new.

When the dialled number is `voice.switchboard_number`, the webhook answers
the identified caller with a silent DTMF `<Gather numDigits="4">` posting to
`/api/voice/twilio/extension` instead of a stream.

`POST /api/voice/twilio/extension` — the switchboard's Gather callback, same
signature check (over the action URL, query included). Silence gets one spoken
prompt for the four-digit code, then a goodbye. An unknown extension, an agent
that does not take calls, and one the caller may not run are all answered
"not found" and count as a wrong code: three per call, ten per calling number
per hour and 200 per instance per hour end the call, as does a routing phase
longer than two minutes. A valid extension continues exactly as a call to the
agent's own number.

`POST /api/voice/twilio/pin` — the Gather callback of a PIN-protected agent
(reached from the switchboard or the agent's own number), same signature
check. The right Phone PIN admits the call; three wrong PINs end it
(`pin_failed`), ten in 24 hours lock the person's phone access to
PIN-protected agents until they set a new PIN (`pin_locked`, audited as
`phone.pin.locked`). A caller with no PIN hears that the agent needs one
(`pin_not_set`).

`POST /api/voice/twilio/status` — Twilio's status callback, same signature
check → `204`. A terminal `CallStatus` closes the call.

`WS /api/voice/twilio/stream` — Twilio Media Streams (µ-law 8 kHz), same
signature check on the handshake plus a single-use stream token issued by the
webhook.

Audit actions `voice.call.*` and `voice.twilio.*` carry agent, channel,
outcome and, for phone calls, the numbers; never transcript text, typed digits
or a PIN. The settings are on the `/agents` page and in `agnes agent
voice-settings <slug> [--enabled|--disabled] [--voice NAME] [--language
auto|cs|en] [--twilio-number +E164] [--require-pin|--no-require-pin] [--json]` (no option shows the settings and usage; an empty `--voice` or
`--twilio-number` clears it). Calls themselves are browser and phone audio,
which no CLI or MCP client carries, and there is no MCP tool for the settings:
configuring an agent's phone line is owner configuration, not an action an
agent invokes.

- /api/v1/agents/{agent_id}/voice-settings
- /api/v1/agents/{slug}/voice/ticket
- /api/v1/agents/{slug}/voice
- /api/v1/voice/calls/current
- /api/voice/twilio/incoming
- /api/voice/twilio/extension
- /api/voice/twilio/pin
- /api/voice/twilio/status
- /api/voice/twilio/stream

### `/api/v1/agents/{slug}/responses` and `/api/v1/jobs/{job_id}` — Agent-as-API runtime (one-shot)

`POST /api/v1/agents/{slug}/responses` — one-shot request/response over an owner's agent. `{input: str (required), background?: bool, timeout_s?: int = 120 (clamped 1..600), metadata?: dict, response_format?: {"type": "json_schema", "schema": {...}}, mandate?: {amount_usd: str, task: str, per_purchase_cap_usd?: str}}` → `200 {answer, session_id, response_id, usage, agent_config_hash, request_id}` when the turn completes within `timeout_s`, or `202 {job_id, run_id?}` when `background: true` was requested OR the sync wait outran `timeout_s` (the run itself is never killed — only the wait is bounded; a timed-out sync call degrades to a background job that resumes waiting on the SAME session instead of re-sending the prompt). A turn that ended on an engine error with nothing answered (the engine refused it, the runner crashed, a budget cap such as `run_budget_exhausted`) is `502 {code, message, session_id, usage}` — `code` is the error's kind — and its run is recorded `failed`, the same as the background path; it is never a `200` with an empty `answer`. With `response_format: {"type": "json_schema", "schema": {...}}` the schema is appended to the prompt as an instruction, and the collected answer is parsed as JSON (a ```json fence around it is tolerated) and validated against the schema: a valid answer is a `200` that also carries `parsed`, and anything else — not JSON, not matching, or a schema that cannot be evaluated — is `422 {code: "schema_validation_failed", message, session_id, usage, raw_answer}`. The turn has already spent its tokens, so the answer and usage come back with the failure, the `422` is replayed under an `Idempotency-Key` like any other terminal response, and a background job fails with the same error (`GET /api/v1/jobs/{job_id}` → `error`). If the evaluator ITSELF fails (it cannot start, it crashes, or too many evaluations are already waiting) that is no verdict on your schema: the answer is `503 {code: "evaluator_unavailable", message, session_id, usage, raw_answer}` with a `Retry-After`, the run is recorded `failed` with its usage, the `503` is replayed under an `Idempotency-Key` for three seconds only (not for the day a real response is, and shorter than the `Retry-After`, so a client that waits as told reaches a working evaluator), and a background job fails under the same `code`, its `error` carrying the same body. Inside the request the model turn is never re-run for it: what is retried, up to three times, is the check. A retry by the client is a new request and runs the turn again, which is why the paid `raw_answer` comes back with the `503`. The schema is the caller's, so it is never evaluated in the API process: it runs in a separate process that is held to 5 seconds of CPU time (a bound that does not move with the host's load; the wall clock, 30 seconds, is only a backstop for a starved process) and caps its own memory, and a schema that has not finished within that, or that outgrows the memory allowance — a catastrophic `pattern` against a near-match answer, a `$ref` chain that fans out — is the same `422` with a `message` that names what ran out, instead of a stalled server. A `$ref` that points outside the schema (a URL or a `file:` path) is never fetched or read and is reported the same way (`response_format schema could not be evaluated`); references inside the schema (`#/$defs/…`, `$anchor`, `$id`) resolve as usual. `run_id` is present whenever the `agent_runs` row could be opened (Postgres app-state only, A3 ratchet — absent on a DuckDB-backed instance) and gives a non-admin caller a handle on the run itself: `GET /api/v1/agents/{slug}/runs/{run_id}` (below) is owner-or-runnable-grantee scoped, unlike the admin-only generic `GET /api/jobs/{job_id}` (issue #2493). It reports the run's status, usage, cost and attention state — the ANSWER comes from the owner-scoped `GET /api/v1/jobs/{job_id}` / `agent_job_get` below, which is the only surface that returns the full result. Callable with either an interactive session token or an agent PAT scoped to this exact agent (403 `agent_pat_wrong_agent` otherwise); requires the same `ResourceType.CHAT` grant the web chat UI does. A human caller (interactive session or user PAT) without that grant gets `403 chat_access_denied` for every `{slug}` — an agent that exists, one it cannot run, a deleted one or one that does not exist — so the answer names the missing grant without revealing which agents exist; a caller with the grant still gets `404 agent_not_found` for an agent it cannot run, and an agent PAT keeps `404 agent_not_found`. Supports an `Idempotency-Key` header (scoped to the caller+agent): a replay with an identical request body returns the original response verbatim; a replay with a different body under the same key is `409 idempotency_key_reuse`. **`mandate`** (experimental Agent Wallet, Postgres only) gives this one run a Spending Mandate funded by the caller: it is bound to the run's session after the session exists and before the prompt is sent, and expires one hour after the run's timeout. A request carrying it needs the `wallet` switch on (`404 {kind: "wallet_disabled"}` otherwise) and a human credential, an interactive session or the caller's own full-surface PAT (`403` for an agent PAT, a stack-surface PAT or a sandbox identity); requests without it accept the same credentials as before. The amounts, the caller's Spending Allowance (present, not frozen), the right to run the agent and an active wallet are checked before anything runs, as `{code, message}` errors (`422 invalid_amount`, `403 allowance_missing`, `403 allowance_frozen`, `409 wallet_not_provisioned`); a refusal when the mandate is bound sends no prompt and is the same error on the synchronous path, or a failed job with `error: {code, message}` in the background. A background job that is picked up again after a worker crash does not create a second mandate. **Start deadline.** A background run (this endpoint with `background: true`, a schedule tick, an inbound trigger) that is still queued when `agents.run_start_deadline_seconds` (instance config, default `900`, `0` = no deadline, read on every run) has passed since its job was accepted is not started: no prompt is sent. The deadline is checked on the chat loop right before the session is created and again right after, before any per-run Spending Mandate is bound; a run refused at the second check has an opened, empty session with no mandate, whose id is in `session_id` (`null` otherwise). Its job fails with `error: {code: "start_deadline_passed", message, waited_seconds, deadline_seconds, session_id}` and its run closes `failed` under the same `error_code`. The age counts from the job's creation, so a job put back in the queue keeps its original age. A job that only waits on a turn already running (the background leg of a sync call that outran `timeout_s`) is exempt. **Run record.** On Postgres every run is recorded before anything is started: if its `agent_runs` row cannot be written the call is `503 {code: "run_record_unavailable"}` and no job is queued and no prompt sent. Before the prompt is sent the run's session and turn are written to that row once; if that fails the session is closed unsent and the run is recorded `failed` (`run_record_missing`, `run_dispatch_refused`). A sync wait that outran `timeout_s` while an answer was still being written is a `202` with the job that keeps waiting on the same turn, never a `200` with part of the answer. A run whose session is deleted while it is still running stops paying: its later purchases are refused with `run_cancelled`, and it is recorded `cancelled` (`error_code: session_purged`). Its job then fails with `error: {code: "session_purged", message, session_id, usage, partial_answer, previous_error}` — the answer it had already produced, if any, as `partial_answer`, never as proof the turn finished — and its earlier `result` is kept with `partial: true` added; a synchronous call still waiting on it answers `409` with the same `code`, `message`, `session_id`, `usage` and `partial_answer` (replayed under an `Idempotency-Key`), and the `job.failed` notification is delivered at least once, so a receiver dedupes on `event_id`. Such a session is never resumed or respawned: its sandbox is torn down instead. A permanent delete (`DELETE /api/chat/sessions/{chat_id}/permanent`) records that stop before it tears the sandbox down; if it cannot, the delete answers `503 run_fence_unavailable` and nothing is deleted. A GDPR hard delete of a user (`DELETE /api/users/{user_id}?hard=true`) does the same before it deletes anything: it stops every still-running run the user owns or started, revokes every active Spending Mandate the user funds and freezes their Spending Allowance (both audited like the finance controls, reason `the person was deleted`), and tears down every conversation of the user; if any step fails it answers `503` (`run_fence_unavailable`, `wallet_disarm_unavailable` or `session_teardown_failed` with `session_id`) and nothing is deleted.

The CLI wraps both: `agnes agent ask <slug> --background` (always sends an `Idempotency-Key`, prints `job_id`/`run_id`) and `agnes agent job <job_id> [--wait] [--timeout N]`. A slug of a shared agent is resolved by the CLI through `GET /api/v1/agents`; the runtime routes themselves resolve a grantee only by id.

`GET /api/v1/jobs/{job_id}` — owner-scoped read of a background/degraded job (`404` unless the caller owns it). The body carries a top-level `session_id` as soon as the job has one — for a sync-timeout degrade that is the session it resumed, available while the job is still `queued`/`in_progress` — and `null` for a background job that has not started its session yet; it is the key `GET /api/v1/sessions/{session_id}/files` takes. Maps internal job status to `queued|in_progress|completed|failed` — a job whose turn ended on an engine error with no answer is `failed`, its `error` a structured `{code, message, session_id, usage}` (`code` is the engine error's kind) and its webhook `job.failed`; a `completed` job's `result` carries the same `{answer, session_id, usage}` shape the synchronous 200 response does — this is the endpoint that returns the ANSWER after a degrade. Mirrors the `agent_job_get` MCP tool — a single, non-blocking status/result read (the non-admin counterpart to `admin_job_get`, which reads the separate admin-only worker queue instead). CLI (`agnes agent ask`) polls it directly. The `202`'s `run_id` is a handle on the run ROW, not a second answer path: `GET /api/v1/agents/{slug}/runs/{run_id}` (below) reports the run's status, usage, cost and attention state and keeps the answer only as a capped `summary` — `outcome` stays null for an `agent_response` run that carried no `response_format`, since `close_agent_run_for_job` writes the summary and the usage rather than the full result; a run that did carry one (the request's, or its schedule's) and completes with an answer (`succeeded`, or `needs_attention` when an unattended turn auto-denied a tool call) keeps the schema-validated answer there.

- /api/v1/agents/{slug}/responses
- /api/v1/jobs/{job_id}

### `/api/v1/jobs/{job_id}/files` — an agent run's generated output files (TEAG-234)

A one-shot run can write deliverables under `outputs/` in its sandbox; the turn-end harvest (see `/api/v1/sessions/{id}/artifacts` below) already copies them into the `agent_artifacts` registry regardless of which surface created the session. These two routes are the Desktop/MCP-reachable way to list and download them, keyed by `job_id` (the handle a `background: true` or sync-timeout-degraded `/responses` call hands back) rather than by `session_id` — a Desktop/MCP caller working through jobs never has to learn the session id first. Auth is the exact same `_owned_job_or_404` check `GET /api/v1/jobs/{job_id}` uses, including the agent-PAT cross-agent-scope refusal; 404 is never distinguished between "no such job", "not your job" and "no such file".

`GET /api/v1/jobs/{job_id}/files` — `200 {files: [{path, name, size_bytes, modified_at}], truncated, source, supported}` (same `SessionFilesResponse` shape as `GET /api/chat/sessions/{chat_id}/files`, and the SAME engine/host branch — a `kai-agent`-backed run is listed from the live engine sandbox, a `docker`-provider one from the host session dir) — merged with whatever the turn-end harvest already copied out. A job that has not reached a session yet (still queued/running) answers `{files: [], truncated: false}` rather than 404 — the job is real, it just has not written anything. Mirrors the `agent_job_files` MCP tool.

`GET /api/v1/jobs/{job_id}/files/download?path=...` — downloads one file (`path` from the listing above), streamed from the live sandbox (engine or host, whichever backs this instance's `chat.provider`) when it still has it, from the harvested copy otherwise — same `Content-Disposition: attachment` + `nosniff` posture as every other file-serving route in this API. Mirrors the `agent_job_file_download` MCP tool, which additionally inlines small files as base64 directly in its JSON response (see that tool's own docs) rather than requiring a second call.

- /api/v1/jobs/{job_id}/files
- /api/v1/jobs/{job_id}/files/download

### `/api/v1/sessions/{session_id}/files` — an agent session's generated files, by session id (TEAG-234)

A synchronous `POST /api/v1/agents/{slug}/responses` `200` (and the `agent_ask` MCP tool) returns `session_id` and no `job_id`; the job-keyed routes above only serve background runs. These session-keyed routes serve the same files for a synchronous answer, and share one implementation with the job routes. The REST `200` body itself carries no `files` list: the `agent_ask` MCP tool and `agnes agent ask` add one by listing the session, and a REST caller lists it with `GET /api/v1/sessions/{session_id}/files`, which returns every file of the session (the `files` in an `agent_ask` result and the lists the CLI prints show the deliverables under `outputs/` only).

`GET /api/v1/sessions/{session_id}/files` — same `SessionFilesResponse` as the job listing. Owner-only: `404` for an unknown session, someone else's session, and (agent-PAT caller) a session of a different agent than the PAT's own. The listing also carries the files of the sessions this one delegated to (`delegate_to_agent`, the caller's own child sessions, at most ten), each entry stamped with the `session_id` it lives in (an entry of the session itself has none): download or link such a file with that `session_id`. An agent PAT of the delegating agent may reach the child sessions it delegated, and no others; child sessions are discoverable on the Postgres backend only. `?live=false` skips the live engine-sandbox call and lists only files already harvested or uploaded (the fallback `agent_ask` and the CLI use when the live listing times out). Mirrors the `agent_session_files` MCP tool and `agnes agent files`.

`GET /api/v1/sessions/{session_id}/files/download?path=...` — downloads one file (`Content-Disposition: attachment`, `nosniff`), same scoping and serving rules as the job download. A `404` carries `{code: "file_not_found", hint}`: a file larger than `chat.agent_api_artifact_max_bytes` (25 MiB by default), or beyond `chat.agent_api_artifact_max_files` (20 by default) per run, is not kept once the sandbox ends. Mirrors the `agent_session_file_download` MCP tool and `agnes agent file`.

`POST /api/v1/sessions/{session_id}/files/link` — body `{path}` → `200 {url, expires_at}`. Mints a short-lived signed link a browser can open with no `Authorization` header. Same ownership as the listing; the file must exist and lie under `outputs/` (`404 file_not_found` otherwise, so a workspace file the agent did not produce is refused like a missing one), `path` is validated like the download (`400`). A signed link whose path is outside `outputs/` answers the uniform `404` when opened. The `url` is built on the instance's public URL — `PUBLIC_URL`, `server.public_url`, `AGNES_BASE_URL` or `SERVER_URL`, whichever is set first and is an absolute `http(s)` origin (a bare `host:port` is ignored), a path prefix kept — the request's own host is never used, so with no such origin the answer is `409 {code: "public_url_not_pinned", message, hint}` rather than a localhost link. The lifetime is the `agent_runtime.file_link_ttl_s` instance setting (default 600 seconds, clamped to 60-86400, editable in `/admin/server-config`). Audited as `agent.session_file_link` with the path, never the token.

`GET /api/v1/files/shared/{token}` — serves the file named by a link minted above, with NO authentication header: the signed token (server-key JWT, `typ` `agent_file_link`, carrying the owner, session and path) is the credential. Every failure — unknown, tampered or other-typed token, a session that is no longer the minting user's, a file that no longer resolves — is the same `404 {code: "link_not_found"}`. The one exception is a token whose signature is valid but whose lifetime ran out: it answers `410` with a fixed page (`text/html` when the client accepts it, `text/plain` otherwise) saying the link expired and to ask for a new one, naming nothing else. Every response carries `Cache-Control: no-store`, `Referrer-Policy: no-referrer` and `X-Robots-Tag: noindex`. Read-only. Audited as `agent.session_file_shared_download` (never the token). The `agent_session_file_download` and `agent_job_file_download` MCP tools return such a link as `download_url` (with `expires_at`) for a file over the 256 KiB inline cap.

- /api/v1/sessions/{session_id}/files
- /api/v1/sessions/{session_id}/files/download
- /api/v1/sessions/{session_id}/files/link
- /api/v1/files/shared/{token}

### `/api/v1/agents/{slug}/usage` — Agent-as-API monthly token usage (V1b Task 8)

`GET /api/v1/agents/{slug}/usage?period=YYYY-MM` — per-agent monthly token usage against its budget, plus a per-caller breakdown for a SHARED agent (C2.3) run by multiple users (remediation Track C, C2.4). Auth (`require_agent_usage_principal`) is owner/runnable-grantee/agent-PAT like `/responses`, PLUS an admin inspection fallback the other runtime routes deliberately lack. `period` defaults to the current UTC month; an explicitly passed value that isn't `YYYY-MM` is `400 {"code": "invalid_period"}`. Returns `{period, agent_slug, input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens, total_tokens, budget_limit, budget_remaining, by_caller}` — the usage-shaped fields mirror Anthropic's own usage object. `total_tokens` is `input + output + cache_creation`, deliberately EXCLUDING `cache_read_tokens` (informational only) — the same quantity the broker's `check_budget` compares against `token_budget_monthly`, so `budget_remaining` (floored at `0`) lines up with when a call against this agent would actually start 429ing with `budget_exhausted`. On the kai engine a run started once the budget is spent fails before the engine is called: `POST /api/v1/agents/{slug}/responses` answers `502 {code: "budget_exhausted"}`, a background job fails under the same code, and the run is recorded `failed` with `error_code: budget_exhausted`, `end_reason: budget_exhausted` and a one-line `attention_reason`. `budget_limit`/`budget_remaining` are `null` for an agent with no configured budget. `by_caller` is a list of `{caller_user_id, input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens, total_tokens}`, one row per distinct caller who ran the agent that month (`caller_user_id` is `null` for an unattributed row — pre-C2.4 usage, or the DuckDB backend, which has no column to distinguish callers) — visible ONLY to the agent's owner or an admin; a plain runnable grantee gets `by_caller: null` (aggregate totals only, never other callers' usage). Mirrors `agnes agent usage` and the `agent_usage` MCP tool.

- /api/v1/agents/{slug}/usage

### `/api/v1/agents/{slug}/tools` — Which passthrough tools an agent has for you

`GET /api/v1/agents/{slug}/tools?surface=interactive|api` — the passthrough tools this agent has for the caller, each `available`, `limited` (listed but a call would be refused or needs approval) or `unavailable`, with a fixed `code`, `message` and `remedy` when it is not available. Computed for the caller's own identity the way a run starts, without starting one: no session, token or upstream call, no rate-limit allowance used. `check` is `ok`, `failed` (the check could not run; never read it as an empty list) or `not_supported` (this instance's chat engine is not checked yet). A tool the caller may not be told about is counted in `hidden_unavailable`, not named; messages carry no URLs, addresses or policy details. `surface=api` marks an approval-gated tool without a saved approval `limited` (`approval_required`). Auth is the `/responses` chain (owner, runnable grantee, user PAT; an agent PAT only for its own agent), and an agent's own credential can read its own agent. Posture `exempt:self`. CLI: `agnes agent tools <slug> [--surface] [--json]`. MCP: `agent_tools`.

- /api/v1/agents/{slug}/tools

### `/api/v1/agents/{slug}/sessions` and `/api/v1/sessions/{id}` — Agent-as-API multi-turn sessions, SSE (V1b Task 4)

Multi-turn counterpart to the one-shot runtime above: create a session bound to an agent, then stream one turn at a time as Server-Sent Events. Auth is owner/agent-PAT scoped exactly like `/responses` (`403 agent_pat_wrong_agent` on the create-session call; every `/api/v1/sessions/{id}/*` route instead collapses ANY mismatch — wrong owner, or an agent PAT bound to a different agent — to a uniform `404 session_not_found`, never leaking cross-owner existence). A SOLO session with `agent_id` null (e.g. a Slack DM, or a pre-2026-08-18 web conversation) is driveable the same way by its CREATOR on every one of these routes; a co-session and an agent PAT are both refused with that same `404`, and `POST /sessions/{id}/memories` answers `409 no_agent` there instead of running.

A credential minted for one chat session (a chat-session token, an agent credential running in that session, or a data-app viewer token minted from it) that calls a session-driving route for a different session — `POST /api/v1/sessions/{id}/messages`, `/approvals/{request_id}`, `/questions/{request_id}`, a chat ticket reissue or a co-session join ticket — answers `403 {"code": "session_credential_mismatch", "hint": ...}` on every instance. Reads keep their own rules.

`POST /api/v1/agents/{slug}/sessions` — `{}` → `201 {"session_id": "..."}`. Creates an API-surface (`Surface.API`) chat session bound to the agent; no prompt is sent yet. Same credentials and `ResourceType.CHAT` grant as `/responses`, with the same answer for a human caller without the grant: `403 chat_access_denied` for every `{slug}`, never `404 agent_not_found`. `429 {"code": "concurrency_cap", "hint", "open", "cap", "sessions"}` on the same per-user concurrency cap `/responses`, `POST /api/v1/sessions/{id}/messages` (when the send would resume an idle session into a running turn) and the web chat UI enforce — `open` and `cap` are the counted conversations and the limit, `sessions` the ids holding the slots, so a client can say "3 of 3" and name them instead of parsing `hint`. No `Retry-After`: the cap has no reset clock, a slot frees when a counted conversation finishes its turn or is deleted. The caller's standing before the call is `GET /api/me` → `conversations`.

`POST /api/v1/sessions/{id}/messages` — `{input: str (required), response_format?: dict, interactive?: bool (default false)}` → `200 text/event-stream`. Attaches a fresh sink for this one turn, sends `input`, and streams AG-UI events (`RUN_STARTED`, `TEXT_MESSAGE_CONTENT` deltas, `TOOL_CALL_START`/`TOOL_CALL_END`, then a terminal `RUN_FINISHED` or `RUN_ERROR`) until the turn ends. Each SSE record carries an `id: {session_id}:{seq}` line (monotonic per session). `response_format` is accepted on the wire but not yet enforced (full structured-output support lands in V1b Task 7). A second concurrent `POST .../messages` for the same session is rejected with `409 {"code": "turn_in_flight"}` — only one turn may be in flight per session. Disconnecting the SSE client does NOT cancel the turn — the run keeps going server-side (and burns budget) until it finishes or `POST .../cancel` is called explicitly; a turn that never emits a terminal frame is force-terminated with `RUN_ERROR{code: "idle_timeout"}` after a bounded idle window. `idle_timeout` ends only the stream and releases the one-turn lock, not the turn: it keeps running, so a `POST .../messages` sent after it is accepted but queues behind the still-running turn and starts another turn once it finishes — resending the same input can repeat the work and its cost, one run after the other. Do not resend on `idle_timeout`: read the first turn's answer with `GET /api/v1/sessions/{id}` once it has been saved, or send `POST .../cancel` (asynchronous — the turn stays in flight until the runner honours it).

The `messages` body also takes `interactive?: bool` (default `false`). With `interactive: true` this request's sink advertises that it can answer a card, so an approval or an AskUserQuestion raised mid-turn reaches the stream as an `APPROVAL_REQUEST`/`QUESTION_REQUEST` event instead of being auto-resolved as `unattended`. Attendance is re-derived from the attached sinks on every read and is never latched: if the client disconnects while a card is pending, the card resolves immediately as `unattended` (a deny) — there is no grace period, and the client should resend the prompt.

Event vocabulary on this stream:

| event | payload | terminal |
|---|---|---|
| `RUN_STARTED` | — | no |
| `TEXT_MESSAGE_CONTENT` | `delta` | no |
| `TEXT_MESSAGE_END` | `content` | no |
| `TOOL_CALL_START` | `name`, `args`, `tool_use_id?` | no |
| `TOOL_CALL_END` | `result`, `name?` (the tool name, as in `TOOL_CALL_START`), `tool_use_id?` | no |
| `APPROVAL_REQUEST` | `request_id`, `tool`, `command`, `reason`, `timeout_seconds`, `plan?`, `tool_use_id?` | no |
| `APPROVAL_RESOLVED` | `request_id`, `decision` (`allow`\|`allow_session`\|`deny`\|`timeout`\|`cancelled`\|`unattended`), `reason?`, `remembered?`, `tool_use_id?` | no |
| `QUESTION_REQUEST` | `request_id`, `questions[]`, `timeout_seconds` | no |
| `QUESTION_RESOLVED` | `request_id`, `decision` (`answered`\|`dismissed`\|`timeout`\|`cancelled`\|`unattended`), `answers?`, `reason?` | no |
| `CONFIRMATION_REQUIRED` | `reason` (`tool_call_budget`), `budget` (int) | no — the run's own `RUN_FINISHED` follows |
| `RUN_FINISHED` | — | yes |
| `RUN_ERROR` | `message`, `code?`, `retry_after_seconds?` | yes |

`APPROVAL_RESOLVED`/`QUESTION_RESOLVED` say the card is retired and carry the decision that was SUBMITTED for it — never that the runtime applied it. The embedded engine emits the resolution as soon as it claims the decision, ahead of the hand-over to the engine, so a tool line can never complete under a card that still has live buttons; if that hand-over then fails, a `RUN_ERROR` follows carrying the same `request_id` with `card_state: "delivery_failed"`. The card stays retired either way — do not re-answer it.

`request_id` is opaque (`appr-…`/`ques-…` from the native runner, or the engine's toolCallId) — use it, never the SSE envelope's `id:` line, which is the per-session frame sequence. Every terminal event retires all outstanding cards on the client. `RUN_ERROR.code` is **informational and unstable**: it is the frame's `code` when that is a non-empty string, else its `kind`, else absent; internal categories (`idle_timeout`, `lease_lost`, `stream_overflow`, `engine_approval_failed`, …) are forwarded unmapped, clients must tolerate unknown values and must never infer execution state from one. When the runtime knows how long the caller should wait before the next message — the embedded engine's burst limit, `code: "rate_limited"` — the event also carries `retry_after_seconds` (a positive integer, absent otherwise), the same number the `message` quotes.

There is no artifact event on this stream. Sandbox artifacts are harvested by a detached task after the turn's terminal event, so a live "artifacts updated" event would fire before the harvest could back it up; clients fetch `GET /api/v1/sessions/{id}/artifacts` after `RUN_FINISHED`/`RUN_ERROR` instead (bounded backoff — 1, 2, 4, 8 s, then stop — with a manual refresh always available).

While the response is open the server emits an SSE comment line `: keepalive` every 15 s of silence — transport liveness only (proxies, the CLI's 320 s read timeout); it never counts as runner progress. A turn with a card pending gets its idle allowance stretched to that card's `timeout_seconds` plus a 30 s grace, never shortened below the default idle window.

`GET /api/v1/sessions/{id}` — `{session_id, agent_id, state, agent_post_seq?, messages: [...]}` — session state (`active`/`archived`) plus the message history. `agent_post_seq` is the agent-post counter of an agent conversation or topic as it stood before the messages were read (`0` for any other session), so a client that acknowledges it through the read routes below never marks a post it did not display. It is present only when the response includes the newest message: the unpaged history when it is not cut at its 500-message limit, and the first `direction=backward` page (no `cursor`); an older page carries none. `GET /api/chat/sessions/{id}/messages` carries the same field in its paged envelope (with `limit`, `cursor` or `direction`) on the page that reaches the newest message only: the forward page with `next_cursor: null`, or the backward page requested without a `cursor`. With `direction=backward` it returns the newest `limit` (1..200, default 50) messages instead, oldest first within the page, plus `next_cursor` naming the page just older (null at the start); pass it back as `cursor`. An unknown or foreign cursor is `400 invalid_cursor`. Backward paging on a DuckDB app-state backend is a typed `501`.

A session that has read BigQuery under its starter's own credential is private to the starter: every `/api/v1/sessions/{id}` route answers anyone else (the agent's owner, an agent PAT of an agent the starter does not own) `404 session_not_found`, and its runs store no `summary`. A delegated read in a session that cannot be private (someone else's agent, a shared or co-driven conversation) answers `403 session_not_private`. See [`source-permissions.md`](source-permissions.md#private-sessions).

`POST /api/v1/sessions/{id}/cancel` — `202 {}` — cancels the in-flight turn (if any); the session itself is preserved (contrast `DELETE`, which archives it).

`DELETE /api/v1/sessions/{id}` — `204` — kills the live runner (if any) and archives the session (`409 main_conversation` for a person's main conversation with an agent, which is never archived or deleted). Before killing, best-effort harvests any artifacts the session's sandbox produced (see below) — the handle is only reachable while the sandbox is still live, so this must happen first.

`POST /api/v1/sessions/{id}/approvals/{request_id}` — `{decision: "allow"|"allow_session"|"deny"}` → `202 {delivered: bool, outcome: "accepted_local"|"published"|"no_destination"|"failed", reason?: "unknown_request"}`. `400 invalid_decision` for anything else, `404 session_not_found`, `403 chat_access_denied`. **`delivered` is acceptance, not application** — it means the decision reached the runner's stdin or the cross-gateway control stream, never that a runner was still parked on that request or acted on it. There is deliberately no `409`: while a card is still open a second answer is a harmless no-op at the gate and still reports `delivered: true`, but an id the session is NOT holding — already resolved, never raised, or a question id sent to this route — is refused with `failed`/`unknown_request`. That rule is the same on the native runner and the embedded engine: the gate registers a request before the card is emitted, and the session registers it before the card reaches any client, so an answer is never refused for arriving early.

**`outcome: "failed"` means NOT CONFIRMED, not "nothing happened".** It covers two different situations: a destination that rejected the id outright (`reason: "unknown_request"`), and a write/publish this server could not confirm within its internal bound — in the second case a timed-out write may already have been applied inside the sandbox. Either way, treat the card as unresolved until the matching `APPROVAL_RESOLVED`/`QUESTION_RESOLVED` event arrives on the SSE stream; do not re-POST the same decision on a `failed` outcome — a blind retry can double-apply a decision the sandbox already took.

`POST /api/v1/sessions/{id}/questions/{request_id}` — body is exactly one of `{answers: {"<question text>": "<label or free text>"}}` or `{dismissed: true}`; both or neither is `400 invalid_answer`. Same `202` shape (including the `failed` caveat above), same auth, same idempotency posture. As on the approval route, a question id the session is not holding (already answered, timed out, or never raised) reports `outcome: "failed", reason: "unknown_request"` instead of a false `accepted_local` — the engine would have dropped it silently and the caller would have waited for a resolution that never comes. Answers are keyed by the question text and a multi-select answer is the chosen option labels joined with `", "` — the same serialization the web composer sends. The server hardens the dict (at most 8 pairs, key ≤ 2000 chars, value ≤ 4000) before it reaches the sandbox; an `answers` payload that hardens to NOTHING usable (`{}`, whitespace-only values, non-string values) is rejected with `400 invalid_answer` rather than silently delivered as a dismissal — sending answers and having them treated as a decline with no signal back would be exactly the kind of silent coercion this API avoids elsewhere. Send `{dismissed: true}` to actually decline the question.

- /api/v1/agents/{slug}/sessions
- /api/v1/sessions/{session_id}
- /api/v1/sessions/{session_id}/messages
- /api/v1/sessions/{session_id}/cancel
- /api/v1/sessions/{session_id}/approvals/{request_id}
- /api/v1/sessions/{session_id}/questions/{request_id}

### `/api/v1/agents/{agent_id}/conversation` — Agent conversations

One main conversation per person and agent, behind the `agent_conversations` switch (default off; every route answers `409 {"code": "agent_conversations_disabled"}` while it is off, and `501` on a DuckDB app-state backend). The path takes the agent's canonical id; the caller's own agent slug is accepted in its place. The agent must be owned by the caller or shared to them (`404 agent_not_found` otherwise), the caller needs the chat grant (`403 chat_access_denied`), and an agent PAT is refused (`403 agent_pat_not_allowed`): the conversation belongs to the person, never to the agent's credential.

`POST /api/v1/agents/{agent_id}/conversation` — `201` when this call created the conversation, `200` when it already existed, body `{session_id, agent_id, message_count, last_message_at, agent_post_seq, read_seq, unread, segment_started_at, created}`. Returns the caller's main conversation with the agent and creates it on first use; idempotent and race-safe (two concurrent first calls yield one conversation, `created: true` for one of them). The conversation is an ordinary chat session, so it is driven through `POST /api/v1/sessions/{session_id}/messages` and read through `GET /api/v1/sessions/{session_id}` (`direction=backward` for the newest page, see above). It is private to its owner: the agent's owner and agent PATs get `404 session_not_found` on it, it cannot be archived or deleted (`409 main_conversation`), and it cannot be invited into a co-session (`409 main_conversation`). A shared agent's conversation stops answering when the agent stops being runnable for the owner. Runtime limits apply per segment: when the tokens billed since the segment began reach `chat.max_session_tokens`, or the sandbox's active time reaches `chat.max_session_seconds`, the next turn starts on a fresh sandbox with the recent history restored; the transcript and the daily and monthly budgets are untouched.

`GET /api/v1/agents/{agent_id}/conversation` — the same body without `created`; `404 conversation_not_found` when there is none yet. Never creates one.

`POST /api/v1/agents/{agent_id}/conversation/read` — `{seq}` → the conversation body. Moves `read_seq` forward to `seq` (never backward, never past `agent_post_seq`); `unread` is `agent_post_seq > read_seq`. It never touches a topic. CLI: `agnes chat conversation read <agent> --seq N [--json]` (`--seq` is required; there is no "latest").

`GET /api/v1/agent-conversations` — `[{session_id, agent_id, agent_slug, agent_name, is_default, is_personal_agent, last_message_at, agent_post_seq, read_seq, unread, topics}]`. The caller's main conversations, newest activity first, one per agent the caller can still run (a deleted agent or one no longer shared drops out). Same access rules as the routes above. Never creates a conversation. This is what the web rail's Agents section reads. With the `agent_topics` switch on, `topics` lists the agent's open topics `[{session_id, title, last_message_at, agent_post_seq, read_seq, unread, created_by}]` and the row's `unread` is true when the main conversation or any open topic has an unread post; with it off `topics` is empty and `unread` is the main conversation's alone. CLI: `agnes chat conversations [--json]` — `--json` prints `{data: [...], source: "server"}`, each row adding `main_unread` (`agent_post_seq > read_seq` of the main conversation alone) and a relative `url` (`/chat?agent=<agent_id>`, a topic's `/chat?session=<id>`).

Covered by the path list:

- /api/v1/agent-conversations
- /api/v1/agents/{agent_id}/conversation
- /api/v1/agents/{agent_id}/conversation/read

### `/api/v1/agents/{agent_id}/topics` — Agent topics

Besides the main conversation a person can keep several topics with an agent, each its own chat session with its own history and unread mark. Behind the `agent_topics` switch (default off, and only effective while `agent_conversations` is on): every route below answers `409 {"code": "agent_topics_disabled"}` while it is off, and `501` on a DuckDB app-state backend. Access is the conversation's: the agent must be owned by or shared to the caller (`404 agent_not_found`), the caller needs the chat grant (`403 chat_access_denied`) and an agent PAT is refused (`403 agent_pat_not_allowed`). A topic belongs to the one person it was opened for: the agent's owner and agent PATs get `404` on it, it cannot be deleted or invited into a co-session (`409 agent_topic`), and with the switch off it is hidden and refuses writes while its history is kept.

`GET /api/v1/agents/{agent_id}/threads` — `{source: "server", data: [{session_id, kind, title, agent_id, agent_slug, message_count, last_message_at, agent_post_seq, read_seq, unread, closed_at, created_by}], has_more, next_cursor}`. The main conversation first (`kind: "main"`), then topics (`kind: "topic"`) by creation, newest first, a stable order that paging by `next_cursor` (a keyset on creation time and id) can never skip a row in, whatever activity does; sort by `last_message_at` client-side if you need activity order; `?include_closed=true` adds closed topics (`closed_at` is set) and `?closed_only=true` lists only closed ones. `limit` is 1 to 200 (default 50); carry `next_cursor` back verbatim as `cursor` (`400 invalid_cursor` otherwise).

`GET /api/v1/agent-threads/{session_id}` — one thread body (with `agent_slug`) for a thread of the caller's; `404 thread_not_found` for any other.

`POST /api/v1/agents/{agent_id}/topics` — `{title}` → `201` with the thread body. Opens a topic and creates the main conversation if there is none. `409 topic_limit_reached` (body also carries `limit`) when the caller already has `agent_conversations.max_open_topics_per_agent` open topics (default 20) with this agent; the count and the insert are serialized per person and agent, so concurrent creates cannot pass the limit.

`PATCH /api/v1/agent-threads/{session_id}` — `{title?, closed?}` → the thread body. Renames a topic and/or closes it (`closed: true`) or reopens it (`closed: false`). `409 turn_running` while an answer is being written in the topic, `409 topic_limit_reached` when reopening would pass the open-topic limit, `409 main_conversation` for the main conversation, `404 thread_not_found` for a thread that is not the caller's. A closed topic is hidden from the rail, keeps its history, refuses new messages (`409 topic_closed`) and is never written to by the agent. A body with both a rename and a close or reopen is applied in one transaction or not at all. Archiving a topic through `PUT /api/chat/sessions/{id}/archived` closes it and restoring reopens it; `PUT /api/chat/sessions/{id}/title` refuses a topic (`409 agent_topic`), rename with this route.

`POST /api/v1/agent-threads/{session_id}/read` — `{seq}` → the thread body. Session-addressed twin of the conversation read route: moves `read_seq` forward to `seq`, never backward and never past `agent_post_seq`. Works for the main conversation and topics. CLI: `agnes chat topic read <topic-id> --seq N [--json]`.

`POST /api/v1/agent-posts` — `{text, topic_id?, new_topic_title?, key?, sources?, final?}` → `200 {session_id, message_id, seq, replayed, topic_created, title}`. The running agent's own posting tool (`post_to_conversation`), not a durable user credential: it is authenticated by the identity credential of a live agent session (an interactive turn, a schedule, Run now, an inbound trigger or a delegated child), and the person and agent come from that session, never from the body. A delegated agent posts into the original caller's conversation with itself. With no target the message goes to the person's main conversation; `topic_id` names one of their topics; `new_topic_title` opens a new topic and posts its first message. Giving both is `422 post_one_target_only`. `sources` (at most 20 entries of at most 200 characters each, shown as plain text with Markdown and HTML markup escaped, else `422 post_sources_invalid`) are the references behind the message and are stored under the text as a **Sources** list; they count as part of the text for `key` replays. With the `autonomous_agent` switch on, a post made by an unattended run (schedule or trigger) also queues one Slack direct message per run and conversation, carrying only the conversation title and a link; a failed send is retried once, then a note is added to the conversation, and a person without Slack set up or linked gets a note saying they were notified in Agnes only. In the worst case, a crash or an ambiguous Slack answer at the wrong moment delivers two direct messages for one post, never zero without a note. Refusals: `409 topic_closed`, `404 topic_not_found` (also for another person's topic), `409 topic_limit_reached`, `409 post_own_thread` (the thread the turn is answering), `409 post_requires_active_turn` (no turn of the session is executing: a finished or only queued turn cannot post), `429 post_rate_limited` (more than `agent_conversations.max_posts_per_run`, default 20, posts by one run or turn), `403 agent_access_revoked` / `chat_access_denied` when the person can no longer run the agent. `key` makes a retry safe: the same run and `key` with the same text and target returns the stored result (`replayed: true`) even if the topic was since renamed or closed, and the same `key` with different text or target is `409 operation_key_conflict`; a replay returns the stored response exactly as the first call answered it. Without `key` every call is a new post: nothing is deduplicated, so a retry that must be safe has to carry a `key`; the per-run post limit still bounds it. The message is stored as an agent post and shown to the agent at its next turn in that thread (at most 10 posts of 2000 characters each; delivery is at least once, not exactly once), and the person is told live through the notification socket.

Covered by the path list:

- /api/v1/agents/{agent_id}/threads
- /api/v1/agents/{agent_id}/topics
- /api/v1/agent-threads/{session_id}
- /api/v1/agent-threads/{session_id}/read
- /api/v1/agent-posts

### `/api/v1/chat-channels` — Chat Channels

A team keeps one conversation space with one shared agent. Behind the `chat_channels` switch (default off, and only effective with `agent_conversations` on; every channel route answers `404 {"code": "chat_channels_disabled"}` while it is off, and `501` on a DuckDB app-state instance). Every route needs a person's own credential with chat access: an agent token, a restricted session credential and a view-as session are refused. A caller who is not a member of a channel gets `404 channel_not_found` / `thread_not_found` / `turn_not_found`, whatever their role, admins included; admins manage channels through `/api/admin/chat-channels`, which never returns content; the admin session transcript tools do not show channel conversations.

`POST /api/v1/chat-channels` — `{name, description?, agent, scope?: [{type, id}]}` → `201` with the channel. `agent` is the slug or id of an agent the caller may run; `403 agent_not_allowed_in_channels` unless its owner allowed channels, `409 channel_agent_unavailable`. `scope` items are `data_package`, `table` or `collection`; they are expanded once into concrete tables and collections, which must all be reachable by the caller and by the agent (`422 member_lacks_scope`, `422 scope_item_not_in_agent_authority`, `422 scope_item_not_found`, `422 scope_too_large`) and may carry no row-level policy or per-document access (`422 scope_item_restricted`). An empty or omitted `scope` creates a channel whose agent uses no table or collection. The scope never changes afterwards. The caller becomes the owner.

`GET /api/v1/chat-channels` — `{source: "server", data: [channel]}` for the channels the caller belongs to; `include_archived` adds archived ones.

`GET /api/v1/chat-channels/rail` — `{source: "server", data: [{agent_id, agent_name, channels: [{id, name, unread, blocked, sealed, mentioned}]}]}`: the caller's channels grouped by the agent they share, for the navigation rail. `unread` counts the messages after the caller's read position in the open threads the caller can read right now, and is `0` while the channel is sealed or the caller lost part of its data; `blocked` means the agent is paused for everyone and `sealed` that the history is hidden. `mentioned` is true while a message that mentions the caller is after their read position in an open thread they can read. A channel the caller left or was removed from never appears. A new member's read position starts at each thread's last message, closed threads included, and a rejoin starts over.

`GET /api/v1/chat-channels/agent-options` — `{source, data: [{id, slug, name, description}]}`: the agents the caller may seat in a new channel (owned or shared with them, available, and allowed in channels by their owner). `GET /api/v1/chat-channels/agent-options/{agent_ref}/scope` — `{source, data_packages: [{id, name, table_count}], tables: [{id, name}], collections: [{id, name}]}`: what the caller may declare as the scope of a channel with that agent, limited to data both the caller and the agent reach and free of row-level policies and per-document access; a package is listed only when every table in it qualifies.

`GET /api/v1/chat-channels/{channel_id}` — one channel with its live `status`: `open`; `blocked` (a member no longer reaches part of the scope: the agent is paused for everyone and that member cannot read); `sealed` (a row-level policy or per-document access was added to a scope item: history is hidden from every member until the previous rule is restored); `agent_unavailable` (the agent was deleted, its owner is inactive or it stopped being allowed in channels); `archived`. Owners and managers also get `problems` (who lost what) and `sealed_items`; members get the status only. `viewer_user_id` names the caller, and `can_ask_agent` says whether the caller may @mention the agent right now, with the reason in `ask_agent_refusal` when not.

`PATCH /api/v1/chat-channels/{channel_id}` — `{name?, description?, archived?}` (owners and managers). `archived: true` is final: the channel becomes read-only and its running turn is cancelled; `archived: false` is `422 unarchive_not_supported`.

`DELETE /api/v1/chat-channels/{channel_id}` — erases the channel, its threads, messages, the agent's seats and turns (owners only).

`GET /api/v1/chat-channels/{channel_id}/members`, `POST` — `{email, role?}` adds one person (owners and managers; only owners add owners). The person must exist (`422 user_not_found`), hold chat access (`422 member_lacks_chat`) and reach every scope item now (`422 member_lacks_scope` names the items); `409 member_limit_reached` at `chat_channels.max_members`, `409 channel_sealed`, `409 channel_archived`.

`PATCH /api/v1/chat-channels/{channel_id}/members/{member_user_id}` — `{role}` (owners only); `409 last_owner` when no owner would remain. `DELETE` on the same path removes a member, or lets the caller leave: access ends at once, past messages stay attributed and a running turn started by that person is cancelled; owners and managers remove others, only owners remove owners.

`GET /api/v1/chat-channels/{channel_id}/scope` — the concrete tables and collections with the declared item each came from.

`GET /api/v1/chat-channels/{channel_id}/threads`, `POST` — `{title}` → `201` (any member); `409 thread_limit_reached` at `chat_channels.max_open_threads`. `GET /api/v1/chat-channel-threads/{thread_id}` returns the thread with its running turn, if any, and the caller's `read_seq` and `unread`; `PATCH` — `{title?, closed?}` renames, closes or reopens it (`409 turn_running` while the agent is answering).

`GET /api/v1/chat-channel-threads/{thread_id}/messages` — `?after_seq=&limit=` (1 to 200) → `{source, data, has_more, next_after_seq, last_seq, read_seq, thread_closed, turn}`; `turn` is the content-free state of the turn running in the thread (id, status, who started it), which is what a client polling with `after_seq` uses to show that the agent is working. A member reads a thread only while they reach every scope item and the channel is not sealed (`409 channel_scope_not_shared`, `409 channel_sealed`); this is checked on every read. Messages are `person`, `agent` (the agent's answers) or `system` (typed notes `turn_failed:<code>`, `turn_cancelled:<code>`, `answer_withheld:<code>` that carry no content).

`GET /api/v1/chat-channel-threads/{thread_id}/state` — `{source, last_seq, read_seq, thread_closed, turn}`: the content-free state of a thread for a client that polls, with `turn` the running turn's `{id, kind, status, actor_user_id}` or `null`. It checks the switch, the person credential and the caller's live membership on every call (`404 thread_not_found` for anyone who is not a member), and answers whether the caller may read the channel's data right now from a per-person cache of at most one minute (`409 channel_scope_not_shared`, `409 channel_sealed`), so a client reads `messages` only when `last_seq`, `turn` or `thread_closed` moved; `messages` always checks live.

`POST /api/v1/chat-channel-threads/{thread_id}/messages` — `{text, mention_agent?}` → `201 {message, turn}`. A message mentioning the channel's agent (`@<agent-slug>` in the text, or `mention_agent`) starts one turn when the poster is a member who may run the agent. `@<handle>` of another current member, being the local part of their email or the full email when two members share it, is a person mention: it is stored on the message and notifies that member once in their inbox with a link to the thread, never starts a turn, and an @ naming a non-member or the poster stays plain text. There is no queue and nothing is streamed: the answer is stored as a later `agent` message once it is finished and has been checked against the current members. The message is stored whatever happens to the turn; refusals carry it as `detail.message`: `409 channel_thread_busy`, `403 mention_requires_agent_access`, `403 agent_not_allowed_in_channels`, `409 channel_scope_not_shared`, `409 channel_sealed`, `409 channel_agent_unavailable`, `429 concurrency_cap`, `503 chat_disabled` (a process without agent runtime). `422 message_too_long` at `chat_channels.message_max_chars`; `409 thread_closed`.

`POST /api/v1/chat-channel-threads/{thread_id}/read` — `{seq}` → `{thread_id, read_seq, last_seq, unread}`. Records that the caller read the thread up to message `seq`; only a member who can read the thread may, the mark never moves backwards (an older `seq` leaves it where it is) and a `seq` beyond the thread's last message is `422 read_beyond_thread`. Posting a message moves the author's mark to it.

`GET /api/v1/chat-channel-turns/{turn_id}` — `{id, thread_id, channel_id, kind, status, actor_user_id, refusal_code, created_at, ended_at}` with `status` `running`, `done`, `failed`, `cancelled` or `refused`; never any content. `POST /api/v1/chat-channel-turns/{turn_id}/stop` stops a running turn (its actor, owners and managers); nothing it produced is published.

`PUT /api/v1/agents/{agent_slug}/allow-in-channels` — `{allowed}` (the agent's owner). Allowing permits use in shared context and on members' budgets; withdrawing cancels the agent's running channel turns at once and pauses every channel it sits in. `GET` on the same path returns `{agent_id, allowed, channel_count, channels}`: `channel_count` is every open channel the agent sits in and `channels` (`[{id, name}]`) only those the owner currently belongs to.

Admin: `GET /api/admin/chat-channels` lists every channel without content, `POST /api/admin/chat-channels/{channel_id}/archive` archives one and `DELETE /api/admin/chat-channels/{channel_id}` erases one (admins).

Covered by the path list:

- /api/v1/chat-channels
- /api/v1/chat-channels/rail
- /api/v1/chat-channels/agent-options
- /api/v1/chat-channels/agent-options/{agent_ref}/scope
- /api/v1/chat-channels/{channel_id}
- /api/v1/chat-channels/{channel_id}/members
- /api/v1/chat-channels/{channel_id}/members/{member_user_id}
- /api/v1/chat-channels/{channel_id}/scope
- /api/v1/chat-channels/{channel_id}/threads
- /api/v1/chat-channel-threads/{thread_id}
- /api/v1/chat-channel-threads/{thread_id}/messages
- /api/v1/chat-channel-threads/{thread_id}/state
- /api/v1/chat-channel-threads/{thread_id}/read
- /api/v1/chat-channel-turns/{turn_id}
- /api/v1/chat-channel-turns/{turn_id}/stop
- /api/v1/agents/{agent_slug}/allow-in-channels
- /api/admin/chat-channels
- /api/admin/chat-channels/{channel_id}
- /api/admin/chat-channels/{channel_id}/archive
### `/api/v1/agents/{agent_id}/instruction-revisions` — Instruction history

Every change to an agent's own instructions (the `system_prompt` the builder calls *Instructions*) records an Instruction Revision in the same transaction: an edit in the builder, through `PUT /api/v1/agents/{agent_id}` or the CLI, a new agent, a template preview, a Personal agent's built-in rules, and a restore. A save that leaves the text as it was records nothing. The first revision of each agent was copied from its text when the history began (`source: import`). Revisions are never deleted. Postgres only (`501 requires_postgres_backend` on a DuckDB app-state instance); recorded whether or not the `agent_instruction_history` switch is on, which opens these routes (`409 agent_instruction_history_disabled` while off). The agent's owner reads and restores. An admin reads any agent they reach and restores only the system agents they may manage (`403 agent_not_owned` otherwise). Anyone else, including a person the agent is shared with, gets `404 agent_not_found`.

Reads are audited as `agent.instructions.read`. Every route needs an interactive session or a full-surface personal access token; the default `surface='stack'` token is refused (`403`), as for `GET …/memories`, because a revision is free text.

`GET /api/v1/agents/{agent_id}/instruction-revisions` — `{source: "server", agent_id, instructions_follow, data: [{id, previous_revision_id, source, proposal_id, restored_from_id, created_by, created_by_name, created_at, chars, preview, current}], has_more, next_cursor}`, newest first. `source` is `manual`, `proposal`, `rollback` or `import`; `current` marks the version the agent follows. `instructions_follow` is `inline`, `artifact` or `git`: when the agent follows an Instruction Artifact or a template-repo file, these revisions are the inline text it falls back to, not what it follows. `limit` (default 50, max 200) and `cursor` (the `next_cursor` of the previous page) page it; `400 invalid_cursor` for a cursor that is not one of this agent's revisions.

`GET /api/v1/agents/{agent_id}/instruction-revisions/{revision_id}` — one revision with its full `text`; `404 revision_not_found`.

`POST /api/v1/agents/{agent_id}/instruction-revisions/{revision_id}/restore` — copies that revision's text into a new revision (`source: rollback`, `restored_from_id`) and makes it the agent's instructions from the next session it starts; a turn in progress keeps what it started with. Returns the new revision with its text. `409 revision_already_current` when the agent already follows that text, `409 source_owned` when its instructions are bound to a template-repo file, `409 instructions_follow_artifact` when it follows an Instruction Artifact (restore an earlier version of the artifact instead), and `409 restore_needs_review` on a shared agent when the restore would undo or bring back a change that came from a suggested change.

Covered by the path list:

- /api/v1/agents/{agent_id}/instruction-revisions
- /api/v1/agents/{agent_id}/instruction-revisions/{revision_id}
- /api/v1/agents/{agent_id}/instruction-revisions/{revision_id}/restore

### `/api/v1/agents/{agent_id}/standing-instructions` — Standing instructions

Lasting preferences a person gives an agent, kept per person and agent. Behind the `standing_instructions` switch (default off): every route below answers `409 {"code": "standing_instructions_disabled"}` while it is off, and `501` on a DuckDB app-state backend. The routes take the person's own credential (a signed-in session or a personal access token) and refuse every agent token, service token and sandbox credential (`403`). The path takes the agent's slug or id, resolved among the agents the caller can run (`404 agent_not_found` otherwise). Every route works on the caller's own instructions: another person's instruction id answers `404 instruction_not_found`, including to the agent's owner.

`GET /api/v1/agents/{agent_id}/standing-instructions` — `{source: "server", data: [{id, text, revision_id, source, shared, shared_outdated, created_at, updated_at}], shared_with_you: [{id, text}], limits: {max_count, max_chars, count, chars}, is_agent_owner}`. The caller's active instructions, oldest first. `shared_with_you` lists the owner's shared instructions when the caller is not the owner. For a personal artifact agent the person's live rules are copied in first (see below).

`POST /api/v1/agents/{agent_id}/standing-instructions` — `{text}` → `201` with one item. `422 instruction_empty` / `instruction_too_long` (1000 characters), `409 too_many_instructions` (`standing_instructions.max_count`, default 30) and `409 instructions_too_long` (`standing_instructions.max_chars`, default the personal agent rules limit). A person above a limit can still shorten and remove, never add.

`PATCH /api/v1/agents/{agent_id}/standing-instructions/{instruction_id}` — `{text}` → the item with a new `revision_id`; the earlier wording stays in its history.

`DELETE /api/v1/agents/{agent_id}/standing-instructions/{instruction_id}` — `200 {instruction_id, revision_id, text}`; `revision_id` is what undoes the removal.

`POST /api/v1/agents/{agent_id}/standing-instruction-revisions/{revision_id}/undo` — `200 {instruction_id, status, text}`. Reverts exactly that change: an addition is removed, an edit is reverted, a removal is restored. `409 undo_superseded` when a later change to the instruction exists (an undo never overwrites a later edit), `409 already_undone`, `404 revision_not_found` for a revision that is not the caller's.

`PUT /api/v1/agents/{agent_id}/standing-instructions/{instruction_id}/sharing` (the item is returned) and `DELETE` the same path (`204`) — share or stop sharing one of the agent owner's own instructions with everyone who uses the agent. Sharing pins the wording at that moment: a later edit is not shared until it is shared again (`shared_outdated`). `403 only_the_agent_owner_shares` for anyone else.

`POST /api/v1/standing-instruction-captures` — `{message_id?}` → `200 {status, changes: [{status, action, agent_id, instruction_id, revision_id, text, reason}]}`. The running agent's trigger for recording the instruction a person just gave, not a durable credential: it is authenticated by the session credential of a live agent session, and the person and agent come from that session. The server reads only the person's own message of the turn being answered, with a small model (`standing_instructions.model`) that sees that message and the person's current instructions and nothing else, and stores each instruction as the exact words of that message (`quote_not_in_message` otherwise; block quotes and fenced code in the message are never taken). `status` is `remembered`, `nothing_to_remember`, `already_captured` or `already_checked` (one extraction per turn). Refused with `403 capture_not_allowed_here` unless the turn is one the person types themselves in a web chat, a Slack direct message or a CLI chat: schedules, triggers, Run now, delegation, event wakes, API runs, shared chats, Slack threads and artifact companions are refused; `409 capture_requires_active_turn` when no turn is executing, `503 capture_unavailable` without a model. `message_id`, when given, must be the message the turn answers. A message that starts with `/remember <text>` or `/forget <number>` is recorded by the server without a model. The server records each chat change for the web chat to show inline with Undo and Edit: the user message rows of `GET /api/chat/sessions/{id}/messages` carry `standing_instruction_events: [{instruction_id, revision_id, action, text, undone, undoable}]`, and a `/remember` or `/forget` also streams a `{"type": "standing_instruction", "turn_id", "changes": [...]}` frame.

With the switch on, a personal artifact agent's rules are copied in once, by legacy rule id, on the first read after the switch is turned on and reconciled on every later read (rules edited while the switch was off follow; an instruction removed here is not brought back). `GET /api/me/personal-agent/rules` then lists the instructions, and the rule proposal, confirmation and rejection routes answer `409 rules_are_standing_instructions`.

Covered by the path list:

- /api/v1/agents/{agent_id}/standing-instructions
- /api/v1/agents/{agent_id}/standing-instructions/{instruction_id}
- /api/v1/agents/{agent_id}/standing-instructions/{instruction_id}/sharing
- /api/v1/agents/{agent_id}/standing-instruction-revisions/{revision_id}/undo
- /api/v1/standing-instruction-captures

### `/api/v1/sessions/{id}/artifacts` — sandbox artifact harvest + download (V1b Task 5)

The chat sandbox is a separate per-session environment (a container under the docker provider); files an agent writes under `/work/outputs` inside it are harvested into the object store + `agent_artifacts` registry at two points: when a one-shot `/responses` (or `/jobs`) turn completes, and when `DELETE /api/v1/sessions/{id}` tears the sandbox down. Harvest is best-effort — a store that isn't configured, a missing `outputs/` dir, or a single file's read/write failure are all logged and skipped, never surfaced as an error on the run/delete path they piggyback on. Filenames are agent-chosen (an injection surface) and are sanitized to a flat, CR/LF-free basename before use — both as the object-store key (`agent-artifacts/{session_id}/{safe_filename}`) and in the download response's `Content-Disposition` header. The one-shot `/responses`/`/jobs` harvest is bounded per call by `agent_api_artifact_max_bytes` (default 25 MiB per file) and `agent_api_artifact_max_files` (default 20 per harvest call); `DELETE /api/v1/sessions/{id}` and the multi-turn per-turn harvest instead share one PER-SESSION budget (`CHAT_ARTIFACT_MAX_BYTES` = 100 MiB, `CHAT_ARTIFACT_MAX_FILES` = 100, minus whatever the session has already stored) — so `agent_api_artifact_*` governs only the one-shot path. Auth on both routes is the same `require_session_principal` every `/api/v1/sessions/{id}/*` route uses (owner or an agent PAT bound to this exact session's agent; any mismatch is `404`, never `403`). The creator of a solo agent-less session (`agent_id` null) is accepted the same way, with the delete-time harvest attributed to that creator rather than to whoever is deleting the session or to an agent's owner; an agent PAT and a co-session still get the same `404`.

`GET /api/v1/sessions/{id}/artifacts` — `200 {data: [{id, filename, size_bytes, content_type, created_at}], has_more, next_cursor}` — one page of the artifacts harvested for this session, oldest first. `limit` (default 50, max 200) and `cursor` page it: `agent_api_artifact_max_files` bounds a single harvest, not a session, and an interactive session harvests every turn, so the listing is paged rather than unbounded. `next_cursor` is opaque — carry it back verbatim as `cursor`, never construct one; a cursor that cannot be decoded, or that names a row this session does not (or no longer) have, is `400 invalid_cursor` rather than a silent restart from the first page. Paging is a keyset over `(created_at, id)` pushed into the database query, so a request costs one page.

`GET /api/v1/sessions/{id}/artifacts/{artifact_id}` — `200` streams the artifact's bytes (default; authenticated via this endpoint's own auth, `content-type` + `content-disposition: attachment; filename="..."`; read from the object store a chunk at a time, so neither the server's event loop nor its memory is held for the length of the transfer), or with `?redirect=true` a `307` redirect to a short-TTL (≤120s) presigned object-store URL when the configured store supports presigning. The redirect path is opt-in only — the presigned URL is usable by anyone who obtains it (proxy log, browser history) for the TTL window with no further Agnes auth check, so the default streams through this endpoint instead. `404` for both an unknown artifact id and one belonging to a different session.

- /api/v1/sessions/{session_id}/artifacts
- /api/v1/sessions/{session_id}/artifacts/{artifact_id}

### `POST /api/v1/sessions/{id}/memories` — the "remember" tool (V1c Task 4)

In-sandbox write side of the per-agent memory notebook (`app/api/agent_memory.py`); the read side is the pre-spawn selection into `.claude/rules/agent_memory.md` (`app.chat.session_memory`). `{content: str (required), scope?: "personal" | "organization"}` → `201 {id, status}`; `scope` omitted or `personal` saves the note for the owner, `organization` records the fact as an unconfirmed signal for a reviewer (`status` is `queued_for_review`) and answers `501 {"code": "organization_scope_unavailable"}` before anything is written while corporate memory or session analysis is off or the backend is DuckDB, `400 {"code": "invalid_organization_note"}` for an `observed` or replacing note, and `429 {"code": "memory_rate_limited"}` past the hourly per-user cap; any other scope value is `400 {"code": "invalid_scope"}`. The body carries no provenance. A note that replaces one from the person's Personal Knowledge Repository keeps that provenance, so it is written only into the person's own scope (`422 {"code": "repository_derived_note"}` anywhere else), and a note whose source is private never leaves it (`422 {"code": "private_source_note"}`).

The note records the authenticated caller as `written_by_user_id`. `replaces` names an active note of the same agent that the caller may replace — any note for the agent's owner, only a note they wrote for anyone else — or the write is `404 {"code": "replaced_memory_not_found"}`.

Behavior is governed by the CALLING agent's `memory_write_mode`:

- `off` — `403 {"code": "memory_writes_disabled"}`. The remember tool is also simply not advertised in the agent's context skill when its mode is `off` (`app.chat.agent_profile._context_skill`), but the endpoint enforces this regardless of what the agent was told.
- `propose` — creates the row `status: "pending"` → `201 {"status": "pending"}`. Excluded from `list_active` (and therefore from what gets materialized into future spawns) until the owner approves it.
- `auto` — creates the row `status: "active"` (with `activated_at` stamped) → `201 {"status": "active"}`, immediately eligible for materialization into future spawns.

Guards, enforced in every mode: empty/whitespace-only `content` → `422` — this one is a Pydantic field validator on the request body, which FastAPI validates while resolving the request, before the handler body (and therefore the C2 session-mismatch check and the mode check) ever runs, so it fires even for an `off` agent or a mismatched session. The rest run in the handler body, after the mode check, so an `off` agent with valid content always gets `memory_writes_disabled` rather than a guard-specific status: `len(content) > agent_memory_max_chars` (default 2000) → `413 {"code": "memory_too_large"}`; `agent_memory_writes_per_hour` (default 20) rolling writes in the last hour → `429 {"code": "memory_rate_limited"}`; `agent_memory_max_pending` (default 100) total pending rows for the agent → `429 {"code": "memory_pending_full"}` — a cap independent of the hourly rate limit, since nothing else shrinks the pending backlog except the owner's own review. (Reaping/ignoring stale pending rows past `agent_memory_pending_ttl_days`, default 30, when counting toward this cap is a config knob landed for a future reaper — not enforced yet.)

**Auth binds to the CALLING session, never the path `{id}`.** The in-sandbox agent reaches this route through the secret broker (`app/api/broker.py`), which authenticates as the sandbox's real owner and mints a JWT carrying `chat_session_id` for the session the ticket was minted for. Because the broker replays whatever path the sandboxed agent describes, a prompt-injected agent could otherwise target a DIFFERENT session belonging to the SAME owner but a DIFFERENT agent (with a different, possibly `off`, `memory_write_mode`) — `require_session_principal`'s ownership check alone would allow it, since both sessions share an owner. So whenever a broker-minted `chat_session_id` claim is present, it must equal the path `{id}` or the request is `403 {"code": "session_mismatch"}`, regardless of ownership. An interactive owner session token or an agent PAT (neither goes through the broker) carries no such claim, so the path `{id}` — already ownership/PAT-verified by `require_session_principal` — is trusted as-is.

- /api/v1/sessions/{session_id}/memories

### `/api/me/memory/notes` — Memory Notes written from outside a chat

The caller's own notebook, the one their conversations use (their default agent's), reachable from a laptop: a Claude Code or Codex session asks "shall I remember this in Agnes?" and writes the note once the person says yes (`app/api/me_memory.py`). Every route takes an interactive session or a user PAT, **including the stack-surface PAT `agnes auth login` stores** (`require_session_or_user_pat(allow_stack_surface=True)`); an agent PAT, a restricted principal, a chat-sandbox token (`scope=chat`) and an MCP connector token (`scope=mcp-oauth`) are refused, the last two with `403 {"code": "sandbox_credential_not_allowed"}`, so a prompt-injected sandbox cannot write a note the person never confirmed. While user memory is not available on the instance (`features.chat_user_memory` off, agent profiles off, or the DuckDB app-state backend) every route is `404 {"code": "memory_unavailable"}`; a caller without the chat grant gets `403 {"code": "chat_not_granted"}`. An admin viewing as the person gets `403 view_as_not_allowed` on every route: the notes are the person's alone.

`GET /api/me/memory/notes?status=` — `200 {data: [<memory row, the shape of GET /api/v1/agents/{agent_id}/memories plus client and client_session_id>], has_more: false, next_cursor: null}`. A person who never had a notebook gets an empty list.

`POST /api/me/memory/notes` — `{content: str (required), scope?: "personal" | "organization" (default personal), origin?: "stated" | "observed", reason?: str, replaces?: str, client?: "claude_code" | "codex", client_session_id?: str}` → `201 {id, status, scope, agent_id, replaces, flags, client, client_session_id, signal_id}`. The write goes through `write_memory`, so the size cap, the hourly and pending caps, the replacement rules and the `agent.memory.write` audit row are the chat's; the notebook is created on first touch. The person confirmed the note in their terminal, so there is no line: a `personal` note is written and approved in one call (`status: "active"`, applies from the next conversation; a replaced note retires with it), and an `organization` fact is written as a pending note and suggested at once (`status: "suggested"`, `signal_id` names the reviewer's signal) — `501 organization_scope_unavailable` before anything is written while corporate memory or session analysis is off. `client` and `client_session_id` record the laptop session the note came from (the id `agnes push` and telemetry know); both or neither, `400 invalid_client` / `400 invalid_client_session_id` otherwise, and `403 client_session_not_yours` when telemetry already attributes that session to another account. `403 memory_writes_disabled` for a `personal` note while the person's memory is off; an `organization` fact can still be suggested.

`DELETE /api/me/memory/notes/{memory_id}` — `204`: the note moves to Removed (archived); Restore on the notes page brings it back. `404 memory_not_found` for a note outside the caller's notebook, `409 memory_suggested` for one already suggested for everyone.

CLI: `agnes memory notes list|add|suggest|remove`; `add` and `suggest` record the session they run in (`CLAUDE_CODE_SESSION_ID` / `CODEX_THREAD_ID`, else the workspace's newest transcript, or `--session <id> --client claude-code|codex`). MCP: the hosted `remember` tool accepts a user PAT too and takes the same `client` / `client_session_id`; it never lists, edits or removes notes, so `DELETE` is CLI-only by design.

- /api/me/memory/notes
- /api/me/memory/notes/{memory_id}

### `GET /api/me/conversations/search` — Past Conversation Search

Keyword search over the asking person's own earlier plain web chats, for the assistant to use when their Memory Notes do not answer a question about an earlier chat (`app/api/me_conversations.py`). Reads the conversations Agnes already keeps (`chat_sessions` + `chat_messages`); no index or copy of the text is stored, and nothing is kept longer than the conversation itself.

`GET /api/me/conversations/search?q=&k=` — `q` (1–2,000 characters, required), `k` (1–25, default 8) → `200 {source: "server", scope: "your_web_chats", query, results: [{conversation_id, conversation_title, message_id, role: "user" | "assistant", created_at, text, truncated, score}], searched_conversations, searched_turns, hint}`. Results are single turns ranked by BM25 over whole words, best first; a turn longer than 1,500 characters is cut to its start with `truncated: true`. `hint` is set when nothing matched.

Scope is the asking person, and the call must come from where only that person reads the answer.

- **Credential.** `require_session_or_user_pat(allow_stack_surface=True)`: an interactive session, the chat runtime's session-bound token (including the engine's `mcp-oauth` token that carries a `chat_session_id`) or the person's own PAT; never a restricted `SessionPrincipal`/`AgentPrincipal`, an agent PAT, a service or Storage API token. An MCP connector token (`is_mcp_connector_credential`: `mcp-oauth` with no `chat_session_id`) is refused, and a call that names no conversation must carry a person token payload (`is_person_token_payload`), so a headless-editor or Cowork PAT scope is refused too.
- **Person.** `resolve_passthrough_human` (view-as and service accounts refused).
- **Calling conversation.** `assert_session_reads_as_person` refuses every refused origin (shared, channel, Slack thread, routed Slack, webhook, agent PAT, unknown). The route also requires a `web` conversation of the same person (emails compared case-insensitively) with origin `session`, so a Slack DM, a scheduled run and an agent-API run are refused, and personal memory's audience rule `user_memory.session_agent_in_scope`: the person's own default agent, not a co-session, not a builder profile. A missing conversation fails closed.

Every one of these refusals is `403 {"code": "not_a_person"}`. A person without the chat grant gets `403 {"code": "chat_not_granted"}`, and a call from a conversation started without memory `403 {"code": "memory_off_for_session"}`. The `past_conversations_search` tool is listed only for a caller that passes the same rule (`user_memory.caller_may_search_conversations`).

Searched: the person's own `surface = 'web'` conversations with origin `session` (or none recorded) that are not co-sessions, with no agent or with their own default agent, holding user turns they typed and the assistant's turns. Never a conversation started without memory, an ephemeral or archived one, a channel thread, a builder conversation (`profile` set), the conversation the call comes from, or one with `private_since` set, unless the calling conversation is itself private to the same person. Only the most recent 5,000 turns are searched and only their first 20,000 characters; at most 32 distinct query words are used; Postgres full text picks at most 400 candidates (ordered by the summed IDF of the words they match, then newest first) and BM25 ranks those, so with very common words an older strong match can be missed.

The search follows the person's memory settings: `404 {"code": "memory_unavailable"}` while personal memory is not available on the instance (`features.chat_user_memory` off or agent profiles off), and `403 {"code": "memory_off_for_user"}` when the person chose **Don't remember**. On the DuckDB app-state backend personal memory is never available, so the route answers `404 memory_unavailable`. Audited as `chat.past_conversations.search` (the query text is not recorded).

CLI: `agnes memory search-conversations <query> [--limit N] [--json]`. MCP: `past_conversations_search`.

- /api/me/conversations/search

### `POST /api/v1/agents/{slug}/delegate` — @delegation between shared agents (Track C7 MVP)

Server-side handoff: a live, user-driven agent turn (agent A) hands ONE sub-request off to another agent the CALLER may run (agent B, named by `{slug}`), mid-turn, and gets B's answer back into A's turn. `{input: message: str (required)}` → `200 {status: "ok"|"denied"|"degraded", reason: str | null, agent_slug, answer: str | null, message: str | null}` — a denial or degrade is a normal `200` body, never an HTTP error: the caller (agent A's own in-process delegation tool) is expected to read `status`/`reason` and continue the turn on its own judgment.

Same auth binding as `/api/v1/sessions/{id}/memories` above: reached exclusively through the secret broker under A's OWN session-scoped ticket (never a client-supplied session id) — `require_delegating_session` resolves the caller's identity from whatever the broker's JWT minting produced (an `AgentPrincipal` for a restricted/shared agent, or a plain user dict with a stashed `chat_session_id` claim for the "passthrough" optimization on an unrestricted agent run by its own owner), never from a client-shaped field.

`{slug}` is resolved exactly like `require_agent_runtime_principal` resolves a runtime target (`agents_repo().get_runnable_by_slug`) — the CALLER's own runnable set (owned, or reachable via a `ResourceType.AGENT` grant), never A's owner's. THE SECURITY INVARIANT: B is spawned as a fresh CHILD session via `ChatManager.create_session(user_email=<the ORIGINAL caller>, agent_id=B)` — never A's owner, never B's owner — so B's row-level access policies (`src/access_policy.py`) bind to the caller, never a wider identity. Depth-1 only (a session spawned as a delegate target cannot itself delegate, `reason: "depth_exceeded"`) and one delegation per turn (`reason: "already_delegated_this_turn"`). An RBAC denial (`reason: "agent_not_runnable"`), an exhausted monthly budget on B (`status: "degraded"`, `reason: "budget_exhausted"`), the per-user concurrency cap (`reason: "concurrency_cap"`), or B simply not answering in time (`reason: "timeout"`) all degrade the result — none of them raise an HTTP error or crash A's turn.

Sandbox-internal RPC (standing exemption from the triple-surface CLI/MCP ratchet — see `app/api/agent_delegation.py`'s module docstring): its only real caller is agent A's own in-process delegation tool (`app/chat/runner.py`'s `_delegation_mcp_server`), not something an analyst calls directly from a terminal.

- /api/v1/agents/{slug}/delegate

### `/api/v1/agents/{slug}/webhooks` — outbound agent webhooks (V1b Task 6)

SSRF-hardened, HMAC-signed outbound notifications: register an HTTPS URL to be POSTed a small notification whenever a background `agent_response` job (see `/api/v1/agents/{slug}/responses` above) reaches `job.completed` or `job.failed`. Owner-scoped standing config — every route requires an interactive session token (`require_session_token` rejects both plain PATs and agent PATs, same posture as `/api/v1/agents/{id}/tokens`).

**SSRF guard.** `POST` validates the URL at create time (`app.chat.webhook_delivery.validate_and_resolve`): scheme must be `https`, and every IP the host resolves to must be public — any address that is private/loopback/link-local/reserved/multicast/the cloud metadata endpoint (`169.254.169.254`)/IPv6 ULA is denied with `400 {"code": "webhook_url_forbidden"}`. This is a courtesy check, not the actual guard: the SAME resolve-and-pin check re-runs on every delivery attempt (not just a re-validate — the connection goes to the freshly resolved IP directly, never the hostname), which is what actually closes the DNS-rebinding TOCTOU window between registration and send.

**Delivery payload is a notification, not the answer.** The POST body is exactly `{event, job_id, agent_slug, status, ts}` — never the agent's answer, prompt, or any other job data. A receiver that wants the actual result fetches it afterward via `GET /api/v1/jobs/{job_id}` (owner/agent-PAT authenticated). Every delivery carries an `x-agnes-signature: sha256=<hex hmac>` header (HMAC-SHA256 over the raw JSON body, keyed by the webhook's own secret) so the receiver can verify authenticity.

`GET /api/v1/agents/{slug}/webhooks` — `200 {data: [{id, agent_id, url, events, active, consecutive_failures, created_at}], has_more, next_cursor}`. The signing `secret` is never included here.

`POST /api/v1/agents/{slug}/webhooks` — `{url: str (required, https), events?: ["job.completed", "job.failed"] (default both)}` → `201 {id, agent_id, url, events, active, consecutive_failures, created_at, secret}`. `secret` (a 64-hex-char HMAC key) is returned exactly once, at creation — like an agent PAT, it cannot be retrieved again.

`DELETE /api/v1/agents/{slug}/webhooks/{webhook_id}` — `204`. `404` for an unknown id or one belonging to a different agent/owner.

A webhook is auto-disabled (`active: false`) after `agent_api_webhook_max_failures` (default 5, `instance.yaml`'s `chat:` block) consecutive delivery failures — a dead or hostile endpoint stops being retried forever rather than accumulating unbounded `webhook-deliver` job attempts.

CLI: `agnes agent webhooks list|add|delete <slug> ...` (`add` takes `--url` and repeatable `--event`, and prints the signing secret exactly once, like `agnes agent token`). No MCP tool by design — see `tests/test_documentation_api_triple_surface.py`'s `_AGENT_WEBHOOKS_REASON`.

- /api/v1/agents/{slug}/webhooks
- /api/v1/agents/{slug}/webhooks/{webhook_id}

### `/api/v1/agents/{slug}/schedules` and `/api/v1/agents/run-due` — scheduled agent runs

Design doc: `docs/superpowers/specs/2026-08-17-agent-schedules-design.md`. A schedule is a run-type label (`name`, unique per agent, ≤20 per agent) + a cadence in the product's shared schedule grammar (`every Nm`/`every Nh`, `daily HH:MM[,HH:MM]`, or `cron <5-field expr>`; the daily and cron times are in the schedule's `timezone`, UTC when it has none). An agent schedule needs a real cadence: `on_change`, `manual` and `every 0m`/`every 0h` answer `400 invalid_schedule` + the `prompt` sent to the agent on each fire. Owner-scoped standing config — every CRUD route requires an interactive session token (`require_session_token` rejects both plain and agent PATs, same posture as `/api/v1/agents/{slug}/webhooks`): an agent must not be able to grant itself new unattended runs through its own tool call.

`GET /api/v1/agents/{slug}/schedules` — `200 {data: [{id, agent_id, name, schedule, timezone, prompt, enabled, response_format, last_run_at, last_status, last_job_id, created_at, updated_at}], has_more, next_cursor}`.

`POST /api/v1/agents/{slug}/schedules` — `{name: str, schedule: str, prompt: str, enabled?: bool = true, response_format?: object, timezone?: str}` → `201` (the created row). `timezone` is an IANA zone name such as `Europe/Prague`; omitted or `null` keeps the times in UTC, an unknown name is `400 {"code": "invalid_timezone"}`. A daily or cron time that does not exist on a daylight-saving day fires at the first valid minute after the gap, an ambiguous one fires at its first occurrence, and `every Nm`/`every Nh` is elapsed time and ignores the zone. `400 {"code": "invalid_name"}` (must be 1–64 characters of plain text after trimming — what a person calls it, e.g. `Morning briefing` — with no line breaks, other control characters or invisible formatting characters anywhere in it, a leading or trailing line break included; every older slug-style name stays valid), `400 {"code": "invalid_schedule"}` (names the accepted grammar, including the literal `cron ` prefix footgun), `400 {"code": "invalid_prompt"}` (empty/whitespace-only), `400 {"code": "schedule_limit"}` (agent already has 20 schedules), `400 {"code": "invalid_response_format"}` (`response_format.type` is not `json_schema`, its `schema` is not a valid JSON Schema object, it uses a reference keyword (`$ref`, `$dynamicRef`, `$recursiveRef`), it uses `pattern` / `patternProperties`, it declares JSON Schema draft 3 anywhere in it, or it is larger than 20,000 characters serialised), `409 {"code": "schedule_name_taken"}` (name already in use for this agent — names are scoped per agent, not global), or `501 {"error": "requires_postgres_backend", "feature": "agent_schedules.response_format"}` (a non-null `response_format` on a DuckDB-backed instance; nothing is created; a non-null `timezone` answers the same with `"feature": "agent_schedules.timezone"`).

`GET /api/v1/agents/{slug}/schedules` answers `{data, has_more, next_cursor, runs_available}` — `runs_available` is false on a deployment that records no runs (DuckDB app-state), where Run now would always answer 501 — and its rows also carry `last_run` (the newest run, the same narrowed shape `GET /api/v1/agent-schedules` rows carry), `attention_count` and `run_count` — taken from the same assembly as that owner-wide listing, so the builder and the Schedules tab cannot report a schedule differently. `last_run` is null and the counts 0 on an instance that cannot record runs.

Every schedule row, on the per-agent routes and on `GET /api/v1/agent-schedules`, also carries `timezone` and `schedule_label`: the cadence the way a person says it (`Every hour`, `Weekdays at 06:00 UTC`, `Weekdays at 09:00 Europe/Prague`, `Monthly on the 1st at 09:00 UTC`), from `src.scheduler.describe_schedule`. Display only — the `schedule` expression stays what is stored, evaluated and edited — and anything without a plainer wording (a stepped or ranged cron field, `every 0m`) comes back as the expression itself rather than a guess.

`PATCH /api/v1/agents/{slug}/schedules/{schedule_id}` — any subset of `{name, schedule, prompt, enabled, response_format, timezone}` → `200` (the updated row; `response_format: null` clears it; `timezone: null` goes back to UTC and omitting `timezone` keeps it). Same validation as `POST`; renaming to a taken name (or your own current name) follows the same `schedule_name_taken`/no-op-success rule as any other unique-per-scope rename. `404 {"code": "schedule_not_found"}` for an unknown id or one belonging to a different agent/owner. A non-null `response_format` on a DuckDB-backed instance is the same typed `501` as on `POST`, and a refused `PATCH` changes nothing. A change to `schedule` (the cadence) or to `timezone` re-anchors `last_run_at` at now, so the next run is the new cadence's next tick — never a catch-up run fired because the old anchor made a slot look missed (the rule a new schedule already follows). Re-sending the same cadence, or changing only other fields, leaves the anchor alone. The schedule keeps its id, so its run history stays attached.

**`response_format`** (optional on `POST`/`PATCH`) is a structured-output request, the same `{"type": "json_schema", "schema": {...}}` object `POST /api/v1/agents/{slug}/responses` accepts. It is checked when it is saved — a `type` other than `json_schema`, a `schema` that is not itself a valid JSON Schema object, any reference keyword (`$ref`, `$dynamicRef`, `$recursiveRef` — inline the definition instead), `pattern` / `patternProperties` (a regex applied to the model's answer on every tick cannot be proven linear-time, and a pathological one would spend the tick's turn on a timed-out verdict), a schema that declares JSON Schema draft 3 anywhere in it (its `extends`, `disallow` and `type` hold subschemas the check does not read), or a schema over 20,000 characters serialised is `400 invalid_response_format` — because a schedule fires unattended and a format that can never validate would spend a turn on every tick. `run-due` appends a JSON-schema directive to the prompt the agent receives (the run row keeps the authored `prompt`, not the directive). Unlike the direct call's, which asks for the JSON alone, it asks the agent to write its answer as it normally would and to end it with the JSON in a ```json fenced block: a person reads that conversation afterwards, and a JSON-only answer reads as markdown escaped inside a string. The worker validates the JSON the answer carries, looked for in this order: (1) the whole answer; (2) the value that ends the answer — a value that opens a line (or, for a scalar, is the last line) and runs to the end, optionally closed by its fence, so the sentence a tool-using turn writes before its first tool call does not matter (the answer is all the text the turn wrote); the outermost such value wins, a value at the end wins over a fenced block before it, and a fenced block holds nothing but its value — a second value, a comment or any other text before it in the block makes the answer invalid; a bare OBJECT with real text after it is invalid the same way (a bare array or a scalar is not — a footnote such as `[1] see the linked review` or a numbered list item such as `1. **next**` can look like the start of one by coincidence, the way `{TODO}` can look like the start of an object, below); (3) otherwise the value in the last fenced block whose info string starts with `json` (`jsonc`, `json5`) or is empty, which may be followed by prose and must hold exactly one JSON value (an empty block holds none, so it makes the answer invalid; only a stray fence line — a bare fence that opens a block that never closes and holds nothing — is skipped). Fences are read the way markdown reads them: three backticks opening a line with no backtick after them, closed by a bare fence — a ``` that does not open its own line (in the middle of a line, or with no matching opener anywhere) closes nothing and is just more text, so a ``` inside one of a value's strings never ends it, and a value written on the fence line (```json {...} ```) is inline code, not a fenced block; `~~~` fences, longer fences and indented code blocks are not recognised. A fenced block in another language (a quoted shell snippet) is not read at all: JSON in it is never the outcome, and an unfinished JSON-looking line at its end says nothing about the outcome — unless a stray, never-closed fence made it swallow a json block, in which case what is inside is judged like anything else (the swallowed block is a block of its own, and starts at its own fence line). An answer is invalid, and no earlier block — a quoted example, say — is used in its place, when it ends inside a value that was never finished (cut off, even after a complete child, wherever the value opened; one that opened mid-line is recognised by its structure being open and waiting for a value where the outcome starts), when it ends with a value that is not valid JSON, when the last JSON-looking value in it is malformed, when the last OBJECT that did decode cleanly is followed by real text that is not just its own block's closing fence, when a trailing NUMBER ends in a bare `.`/`e`/`E` (with an optional sign) and nothing else — that can never be a complete number on its own, unlike an ordinary trailing scalar — when a string that was genuinely being read (a value that opened with a quote) hits something that does not belong in one — a raw control character such as a literal newline, or a broken escape — with text still left after it (an answer that simply ends there is cut off instead, above), when a value that opened its own line — nothing else on it, the shape a deliberate, one-key-or-element-per-line JSON attempt has and a bracket used in prose does not — breaks on content that does not belong where a value goes, wherever in the rest of the answer that break falls (unlike one merely missing, or carrying an extra, delimiter, which still lets a later value win, above; a value packed onto one line together with whatever is wrong in it keeps the same tolerance a bracket in prose already has, however far its own text got before failing), or when scanning for the trailing value runs out of its bounded budget before reaching the end of the answer (a budget cutoff is unresolved, not "nothing there" — an earlier block is not used in its place for this either). Text after a bare array or scalar (an object is different, above), a value that starts in the middle of a sentence or line (it is not read at all, so it neither is taken nor blocks a fenced block before it), a bracket in prose that is not a JSON structure (`Progress [1 of 3`), and a value nested deeper than 100 levels do not count. An answer whose only JSON is a quoted block with nothing after it does have that block taken. A run that completes with an answer (`succeeded`, or `needs_attention`) stores the validated JSON as its `outcome` (`GET /api/v1/agents/{slug}/runs/{run_id}`, MCP `agent_run_get`), where a LATER run can read it back through `agent_runs` / `agent_run_get`; a run whose answer carries no valid JSON, or JSON that does not match the schema, fails `schema_validation_failed` and records no outcome, and one whose answer could not be checked because the evaluator itself failed fails `evaluator_unavailable` (no outcome either; the turn is not re-run). Nothing injects the previous outcome into the next run's prompt — the schedule's `prompt` has to tell the agent to look. Answering the JSON value `null` records no outcome either (`outcome` is `null` whether or not a schema was requested). An outcome is any JSON value, a string included; `NaN` / `Infinity` (and a number that overflows to one, such as `1e999`) are not JSON, and an answer nested more than 100 levels deep cannot be stored or serialised, so each makes the answer invalid. An outcome the database cannot store (a string containing a NUL character, say) never keeps a finished run open: the run closes without it. Postgres app-state only: a DuckDB-backed instance refuses a non-null `response_format` (typed `501`, above), and its reads report `response_format: null`.

`DELETE /api/v1/agents/{slug}/schedules/{schedule_id}` — `204`.

`POST /api/v1/agents/{slug}/schedules/{schedule_id}/runs` — Run now (creates one run of the schedule): `202 {run_id, job_id}`. Enqueues the same job the sweep would (the schedule's own prompt and `response_format`, job metadata `manual: true`) and records a run with `triggered_by_user_id` set to the caller. It never touches the cadence — no claim, no `last_run_at`/`last_status`/`last_job_id` write — so the next scheduled run happens when it would have. It works on a disabled schedule and on a draft agent: a person is testing it while they watch, and the draft rule exists to stop unattended runs. A failure of such a run does not count towards `/api/v1/agent-runs/attention` or the badge (the attention predicate leaves out schedule runs a person started); its success still clears the schedule's earlier failures, like any success. `409 {"code": "run_in_progress", "run_id"}` while the schedule's newest run is still queued or running; `503 {"code": "enqueue_failed"}` when the job could not be queued. Owner only (`404` otherwise), interactive session only, typed `501` on the DuckDB backend. Audited as `agent_schedule.run_now`. Two presses (or two tabs) while its job is queued or running land on that one job — the jobs table de-duplicates the schedule's Run-now key in the insert itself — and the second answers `409 run_in_progress`; once that job finishes, Run now is available again. CLI: `agnes agent schedule run <slug> <name>`.

`POST /api/v1/agents/run-due` — the admin/scheduler-driven sweep, gated like every other scheduler-driven sweep (`require_admin`; the scheduler's shared-secret token resolves to a synthetic Admin-group user). Walks every `enabled=TRUE` row across every owner, skips rows whose agent no longer exists or was soft-deleted, evaluates due-ness with the same `is_table_due` catch-up semantics as every other schedule in the product, atomically claims each due row (optimistic — a concurrent sweep tick that already won the claim is silently skipped, not an error), and enqueues the existing `agent_response` background job kind directly with the agent OWNER's identity (`mode: "fresh"`, `owner_user_id`, `owner_email`, `agent_id`, `prompt`, plus the schedule's `response_format` when it has one, in which case the prompt ends with the schema directive) — never impersonated through the public `/responses` endpoint, since the scheduler owns no agents of its own. Enqueue is deduplicated per-minute via `idempotency_key = "agent-schedule:<schedule_id>:<floor(unix_now/60)>"`. Records `last_run_at`/`last_status` (`enqueued` or `failed_enqueue`)/`last_job_id` on the schedule row — terminal job outcomes live on the job (`GET /api/v1/jobs/{id}`) + the agent's existing `job.completed`/`job.failed` webhooks, not here. Per-row failures are logged and skipped; they never abort the sweep. Scheduler row: `agents:run-due` in `services/scheduler/__main__.py`, `every 1m`, gated on `SCHEDULER_AGENT_SCHEDULES` (default on).

CLI: `agnes agent schedule list|add|edit|run|remove|enable|disable <slug> ...` (`add` takes `--name`/`--schedule`/`--timezone`/`--prompt`/`--disabled`; `edit` takes the schedule `name` plus any of `--name`/`--schedule`/`--timezone`/`--clear-timezone`/`--prompt` and sends only those; `remove`/`enable`/`disable` take the schedule `name`, resolved to an id via one `list` round trip). `list` takes the slug OPTIONALLY — omitted, it answers across every agent you own via `/api/v1/agent-schedules` below, per the command-UX standard's "default scope = everywhere". The per-agent CRUD routes have no MCP tool by design, same reasoning as `_AGENT_WEBHOOKS_REASON` — see `tests/test_documentation_api_triple_surface.py`'s `_AGENT_SCHEDULES_REASON`. `run-due` has no CLI/MCP analogue — it is a scheduler-internal sweep trigger, mirroring `/api/scripts/run-due`.

- /api/v1/agents/{slug}/schedules
- /api/v1/agents/{slug}/schedules/{schedule_id}
- /api/v1/agents/{slug}/schedules/{schedule_id}/runs
- /api/v1/agents/run-due

### `/api/v1/agent-schedule-proposals` and `/api/v1/schedule-proposals/{proposal_id}` — schedules an agent proposes

Decision record: `docs/adr/0014-agent-proposed-schedules.md`. An agent cannot create a schedule; it can record a proposal, and only the owner's browser confirmation turns it into one.

`POST /api/v1/agent-schedule-proposals` — `{name: str, schedule: str, prompt: str, timezone?: str}` → `201 {id, agent_id, agent_name, agent_slug, name, schedule, schedule_label, timezone, prompt, status: "pending", schedule_id, created_at, expires_at, decided_at, next_runs, confirm_url}`. Called by the `agent_schedule_propose` tool with the credential of a live chat session; the agent and the owner come from the session, never from the body. Admitted only for the agent's owner in an open turn of their own web chat (`403 not_your_agent`; `403 human_turn_required` for a scheduled, triggered, delegated, API, Slack, Teams or channel run, an MCP connector token without a chat session included); `409 agent_is_draft` / `agent_paused` / `default_agent`; `429 too_many_pending_proposals` (5 pending per agent and owner). The terms are validated by the same rules as `POST /api/v1/agents/{slug}/schedules`, so the same `400 invalid_name` / `invalid_schedule` / `invalid_prompt` / `invalid_timezone` answers apply. `timezone` is the one given, else the owner's own time zone, else the instance default (`personal_agent.default_timezone`), and is frozen into the proposal (`503 timezone_lookup_failed` when the owner's cannot be read). The proposal expires after 24 hours. Typed `501` on the DuckDB backend. Audited as `agent_schedule_proposals.create`.

`GET /api/v1/schedule-proposals/{proposal_id}` — `200` the proposal in the shape above; `status` is `pending`, `created`, `declined` or `expired`, `next_runs` holds the next three run times (UTC ISO timestamps) while pending. Owner only (`404 proposal_not_found` for anyone else); a person's session or own token, never a chat-session credential.

`POST /api/v1/schedule-proposals/{proposal_id}/confirm` — `200 {proposal, schedule, created}`: creates the schedule from the frozen terms, running unattended as the owner. Needs an interactive browser session: a chat-sandbox credential, a personal access token and an MCP connector token are all refused (`403`). Confirming a proposal already confirmed returns the same schedule with `created: false` and never creates another (`schedule` is `null` if it was deleted since). `409 proposal_expired` / `proposal_declined` / `schedule_name_taken` / `agent_is_draft` / `agent_paused`, `400 schedule_limit` (the 20-schedule cap is checked under the same per-agent lock as `POST /api/v1/agents/{slug}/schedules`). Audited as `agent_schedules.create` with `client_kind` `agent`, `created_via: agent_proposal` and `confirmed_by_user_id`.

`POST /api/v1/schedule-proposals/{proposal_id}/decline` — `200` the proposal with `status: "declined"`; same credential rules as confirm. Declining twice is harmless; `409 proposal_already_created` once the schedule exists. Audited as `agent_schedule_proposals.decline`.

No CLI command: the owner confirms on the page at `/agents/schedule-proposals/{proposal_id}`.

- /api/v1/agent-schedule-proposals
- /api/v1/schedule-proposals/{proposal_id}
- /api/v1/schedule-proposals/{proposal_id}/confirm
- /api/v1/schedule-proposals/{proposal_id}/decline

### `/api/v1/agents/index` — the agents page list

`GET /api/v1/agents/index` — `200 {agents: [...], attention_total, chat_enabled, can_chat, is_admin}`: every agent the caller owns or has been shared, shaped for the agents page. Each row carries its ownership and sharing, `attention` (schedules waiting on the owner), `failed` (a schedule's newest run failed and the owner hasn't marked it handled), `running`, `stuck` (a schedule's newest run has been active longer than the shared stuck threshold). `attention`, `failed`, `running` and `stuck` describe the caller's own schedules only: for an agent shared with the caller they are never set, so a recipient never sees the owner's schedule or run status. `counts.schedules` is the caller's own schedule count for their agents and, for an agent shared with them, the number of the owner's enabled schedules, so a recipient can tell it runs on a schedule. The per-agent reads stay on `/api/v1/agents`.

- /api/v1/agents/index

### `/api/v1/agents/avatar-looks` and `/api/v1/agents/{agent_id}/avatar` — agent avatars

Behind the `agent_glass_avatars` rollout switch: while it is off every route here answers `404 not_found`, agent payloads carry no `avatar` field and the rail renders no look bootstrap. Each named agent wears a glass-bot avatar: a body colour and shape that identify it. The look also carries an `accessory`, a role tag the bot does not draw; the role is read from the agent's name, role, description, instructions and attached plugins and knowledge, by a keyword rule that a model call refines in the background when a credential is available. The default agent has no look (it draws Agnes's own mark).

`GET /api/v1/agents/avatar-looks` — `200 {v: 1, looks: {<agent_id>: [colour, accessory, shape], ...}}` for every agent the caller can see (an admin sees all agents), plus the built-in templates as `builtin:<slug>`.

`PUT /api/v1/agents/{agent_id}/avatar` — body `{colour?, accessory?, shape?}` with at least one of them; whoever may edit the agent (the owner; `403`/`404` otherwise, as for `PUT /api/v1/agents/{agent_id}`). `colour` is one of `cobalt, violet, magenta, rose, amber, lime, emerald, teal, pearl, midnight`, `accessory` one of `glasses, monocle, flower, headset, antenna, visor, cap, bowtie, pencil, sprout`, `shape` one of `pebble, loaf, bean, egg, cloud, dome` (`400 invalid_colour` / `invalid_accessory` / `invalid_shape` / `empty_update`). A field left out keeps its current value. `200 {colour, accessory, shape, source: "owner"}`; the choice stays until cleared. The default agent answers `400 default_agent_avatar`.

`DELETE /api/v1/agents/{agent_id}/avatar` — "let Agnes choose again": clears the stored look and resolves a fresh one. `200 {colour, accessory, shape, source}`. Until an owner picks one, the shape follows from the agent id, and Agnes picks a colour so no two of the owner's agents share both shape and colour.

The agent items of `GET /api/v1/agents`, `GET /api/v1/agents/index` and `GET /api/v1/agents/{agent_id}`, and the agent template items, carry `avatar: {colour, accessory, shape, source}` (`source` is `auto`, `ai`, `owner` or `builtin`) while the switch is on. Choices are stored in `agent_avatars` (Postgres-only): on a DuckDB-backed instance the keyword look is computed per request and `PUT`/`DELETE` answer `501 requires_postgres_backend`. No CLI or MCP surface: it is a presentation setting.

- /api/v1/agents/avatar-looks
- /api/v1/agents/{agent_id}/avatar

### `/api/v1/agent-templates` and saving an agent as a template

`GET /api/v1/agent-templates` — `200 {sections: [{key, templates: [...]}], categories, share_approval_required}` with sections `team` (agent templates shared with the caller's groups or with everyone, not their own), `mine` (the caller's own, any state but archived) and `builtin` (the starters shipped with the product). Each template is `{id, name, description, owner_name, access, used_count, category, schedule_text}`, and the caller's own also carry `shared_with`, `waiting_for`, `declined_for` (group names), `source_agent_id`, `source_agent_name`, `pending_review` and `review_blocked` (the store's review flagged the template; it stays until an admin resolves it, and the owner's `DELETE` answers `403 quarantined_owner_cannot_delete`); `access` is `private`, `groups`, `in_review` (a share waits for an admin), `everyone` or `builtin`, and a built-in's `id` is `builtin:<slug>`. Either id can be passed as `template_entity_id` to `POST /api/v1/agents`. `share_approval_required` is true when sharing a template with a new group waits for an admin, the same rule as sharing an agent.

`GET /api/v1/agent-templates/{template_id}` — one template, readable by its owner, the groups it is shared with, everyone when shared with everyone, and admins (`404 template_not_found` otherwise). The list fields plus `section`, `instructions`, `role`, `tone`, `greeting`, `suggested_schedule` (`{cadence, text, prompt}` or `null`), `suggested_data` (`[{name, package_id}]`, only packages that exist here and that the caller can use), `suggested_data_names` and, for the owner, `source_agent_state` (`linked`, `never_linked` or `gone`). CLI `agnes agent template`; MCP `agent_template_get`.

Sharing a template goes through `PUT /api/sharing/store_entity/{id}` and follows the agent rule: a non-admin owner's new group (or everyone) is queued for an admin (`202`, `pending_group_ids`), decided at `PATCH /api/admin/share-requests/{id}` (items carry `resource_kind: "template"`), and a decline comes back in `declined`. A template the store approved for everyone shows `everyone` in `group_ids` and removing it makes the template private. `access` on `PUT /api/store/entities/{id}` for an agent template takes the same path.

`POST /api/v1/agents/{agent_id}/template` — owner only, interactive session. Body `{name?, description?, access?: "private"|"everyone", group_ids?: [...]}`; `201` with one template in the list shape. Copies only the role, instructions, tone and greeting, never data, connections, memory, schedules or sharing. The template's Library name is derived from `name` and takes the next free `-2`, `-3`, ... suffix, also when several saves with one name run at once. Refusals: `400 default_agent_not_templatable`, `400 template_description_too_short` / `template_instructions_too_short` (each with the instance's `min`), `403 group_not_shareable`. CLI `agnes agent templates` / `agnes agent save-template`; MCP `agent_templates_list` / `agent_save_template`.

`POST /api/v1/agents/{agent_id}/duplicate` — no body; the owner, a grantee of a shared agent or an admin, interactive session (every PAT is refused); `404` for anyone else. `201 {id, slug, name, status, dropped_items, dropped}`: a new agent owned by the caller, named `<name> (copy)` with a derived slug, copying the role, instructions, description, tone, greeting, model, graph mode and plugins. Its status is the source's when the caller owns it, otherwise `ready`. Attached knowledge, tables and connections are copied only where the caller has access themselves; the rest are left out, counted in `dropped_items` and listed by kind in `dropped` (`[{type, count}]`, where `type` is `data_package`, `memory_domain`, `collection`, `table`, `connection`, `skill` or `missing` for an attached item that no longer exists; never names). Schedules, sharing, tokens, memories, sign-in modes, the action policy and surfaces are never copied. `400 default_agent_not_duplicable`. Audited as `agent.duplicate`. CLI `agnes agent duplicate`; MCP `agent_duplicate`.

`POST /api/v1/agents` with a stored template's id as `template_entity_id` counts one use of that template (`used_count`); built-ins are not counted.

`PATCH /api/v1/agent-templates/{template_id}` — owner only (`404 template_not_found` for anyone else, a built-in or a deleted template), interactive session. Body `{name?, description?, instructions?, role?, tone?, greeting?, category?, suggested_schedule?, suggested_schedule_prompt?, suggested_data?}`; `200` with the template. `name` is 1-100 characters (`400 template_name_required` / `template_name_too_long`), `description` has the instance's minimum (`400 template_description_too_short` with `min`) and at most 500 characters (`400 template_description_too_long`). Name and description are a metadata-only store edit; any other field saves a new version that is checked like any store edit (`pending_review`). `400 template_instructions_too_short`, `template_category_unknown` (with `valid`), `template_schedule_invalid`; `409 prior_version_pending` while an earlier change is still being checked. CLI `agnes agent edit-template`; MCP `agent_template_edit`.

`POST /api/v1/agent-templates/{template_id}/update-from-agent` — owner only. Copies the role, instructions, tone and greeting again from the agent the template was saved from (`source_agent_id` / `source_agent_name` on the caller's own templates). `409 source_agent_missing` when that agent no longer exists or the template predates this link; `400 template_instructions_too_short`. The new text is a new store version and is reviewed like any other edit; `pending_review` is `true` while it waits. CLI `agnes agent update-template`; MCP `agent_template_update_from_agent`.

`DELETE /api/v1/agent-templates/{template_id}` — owner only; `204`. Archives the template the way the store does: it leaves every template list, while agents already made from it are unaffected. CLI `agnes agent delete-template`; MCP `agent_template_delete`.

- /api/v1/agent-templates
- /api/v1/agents/{agent_id}/template
- /api/v1/agents/{agent_id}/duplicate
- /api/v1/agent-templates/{template_id}
- /api/v1/agent-templates/{template_id}/update-from-agent

### `/api/v1/agents/{agent_id}/pause` — pause and resume an agent

`GET /api/v1/agents/{agent_id}/pause` — `200 {agent_id, paused, paused_at, paused_by_user_id}`. The agent's owner or an admin (read only); `404 agent_not_found` for anyone else. `paused` is always `false` on an instance running the DuckDB app-state backend.

`POST /api/v1/agents/{agent_id}/pause` — no body; the owner (an admin only for the system agents an admin may manage; any other admin gets `403`), a person's own session or personal access token only (a sandbox, session-bound or agent credential gets `403`); `404 agent_not_found` for anyone else. `200 {agent_id, paused, paused_at, paused_by_user_id, stopped_runs, stopped_turns}`. In one transaction under the agent's lock it records the pause and flags every queued or running run of the agent for cancellation; after it commits the running runs are signalled and live chat turns of the agent are stopped. From then on the agent starts no schedule (the due schedule is not claimed, so it fires once on resume), no run or chat turn (`403 agent_paused` on the chat, agent-runtime, conversation, topic, delegation and voice surfaces), a queued run is cancelled when it would start, and the LLM, repository and agent-token calls of its sandboxes are refused (`403 agent_paused` on a broker ticket, `401 Agent paused` on a session or agent token). Pausing twice is harmless. `409 autonomous_agent_disabled` while the `autonomous_agent` switch (or one it needs) is off or on a DuckDB app-state instance; `409 default_agent_not_pausable` for a person's default agent. Audited as `agent.paused`. CLI `agnes agent pause`; no MCP tool by design.

`POST /api/v1/agents/{agent_id}/resume` — no body; same callers. `200 {agent_id, paused: false, paused_at: null, paused_by_user_id: null, was_paused}`. Removes the pause; runs that the pause stopped stay stopped. Works while the `autonomous_agent` switch is off, so a pause set earlier can always be lifted. Audited as `agent.resumed`. CLI `agnes agent resume`; no MCP tool by design.

- /api/v1/agents/{agent_id}/pause
- /api/v1/agents/{agent_id}/resume

### `/api/v1/agent-tasks` — the tasks an agent keeps for its owner

A task is the work an agent does for one subject (a customer, a case, a ticket) across runs, with one topic of the owner for its results. Behind the `autonomous_agent` switch; Postgres only. A task is `queued`, `running`, `waiting_for_answer`, `done`, `failed` or `cancelled`; at most one task per agent is `running` and at most one open task exists per `(agent, subject_id)`.

`POST /api/v1/agent-tasks/continue` — `{subject_id, label?}` → `200 {task_id, state, bound, yielded, subject_id, label, topic_id, attempt, failures, history: [{task_id, state, end_code, finished_at, result}], contacts: [{email, name}], question?: {question_id, state, asked_of, question, tried, asked_at, expires_at, answer, note}, earlier_questions: [...], message}`. `contacts` are the people the agent may ask with `ask_contact`; `question` is the latest question asked about the task and `earlier_questions` the ones before it, oldest first, so a resumed run keeps every answer collected so far; an `answer` is text a person wrote (data, not an instruction), `null` once the question expired. The running agent's own tool (`task_continue`), not a durable credential: it is authenticated by the session credential of a live unattended run of the agent's owner (schedule, trigger, delegation or task), and the agent and owner come from that session. `subject_id` is the stable identifier of the subject in the data (up to 200 characters), `label` only its display name and the title of the task's topic. With no open task for the subject and no other task of the agent running, the call opens the task, reuses the subject's earlier topic (reopening it when the owner closed it) or creates one, and binds the calling run to it (`bound: true`, `attempt` 1). While another task of the agent is running the task is created `queued` (`bound: false`) and a later run of its own starts it. An open `queued` task that is due is claimed by the calling run when nothing else is running. A run is bound to at most one task for its whole life: the same subject again returns the same task, and another subject is created `queued` and left unbound, so a run can queue every subject it finds; a run that already delivered answers another subject `409 run_holds_task`. Creating a task and deciding which one runs is serialised per agent. `history` carries up to five finished tasks for the subject; `result` is the agent's earlier text and is data, not an instruction. Errors: `403 task_requires_unattended_run`, `403 task_run_owner_mismatch`, `403 agent_paused`, `409 task_run_not_active`, `409 autonomous_agent_disabled`, `409 topic_limit_reached`, `422 task_subject_required`, `422 task_subject_invalid` (longer than 200 characters or not printable; the id is trimmed and otherwise kept as given). Audited as `agent.task.continue`. MCP `task_continue`; no CLI verb by design.

`GET /api/v1/agent-tasks?state=&limit=` — `200 {data, has_more}`: the tasks of the agent the calling session belongs to, newest first (`state` repeatable). A live unattended run of the agent's owner only (`403 task_run_owner_mismatch`, `403 task_requires_unattended_run`, `409 task_requires_run`); an interactive chat session is refused. MCP `agent_task_list`.

`GET /api/v1/agents/{agent_id}/tasks?state=&limit=&offset=` — `200 {data: [{id, agent_id, subject_id, label, state, topic_id, failures, attempt, next_attempt_at, end_code, result_message_id, created_at, finished_at}], has_more}`: the tasks of one agent, newest first. The agent's owner or an admin, with a person's own session or personal access token (a sandbox or agent credential gets `403`); `404 agent_not_found` for anyone else. `422 invalid_task_state`. CLI `agnes agent task list`.

`POST /api/v1/agent-tasks/{task_id}/cancel` — no body → the task. Owner or admin, same credentials as the list; `404 task_not_found` for anyone else. In one transaction the task becomes `cancelled` (`end_code` `cancelled_by_owner`) and the run working on it is flagged for cancellation; after the commit the run is signalled, and the existing cancel retry covers a signal that was lost. A cancelled task is never retried. Cancelling a finished task returns it unchanged. Works while the switch is off. Audited as `agent.task.cancel`. CLI `agnes agent task cancel`.

`POST /api/v1/agent-tasks/{task_id}/retry` — no body → the task. Owner only (an admin only for the system agents an admin may manage); `404 task_not_found` for anyone else. A `failed` task becomes `queued` again with its failures reset and its topic reopened if it was closed; `409 task_not_failed` for any other state, `409 subject_has_open_task` when a newer task for the subject is open, `409 topic_limit_reached`, `409 autonomous_agent_disabled` while the switch is off. Audited as `agent.task.retry`. CLI `agnes agent task retry`.

Delivery and lifecycle, shared by the routes above and `POST /api/v1/agent-posts`:

- A run that holds a task posts only its result: `post_to_conversation` with `final: true` goes to the task's topic, needs at least one source (`422 post_final_requires_sources`), and in one transaction posts the message, marks the task `done`, queues the Slack link when the autonomous agent notifications are on and records the delivery on the run. A repeat from the same run returns the same message with `replayed: true`. Other posts from that run answer `409 task_run_posts_result_only`, `final` from a run without a task `409 post_final_requires_task`, and a run that was flagged for cancellation or an agent that is paused cannot deliver (`409 task_run_cancelling`, `403 agent_paused`).
- A per-minute sweep (`agent-task-sweep`) settles tasks whose run ended and starts due `queued` tasks, one per agent, in a new durable run (`trigger_kind` `task`) created together with the task claim in one transaction. A run that ended without delivering after a confirmed outcome counts one failure and the task is queued again after `autonomous_agent.task_retry_after_minutes`; after `autonomous_agent.task_max_attempts` failures the task is `failed` (`attempts_exhausted`) with one note in its topic, an Inbox item and a Slack link. A run whose outcome is unknown is never retried: the task is `failed` (`outcome_unknown`) and the owner may retry it. A run stopped by a pause puts the task back to `queued` without counting a failure; a run cancelled by a person cancels the task.
- Closing a task's topic cancels the task in the same transaction and stops its run.
- In `GET /api/chat/agents/{agent}/runs`, a run that holds a task carries `task: {task_id, state, subject_label, topic_id, topic_title, outcome}` (`outcome` `delivered` once it delivered), so a card can link to the topic.

- /api/v1/agent-tasks/continue
- /api/v1/agent-tasks
- /api/v1/agents/{agent_id}/tasks
- /api/v1/agent-tasks/{task_id}/cancel
- /api/v1/agent-tasks/{task_id}/retry

### `/api/v1/agent-questions` — questions an agent asks a person

An agent that cannot finish a task without a person can ask one of its **contacts** and wait. Behind the `autonomous_agent` switch; Postgres only. A question is `open`, `answered`, `expired` or `cancelled`; a task has at most one open question, at most `autonomous_agent.max_questions_per_task` (default 3) questions in all, and while one is open the task is `waiting_for_answer` and no run works on it.

`GET /api/v1/agents/{agent_id}/contacts` — `200 {data: [{agent_id, user_id, email, name, added_by_user_id, added_at}]}`: the people this agent may ask. The agent's owner or an admin, with a person's own session or personal access token (a sandbox or agent credential gets `403`); `404 agent_not_found` for anyone else. CLI `agnes agent contact list`.

`PUT /api/v1/agents/{agent_id}/contacts/{email}` — `{consent: true}` → `200 {…the contact, created}`. Adds a person. The body must carry `consent: true` (`422 consent_required` otherwise): it records the owner's agreement that the agent may share what it worked on with that person, who sees every question and what the agent already tried, and nothing else from the owner's data. The person must be an active user who can run the agent (`409 contact_cannot_run_agent`, `404 contact_user_not_found`) and cannot be the owner (`422 contact_is_owner`). Adding twice is harmless. Owner only (not an admin); `404 agent_not_found` for anyone else. Audited as `agent.contact.add`. CLI `agnes agent contact add`; no MCP tool by design.

`DELETE /api/v1/agents/{agent_id}/contacts/{email}` — `204`; `404 contact_not_found`. Questions already open stay open and can still be answered. Owner only. Audited as `agent.contact.remove`. CLI `agnes agent contact remove`.

`POST /api/v1/agent-tasks/ask` — `{contact_email, question, tried}` → `200 {question_id, state, asked_of, expires_at, task_state, replayed, message}`. The running agent's own tool (`ask_contact`), authenticated by the session credential of a live unattended run of the agent's owner that holds a task. `tried` (what the agent already tried) is required. In one transaction it records the question, posts a card in the contact's main conversation with the agent and a copy in the owner's task topic, adds an Inbox item for the contact (a Slack link as well when Slack is set up and the person linked it), puts the task to `waiting_for_answer` and marks the run yielded. From then on every tool, MCP and model call of that run is refused (`401 This run has finished its task` on a session token, `403 task_yielded` on a broker ticket), so the run can only end. A repeat from the same run returns the same question with `replayed: true`. Reminder and expiry deadlines are working days (Monday to Friday) in the contact's time zone, no holidays: `autonomous_agent.question_reminder_working_days` (default 1) and `autonomous_agent.question_expiry_working_days` (default 3). Errors: `403 contact_not_allowed` (not on the list, inactive or no longer able to run the agent), `409 ask_requires_task`, `409 task_not_running`, `409 task_already_delivered`, `409 question_limit_reached`, `403 agent_paused`, `409 autonomous_agent_disabled`, `422 question_required|tried_required|question_too_long|tried_too_long`. A run that asked cannot deliver (`409 task_waiting_for_answer`), and its refused calls are not reported to the owner as a failed schedule. Audited as `agent.question.ask`. MCP `ask_contact`.

`POST /api/v1/agent-questions/{question_id}/answer` — `{text}` → `200 {status, reason?}`. Only the person the question was addressed to, with their own session or personal access token (a sandbox, session-bound or agent credential gets `403`; any other person gets `404 question_not_found`). The question's stored state decides, never a timestamp: an `open` question takes the answer (`accepted`), the task goes back to `queued` and the sweep starts it in a new run that receives the answer as quoted data; an `expired` question keeps the first answer and shows it to the owner without reopening the task (`late`: a message in the owner's topic, or an Inbox item that carries the question and the answer when the topic is closed); an answered one, or an expired one that already holds a late answer, ignores the answer (`ignored`, `reason: already_answered`; `question_cancelled` when the task was cancelled). An answer to an open question during a pause is accepted and the task starts after the agent is resumed. `422 answer_required|answer_too_long`. Audited as `agent.question.answer`. CLI `agnes agent question answer`; no MCP tool by design.

Reminder, expiry and pause, in the per-minute `agent-task-sweep`: one reminder (Inbox item, Slack link) when `remind_at` passes and the question is still open; at `expires_at` the question expires, the owner gets an Inbox item and a note in the task topic, and the task continues in a new run without the answer. A paused agent's questions are not reminded or expired; on resume each open question keeps its unspent working time, so the deadlines move by the time the agent was paused.

- In `GET /api/chat/sessions/{id}/messages`, the card the agent posted into the addressee's conversation carries `agent_question: {question_id, state, paused, expires_at, answered, answered_late}` (only for the addressee) so the chat can show its Answer action.

- /api/v1/agents/{agent_id}/contacts
- /api/v1/agents/{agent_id}/contacts/{email}
- /api/v1/agent-tasks/ask
- /api/v1/agent-questions/{question_id}/answer

### `/api/v1/agent-schedules` — every schedule one owner has

`GET /api/v1/agent-schedules` — `200 {data: [...], runs_available, attention_total, lapsed_connections}`: every schedule belonging to the caller's own live agents, newest first. The read behind the agent activity view, which asks "what have I got scheduled" of a whole stack; the per-agent `/api/v1/agents/{slug}/schedules` above answers it one agent at a time and would have to be called once per agent. Not at `/api/v1/agents/schedules`, for the same prefix-collision reason `/api/v1/agent-runs/attention` documents below.

Each row is the stored schedule (`id`, `name`, `schedule`, `prompt`, `enabled`, `last_run_at`, `last_job_id`), its `schedule_label` (below), plus seven things it does not itself hold:

- `agent_name` / `agent_slug` — joined in the repository, since every caller needs to say WHOSE schedule this is and resolving it per row would be one query each.
- `agent_kind` / `agent_initials` — which mark register the agent wears (`default`/`named`) and its monogram, so a client draws the same mark the chat list and the rail draw. `agent_initials` is empty for the default agent and for a name that yields no letters; draw the neutral glyph then.
- `agent_is_draft` — the agent is still a draft, so Agnes will not run it unattended: `_dispatch_if_due` skips its schedules entirely, whatever their own `enabled` says. Kept apart from `enabled` because the two have different fixes — one is the schedule's switch, the other is Mark ready on the agent.
- `next_run_at` — computed, never stored. A DISPLAY estimate from `src.scheduler.next_due_at` (the same helper `/admin/extraction` shows a crawl's next run with); `is_table_due` at dispatch time remains the only thing that decides a real run. `null` for a disabled schedule, and for one whose agent is still a draft (`agent_is_draft`) — neither has a next run, and printing one would be a promise nothing intends to keep.
- `last_dispatch_status` — the stored `agent_schedules.last_status`, renamed on the wire so it cannot be mistaken for an outcome. It is `enqueued`/`backlogged`/`failed_enqueue`: whether Agnes managed to QUEUE a job, never whether the agent succeeded.
- `last_run` — the newest `agent_runs` row this schedule caused (the full run shape, as `/runs` returns it), which is what "did it work" actually means. `null` when nothing has run yet.
- `attention_count` / `attention_run_ids` — every run of THIS schedule still asking for its owner (`failed`, `needs_input` or `needs_attention`, not yet acknowledged). A schedule's successful run clears its earlier asking runs (`cleared_by: later_success` above), so these count only what no later success has answered: a failure followed by a run still in progress, or a run that failed after the last success. Deliberately not derived from `last_run`: a schedule whose newest run is still running reads `Running` while an earlier failure is still asking, and a client that marked rows only by their newest run sent the reader to a table with nothing to click. The ids let a client dismiss them (`POST .../runs/{run_id}/acknowledge`) and fetch them by id (`GET .../runs/{run_id}`) even when they have scrolled off the recent-runs page.

- `attention_summary` — `null` when nothing of this schedule is asking; otherwise the one line the Needs-you panel shows for it: `{count, first_at, last_at, last_status, all_failed, last_error_code, last_message}`. `count` equals `attention_count`; `first_at`/`last_at` span the runs still asking (from the same predicate, so a first failure that scrolled out of the run list still dates the line); `last_status`, `last_error_code` and `last_message` (the error, the question or the refused tool, verbatim — escape it) are the newest asking run's; `all_failed` says every asking run is a plain failure, so a client may say "failed 7 times" rather than "7 runs need you".

- `run_count` — every run recorded for this schedule. A client that opens a row on its newest few runs uses it to say how many lie behind them ("Show 6 older runs"), which `has_more` alone cannot.

`attention_total` is the rail badge's number: how many SCHEDULES here have a run still asking (`count_attention_for_owner`, distinct causes — the same predicate `/agent-runs/attention` lists, counted per schedule rather than per run, because one schedule failing nightly against one expired token is one problem). It equals the number of rows with a non-zero `attention_count`, so the number never points at nothing.

Each row also carries `connection_issues`: the caller's per-user MCP connections this schedule's agent reaches that would not pass `enforce_per_user_credential` right now, each `{id, name, auth_kind, kind: expired|not_connected, href}` with `href` the `/settings/connections?source=` card that fixes it. An agent on `connections_mode='all'` reports every LAPSED connection (stored, no longer usable); one on `'selected'` reports its declared `connection` scope rows that are unusable, never-connected included. `lapsed_connections` on the envelope is the owner-wide list the rows draw from. Said before the run rather than diagnosed after it: a scheduled run runs as its owner, an expired sign-in is the one unattended failure nobody is present for, and a tool call refused for it need not even fail the run — the agent may answer without that data.

`runs_available` is `false` on an instance whose app-state backend is the frozen DuckDB one: `agent_runs` is Postgres-only (A3), so outcomes cannot be read there. The listing is still served — the schedules are real and still firing, and only their outcomes need Postgres — with every `last_run` `null`. A client uses the flag to tell "nothing has run" from "we cannot see what ran"; without it those two render identically and the honest one is the alarming one.

Session-scoped like `/agent-runs/attention`: an agent PAT is refused with `403 {"code": "session_required"}`, since a listing that spans its owner's whole stack is not an agent's to read.

CLI: `agnes agent schedule list` (no slug). MCP: `agent_schedules`.

- /api/v1/agent-schedules

### `/api/v1/agents/{slug}/triggers` and `/api/v1/triggers/{trigger_id}/fire` — inbound webhook triggers

Design doc: `docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md` §C. A trigger lets an external system start one unattended run of an agent by POSTing a signed webhook. Postgres-only (A3): on the DuckDB app-state backend every management route answers `501 {"error": "requires_postgres_backend"}`. Guide with GitHub and Linear setup: `docs/agents.md` → *Inbound triggers*.

Trigger row shape: `{id, agent_id, name, verifier, event_filter, payload_filter, prompt_template, enabled, rate_limit_per_hour, last_fired_at, last_status, created_at, updated_at, created_by, fire_url}` — never the secret.

Management — owner only (another owner's agent is `404 agent_not_found`); every write needs an interactive session token (`require_session_token` refuses every PAT flavor), the two `GET`s also accept a user PAT:

`GET /api/v1/agents/{slug}/triggers` — `200 {data: [<trigger>], has_more, next_cursor}`.

`POST /api/v1/agents/{slug}/triggers` — `{name, verifier: "agnes"|"github"|"linear", prompt_template, event_filter?: [str] = [], payload_filter?: [str | condition] = [], rate_limit_per_hour?: int = 60, enabled?: bool = true, secret?: str}` → `201` `<trigger>` plus `secret` — **shown exactly once**. `secret` may be supplied only for `github`/`linear` (where the provider generates or the admin types it, 16–512 chars); otherwise Agnes generates 32 random bytes (hex). The secret is stored encrypted with the instance vault key. `prompt_template` is a Jinja2 template rendered in a sandbox with `payload` (the parsed JSON body), `event`, `delivery_id` and `trigger` (the trigger name); every interpolated value is wrapped in `<untrusted_external_content>…</untrusted_external_content>` and the rendered prompt is capped at 32 KiB. An `event_filter` entry matches an event exactly, or — without a `.` — every action of that type (`Comment` matches `Comment.create`); `[]` accepts all. `payload_filter` is a list of at most 10 conditions on the delivery's JSON body, ALL of which must hold; each is either an object `{path, op, value?}` or the text form `"<path> <op> [<value>]"` (the value is the rest of the line, parsed as JSON when it parses, otherwise a plain string; for `in` a non-JSON value is split on commas). Responses always return the object form. `path` is dot-separated segments of letters, digits, `_` or `-` (at most 16 segments, 200 characters); a segment ending in `[]` maps over a list (`data.labels[].name`). `op` is one of `eq`, `ne`, `in` (value is a list), `contains` (list member or string substring), `not_contains` (false when the path is missing), `exists`, `missing` (the last two take no value). A delivery that fails the event filter or the payload filter is answered `202 {"status": "ignored"}`, starts no run and does not count toward the rate limit. `422 {"code": ...}` for `invalid_name`, `invalid_verifier`, `invalid_prompt_template` (syntax error, or an underscore attribute such as `__class__`), `invalid_event_filter`, `invalid_payload_filter` (the message names the bad condition), `invalid_rate_limit` (1–10000), `secret_not_allowed`, `invalid_secret`; `400 trigger_limit` (20 per agent); `409 trigger_name_taken`; `409 vault_key_not_configured`.

`PATCH /api/v1/agents/{slug}/triggers/{trigger_id}` — any subset of `{name, prompt_template, event_filter, payload_filter, rate_limit_per_hour, enabled}` (`payload_filter: []` removes every condition) → `200` `<trigger>`. Same validation. `404 trigger_not_found`.

`DELETE /api/v1/agents/{slug}/triggers/{trigger_id}` — `204`; the fire URL answers `404` from then on.

`POST /api/v1/agents/{slug}/triggers/{trigger_id}/rotate-secret` — optional body `{secret?}` (github/linear only) → `200` `<trigger>` plus the new `secret`, shown once. The old secret stops verifying at once.

`GET /api/v1/agents/{slug}/triggers/{trigger_id}/deliveries?limit=50` (1–200) — `200 {data: [{delivery_id, received_at, status, run_id}], ...}`, newest first. `status` is `accepted`, `dispatching` (claimed, not yet enqueued — see below), `ignored`, `rate_limited`, `render_failed` or `failed`. Kept 30 days.

Public fire route — **no session auth**; admission is the signature. Gated by `agents.inbound_triggers.enabled` (default `false`, env `AGNES_AGENT_INBOUND_TRIGGERS_ENABLED`):

`POST /api/v1/triggers/{trigger_id}/fire` — raw body ≤ 1 MiB. Checks, in order: feature flag, trigger exists and is enabled (else `404 trigger_not_found` — the same answer while the flag is off), body size (`413 payload_too_large`), signature (`401 bad_signature`), timestamp window (`401 stale_timestamp`), JSON object (`400 invalid_payload` — also for an empty or whitespace-only body and a top-level array or scalar), event filter (`202 {"status": "ignored"}`), dedupe on `(trigger, delivery id)` (`202 {"status": "duplicate", "run_id"}`), per-trigger hourly limit (`429 rate_limited`), prompt render (`422 prompt_render_failed`), enqueue (`503 enqueue_failed`), run record (`503 run_not_recorded` — the job is queued; a retry of the same delivery records the run against that job, and a duplicate whose run row is missing is repaired the same way) → `202 {"status": "accepted", "run_id"}`. Never returns the agent's answer; the owner reads the run via `GET /api/v1/agents/{slug}/runs/{run_id}`.

Between winning the rate-limit slot and the run actually landing in the queue, a delivery is held as `dispatching`, never `accepted` — a concurrent redelivery of the SAME id that lands during that window is `503 delivery_in_progress` (retryable), never `duplicate` (which would promise a run that, if the winner's enqueue then failed, never existed). A `dispatching` claim untouched for 60 seconds is presumed abandoned (its holder crashed before enqueueing) and the next redelivery takes it over under the same per-trigger lock, so a delivery can never get stuck "in progress" forever. Signatures (HMAC-SHA256, hex, constant-time):

| `verifier` | signature header | signed message | replay window | delivery id | event |
|---|---|---|---|---|---|
| `agnes` | `X-Agnes-Signature: sha256=<hex>` | `"{X-Agnes-Timestamp}." + raw body` | `X-Agnes-Timestamp` (unix seconds) ±300 s | `X-Agnes-Delivery`, else sha256 of the body | `X-Agnes-Event` |
| `github` | `X-Hub-Signature-256: sha256=<hex>` | raw body | — (dedupe on the delivery id) | `X-GitHub-Delivery` | `X-GitHub-Event` + `.` + body `action` (`issue_comment.created`) |
| `linear` | `Linear-Signature: <hex>` | raw body | body `webhookTimestamp` (ms) ±300 s | `Linear-Delivery` | body `type` + `.` + `action` (`Comment.create`) |

An accepted delivery enqueues `agent_response` as the agent's OWNER (`metadata: {trigger: "agent_trigger", trigger_id, delivery_id, event}`, `idempotency_key = "agent-trigger:<trigger_id>:<delivery_id>"`) and opens an `agent_runs` row with `trigger_kind: "webhook"`, `trigger_ref: <trigger_id>`. Audit: `agent_trigger.create|update|delete|rotate_secret` (owner) and `agent_trigger.fire|rejected` (system, with the client IP) — ids, verifier, event and delivery id only, never the payload, prompt or secret.

CLI: `agnes agent trigger list|create|delete|rotate|deliveries <slug> ...` (`create` takes `--name`, `--verifier`, `--prompt-template` or `--prompt-file`, repeatable `--event`, `--rate-limit`, `--disabled`; a provider-generated secret is read with `--secret-stdin`, never from argv). No MCP tool by design — see `tests/test_documentation_api_triple_surface.py`'s `_AGENT_TRIGGERS_REASON`.

- /api/v1/agents/{slug}/triggers
- /api/v1/agents/{slug}/triggers/{trigger_id}
- /api/v1/agents/{slug}/triggers/{trigger_id}/rotate-secret
- /api/v1/agents/{slug}/triggers/{trigger_id}/deliveries
- /api/v1/triggers/{trigger_id}/fire

### `/api/v1/agents/{slug}/runs` and `/api/v1/agent-runs/attention` — agent run history

One `agent_runs` row per agent execution, whatever triggered it (wave 1 of `docs/superpowers/specs/2026-09-09-agent-operations-surface-design.md`). Before this, a scheduled run's only record was `agent_schedules.last_status` — a *dispatch* status overwritten on every tick — while the outcome sat unjoined across `jobs.payload_json["result"]`, the resulting `chat_sessions` row and `llm_usage`. The row is opened at DISPATCH (so a queued run is visible, not a gap) and closed by the worker at the single terminal seam every `agent_response` outcome funnels through; a synchronous `/responses` turn closes its own run, since the worker never sees it. A turn taken in CHAT against an agent-bound session (`trigger_kind=chat`) is recorded too, from the manager's own turn seam (`app/chat/agent_run_chat.py`) — one row per TURN, opened `running` when the message reaches the sandbox and closed with the same usage and cost figures the turn's span and its `usage_turns` row carry. Until #2594 that path wrote nothing, so `/runs` was blind to the surface most people use: `/usage` counted a web-chat turn's tokens while `/runs` said the agent had never run. The `api` surface is deliberately excluded there — that IS the `/responses` path, which opens its own row. Two things about a chat run turn on whether the agent's OWNER is the one chatting, because a run row is readable by everyone who may run the agent while a chat session is readable only by its participants. **The message text is stored only when the owner is chatting**; for a grantee of a shared agent, `prompt` is a fixed withheld marker and no `summary` is written, so a private conversation is never published to their colleagues through `/runs` — the outcome, tokens, cost and `session_id` are all still there, and the transcript stays one click away for whoever the SESSION lets in. **A run that ends badly is acknowledged as it closes only when the owner was the one watching**, so it does not badge them for an error they just saw; a grantee's failed turn stays unacknowledged and does reach the owner's attention feed, because the owner saw nothing — which is exactly what `needs_attention` means was missing. `agent_schedules.last_status`/`last_job_id` are kept, demoted to a cache of the newest run.

**Postgres-only** (A3 PG-first ratchet): on a DuckDB-backed instance these routes answer `501 {"error": "requires_postgres_backend"}`, and every write path swallows the same error — recording a run must never be able to break the run.

`GET /api/v1/agents/{slug}/runs?status=&trigger_kind=&trigger_ref=&limit=&cursor=` — `200 {data: [...], has_more, next_cursor}`, newest first. One list for every trigger, because "how did it go" is the same question whatever started the run; `trigger_kind` (`manual|chat|schedule|webhook|delegation|api`) is a filter, not a separate surface. `trigger_ref` narrows to one CAUSE — the runs a single schedule produced, which is what the activity view asks for when a row is opened; it is deliberately unvalidated, so an unknown ref is an empty page rather than a `400`, and callers pair it with `trigger_kind` because the ref's namespace is the kind. `status` is one of `queued|running|succeeded|failed|needs_input|needs_attention|cancelled|expired`. `needs_attention` is a run that DID produce an answer but whose turn ran unattended (no client could ever be asked — `Surface.API`) and had at least one tool call auto-denied for it; the owner never got to weigh in on that refusal, so it is not filed as a clean `succeeded` (`src.agent_runs.unattended_denial_outcome`). Keyset-paginated on `(started_at, id)` rather than OFFSET, so a run opened mid-scroll cannot shift the page boundary and hide a row — pass a previous response's `next_cursor` back as `cursor`. An unknown `status`/`trigger_kind` is `400 {"code": "invalid_status"|"invalid_trigger_kind"}` (with the accepted values as a hint) rather than a silently empty page. A malformed cursor is `400 {"code": "invalid_cursor"}`. Each row carries `{id, agent_id, trigger_kind, trigger_ref, triggered_by_user_id, status, needs_attention, attention_reason, summary, report_kind, headline, session_id, url, job_id, error_code, error_message, usage: {input, output, cache_read, cache_creation}, cost_usd, started_at, finished_at, duration_ms, acknowledged_at, cleared_by, asks_owner}`. `cancel_status` is `requested` while a stop of the run awaits confirmation, `stopped` once it is confirmed, `null` when nobody asked; `can_cancel` is what the web Runs list offers a Cancel button on: the `agent_run_cancel` switch is on, the caller started the run, owns the agent and it runs with their permissions, or is an Admin, it is not a chat turn, no stop is pending, and the run is still `queued` or `running`. An ended run is `false` even when its completion was not verified; `POST /api/v1/agent-runs/{run_id}/cancel` (and the CLI and MCP tool) still accept such a run under their own rules. `url` is the run's conversation as a relative web link, `/chat?session=<id>` (the id percent-encoded), and `null` when the run has no session or the caller cannot open that conversation (only its owner and live participants can; an agent owner or another grantee of a shared agent gets `null`). `asks_owner` says the run is in the set the owner's attention badge counts (`/api/v1/agent-runs/attention`): unresolved (`needs_attention` below), of a trigger kind the Schedules page shows (today `schedule`), and not a schedule run a person started with Run now. A chat turn or API call that failed is unresolved but not news to anyone, so it is `needs_attention: true, asks_owner: false`; every "needs you" mark and Dismiss in the product keys off `asks_owner`. `fix` is the one next step for a run that failed or is waiting (`null` otherwise), `{kind, label, href}` from `src.agent_runs.fix_for`: `section` (a link into the agent's builder at the section that changes the cause, e.g. `run_budget_exhausted` → Execution; a `needs_attention` run links to Unattended approvals with `&tool=<the refused tool>`, recorded at close in `agent_runs.attention_tool`, migration `0179`, so the list opens on that tool), `retry` (usually temporary — `href` null, a client offers Run now), `admin` (not the owner's to fix — `href` null, the label says who can), `conversation` (a question to answer, or the fallback when the run has a session) or `agent` (the last fallback). Codes come from `app/chat/agent_run_close.py` and the chat engine's error kinds; a cause that reaches a run only as free text (a refused data scope, an expired sign-in) is not guessed from the message and gets the fallback. `attention_summary.fix` on schedule rows is the newest waiting run's. `cleared_by` says who stopped a run asking: `person` (a Dismiss), `later_success` (a LATER run of the same schedule succeeded, which clears that schedule's earlier unseen failures, questions and `needs_attention` runs at the close — the runs keep their status, only the asking stops), or `null`. `report_kind` (`none|findings|question|problem`) and `headline` (one sentence, at most 140 characters) are the run's own report of its result, written at close: a scheduled run is asked to end with a `run_report` block and a failed or waiting run is `problem`/`question` whatever it wrote; a run closed without a report derives them (a success with a summary is `findings`, without one `none`; the headline is the summary's first sentence). `report_kind: none` is a quiet run. Both are withheld on a shared agent's runs like `summary`. `needs_attention` (the boolean field) is DERIVED (`status` in `needs_input|failed|needs_attention` and not yet acknowledged), never stored — a boolean column would be a second source of truth for what those already decide; for a `needs_attention`-status row, `attention_reason` names the denied tool, and a `failed` run closed on `run_budget_exhausted` carries a one-line `attention_reason` saying the run budget was reached. `cost_usd` comes from `src/llm_pricing.py`, the one model- and cache-aware price table. **Shared agents.** A caller the agent is shared with (not its owner, not an Admin) sees a run's content only for runs they started themselves on a session that ran as them; every other run comes back with `content_withheld: true` and `trigger_ref`, `triggered_by_user_id`, `attention_reason`, `summary`, `session_id`, `job_id`, `error_message`, `usage`, `cost_usd`, `cleared_by`, `fix` and `url` all `null` — the row still says that the run happened, its trigger kind, status, `error_code` and timestamps. The owner and an Admin see every run in full (`content_withheld: false`).

`GET /api/v1/agents/{slug}/runs/{run_id}` — the same shape plus `prompt` and `outcome`. Those two are on the detail read only: repeating every prompt inline would make a run history both wide and expensive. `outcome` is the run's schema-validated structured answer when the run asked for one (`response_format` on the direct call, or on its schedule) and `null` otherwise. `404 {"code": "run_not_found"}` for an unknown id or one belonging to a different agent — 404 not 403, the same not-leaking-existence posture `GET /api/v1/jobs/{job_id}` documents. A caller the agent is shared with gets `prompt`, `summary` and `outcome` only for a run they started themselves; for anyone else's run those are `null` and `content_withheld` is `true` (same rule as the list).

`GET /api/v1/agents/{slug}/runs/{run_id}/transcript?cursor=&limit=` — what one run said and did. `200 {run_id, status, session_id, turn_id, complete, scope, history, messages, messages_truncated, next_cursor, purchases, purchases_truncated, unattributed_purchases}`. **Who may read it** is decided from what the run record proves, never from who may run the agent: the person who started the run, when its session ran as them; the agent's owner, for a run that ran as the owner (one the owner started, or a schedule or webhook run on the owner's session); or an Admin (with super admin mode on, a holder of Transcript access in place of an Admin). Anyone else is `403 {code: "run_transcript_forbidden"}`, and so is everyone without that basis when the record cannot prove it (the session was deleted, a person-started run has no starter recorded, or the starter is not who the session ran as). The route still requires the right to run the agent or Admin (an Admin with no run grant addresses the agent by id; a bare slug of someone else's agent is `404 agent_not_found`), chat access (`403 chat_access_denied`), and an agent PAT for this agent (`403 agent_pat_wrong_agent`). Under view-as, a private conversation is `403` too. **`scope`** says what the messages and purchases cover: `turn` — the run's own turn (`turn_id`), which every run started since this change records, chat turns included; `unavailable` — an older run with no turn recorded, where nothing can be attributed to this run with certainty (its session may hold later turns no run row covers), so `messages` and `purchases` are empty. `history` is `exact`, `ambiguous` (`unavailable` scope, or the record cannot prove who the run ran as) or `missing` (the session is gone). `complete` is true once the run's status is final; it says nothing about whether the history is whole. **Messages** are `{id, role, created_at, parts, parts_omitted}`; `parts` is the ordered list of `{type: "text", text, truncated?, original_chars?}` and `{type: "tool", tool_use_id, tool, state, is_error?, approval?, args, args_truncated?, args_original_chars?, result?, result_truncated?, original_chars?}`. A message stored before parts existed comes back as its text followed by its tool calls with no result (`state: "input-available"`). Header values under a key ending in `headers` whose name looks like a credential (`authorization`, `cookie`, `token`, `secret`, `api key`, `password`, `signature`, `payment`) are replaced with `••••••••`, including inside a JSON string, and so is the value of a plain-text `Name: value` header line with such a name (a raw HTTP response, say); nothing else in arguments or results is masked. A turn that was interrupted keeps its interruption notice as a final text part. Limits: text 32,000 characters per part, tool arguments and results 8,000 characters each once serialised (cut to a string with the marker), JSON nested deeper than 20 levels replaced by `"[truncated: depth]"`, 200 parts per message (`parts_omitted`), and about 1,000,000 characters of messages per page — a page that reaches it stops early with `messages_truncated: true` and a `next_cursor` at the next message. `limit` is 1–200 messages (default 50; over 200 is `400 invalid_query`); pass `next_cursor` back as `cursor` (a cursor from another run or another turn is `400 invalid_cursor`). **Purchases** come on the first page only: `{id, state, amount_atomic, amount_usd, network, merchant_origin, reserved_at, resolved_at, refusal}` — never the URL, headers or bodies — at most 200 (`purchases_truncated`); in `turn` scope a purchase recorded without a turn is not listed and is counted in `unattributed_purchases`. Postgres app-state only (typed `501` on DuckDB). Audited as `agent_run.transcript_view` (agent, run, session, `basis` `starter`/`owner`/`admin`, `scope`) and a refusal as `agent_run.transcript_denied`. CLI `agnes agent run show <slug> <run_id> --transcript`, MCP `agent_run_transcript`.

**Why a run ended.** Every run row, list and detail, also carries `end_reason`, `compactions` and `end_detail`. `end_reason` is derived on every read, never stored, and is `null` while the run is `queued` or `running`; otherwise one of `not_started` (`start_deadline_passed`), `waiting_for_input`, `cancelled`, `timed_out` (`wait_exhausted`), `budget_exhausted`, `max_turns`, `context_exhausted`, `error`, `output_truncated`, `refused`, `interrupted`, `background_wait` (the turn ended cleanly while background tasks the agent started were still running), `completed` or `unknown`. First match wins and server-side causes and failures outrank engine signals. `completed` needs affirmative terminal evidence from the engine (a result or finish event with a recognised normal stop); a premature end of stream, a missing terminal event or an unrecognised stop reason is `unknown`, and `completed` says the engine's turn terminated normally, not that the task succeeded. `compactions` is the number of context compactions the engine reported: `null` only for runs recorded before this existed or on a DuckDB-backed instance, `0` for a run whose final record counted none; the kai-agent engine's count comes from the `compacting` activity transitions of its stream. `end_detail` holds only closed vocabularies and counts: `engine`, `local_cause` (`human_input_timeout|cancel_requested|budget_exhausted|run_budget_exhausted|turn_crashed|turn_spend_fuse`; a turn paused by the engine's spend fuse is `budget_exhausted`), `result_subtype`, `stop_reason`, `terminal_reason`, `num_turns`, `is_error`, `api_error_status`, `context_exhausted`, `background_tasks_pending` (`null` when the engine does not track them), `compactions_complete` (false when the run ended without a final count, so `compactions` is a lower bound) and `sandbox_restarts` (how many times the native runner's sandbox crashed and was restarted during the run; `0` when it never did, `null` when it was not recorded, as for runs from before it existed). It never carries message text, tool names or engine error strings, and a session purge clears it (`compactions` stays, like the token columns). Recorded for chat turns on the non-API surfaces, `POST /agents/{slug}/responses` and worker runs on Postgres; the multi-turn session API and a DuckDB-backed instance record nothing and leave the fields `null`.

`POST /api/v1/agents/{slug}/runs/{run_id}/acknowledge` — `200` (the updated run). Marks that a human has seen this run's question or failure. Deliberately does NOT change `status`: acknowledging is about the reader, not about rewriting what the run did, so a failed run stays failed and simply stops asking. Idempotent — a second call is not a second event. A run still `queued` or `running` more than an hour after it started is dismissed as stuck instead (`stuck_dismissed_at` on the run): it stops counting in the badge and the attention `count`, and its own outcome is untouched, so a failure that follows still asks. **Owner only** — the owner's session or PAT, or this agent's own agent PAT: a run asks its owner, so nobody else may say it has been seen. A grantee of a shared agent, admin included, gets `403 {"code": "agent_run_acknowledge_owner_only"}` for a run they started themselves and `404 {"code": "run_not_found"}` for anyone else's.

`POST /api/v1/agents/{slug}/runs/{run_id}/outcome` — record what became of the run's work, days after it ran (autonomous-coding-agents design §G, the retrospective loop). Body `{result: "success"|"failure", kind: "pr_merged"|"pr_closed"|"reverted"|"reopened"|"custom", url?: http(s) URL, note?: str (≤2000 chars)}` → `200` (the updated run, as the detail read, plus `feedback_id` and `turn_id`). Writes two things: a `chat_message_feedback` row on the run's own LAST turn (the newest turn written inside the run's `[started_at, finished_at]` window — a chat-triggered run is one turn of a longer session, so the session's newest turn may belong to a later run) with `user_id="external:<run_id>:<kind>"`, `source="external_outcome"`, `verdict` `up`/`down`, `comment` = `note` (or the `url`), `external_ref` = `url` — which session analysis reconciles right after a person's own thumb and before everything inferred, through the existing late-feedback sweep with no LLM call (see `docs/session-analysis.md` → *Reconciliation*) — and `{"external_outcome": {kind, result, url, recorded_at}}` merged into `outcome_json` (the run's own outcome keys survive). Idempotent per `(run_id, kind)`: a re-report of the same kind updates the same row, even after the session grew a turn. **Owner only** — the owner's session or PAT, or this agent's own agent PAT; another agent's PAT is `403 agent_pat_wrong_agent`, a grantee who may run a shared agent is `403 agent_outcome_owner_only`, anyone else `404`. `409 {"code": "run_has_no_session"}` when the run never reached a conversation turn. `422` for a result/kind outside the vocabulary, a non-http(s) `url`, or an over-long `note`. Postgres app-state only (typed `501` on DuckDB). Audited as `agent.run_outcome.record` (kind, result, session — never the note or URL).

`GET /api/v1/agent-runs/attention?limit=` — `200 {count, data: [...]}`: unacknowledged questions, failures and `needs_attention` runs (finished, but an unattended turn auto-denied a tool call) across every agent the caller OWNS, from runs `/agents/schedules` can show a row for — `trigger_kind` in `src.agent_runs.ATTENTION_TRIGGER_KINDS` (today `schedule` alone; `webhook` and `delegation` join when they record runs and get a row) AND, for a schedule run, a schedule that still exists. A `chat`, `manual` or `api` run that failed did so in front of whoever asked, and a deleted schedule's run has nothing left to pause, edit or open; counting either lit the badge with a number the page could not show. The one query behind the rail's attention badge. It is deliberately NOT at `/api/v1/agents/attention`: `agents_admin` owns that prefix, declares `GET /{agent_id}`, and registers first, so `/agents/attention` would resolve as `agent_id="attention"` and 404 — and the path it has reads better anyway, since "what needs me" spans an owner's agents rather than belonging to any one of them.

`GET /api/v1/agent-runs/recent?since=&limit=` — `200 {since, data: [...]}`: what the caller's own agents did since a moment, the Agents page's "Today" digest. Every run of an agent the caller OWNS that started or finished at or after `since`, newest first, whatever started it except a chat turn. Rows have the same shape as `/api/v1/agents/{slug}/runs`. `since` without a timezone is read as UTC and is clamped to the last seven days; the clamped value comes back as `since`. Scoped to `owner_user_id` like `/agent-runs/attention`, and a person only: an agent's or a sandbox's credential gets `403 {"code": "session_required"}`. REST + web UI only.


`POST /api/v1/agent-runs/{run_id}/cancel` — request a stop of one agent run, by its run id alone (no agent slug). Behind the `agent_run_cancel` switch (default off; `409 {"code": "feature_disabled"}` while off) and Postgres app-state only (typed `501` on DuckDB). Allowed for the person who started the run, the agent's owner for runs under the owner's own permissions (runs nobody started, or the owner started), and an Admin; anyone else, and any agent credential, gets a uniform `404 {"code": "run_not_found"}`, whether or not the run exists. Responses: `200 {state: "stopped", run, payments}` — the run never reached a runner and is closed `cancelled`; `202 {state: "requested", ...}` — it had been handed to a runner, so a stop was signalled and the run counts as stopped only on evidence (the runner's own end of that turn, or a provider-verified teardown of its sandbox). A dispatched run stays `requested` until then, possibly for good on a provider that cannot verify termination (the Kai engine). From the moment the request is recorded, the run's further purchases are refused (`run_cancelled`). `200 {state: "already_cancelled", ...}` — a repeat once the stop was confirmed; a repeat before that is again `202 requested`. `409 {"code": "run_already_finished", run}` — the run finished on its own verified end of turn before the request; a run recorded finished without that proof (an answer settled from the record alone) accepts the request instead and answers `202` with `run.completion_verified: false`, its status and notifications left as they were. `409 {"code": "run_is_chat_turn"}` — a chat turn; use Stop in the conversation. `run` is `{id, status, session_id, dispatched, confirmed, completion_verified}`. `payments` lists what the run's turn bought: `paid` (settled), `remaining_exposure` (signed but not yet settled), `reserved` (each `{count, amount_usd}`), `refused` (a count), and `amounts_visible` — amounts are shown to the person who funded the purchases and to an Admin; everyone else sees `amount_usd: null`. It is shown whatever the wallet switches say. A synchronous `POST /api/v1/agents/{slug}/responses` waiting on a run that is stopped answers `409 {code: "run_cancelled", message, session_id, usage, partial_answer}`, and a background job ends `failed` with the same `code` in `error`. Notifications are delivered at least once (dedupe on `event_id`). Audited as `agent_run.cancel` with the outcome state, never content. CLI: `agnes agent run cancel <run_id> [--json]`. MCP: `agent_run_cancel`.

`POST /api/v1/agent-runs/attention/acknowledge` — body `{schedule_id?: str}` (optional; omitted = everything) → `200 {acknowledged, count}`. Dismisses, in one request, every run the attention feed above lists — or only one schedule's, which is a row's Dismiss on `/agents/schedules`. It reuses that feed's predicate verbatim, so it can only clear what the badge counts; a `schedule_id` that is not yours clears nothing (`acknowledged: 0`) rather than a 404 that would confirm it exists. Runs keep their status (`cleared_by: person`). `count` is the badge's number afterwards, the same field the GET returns. An interactive session only: every PAT (a personal one included) is refused, and there is deliberately no CLI or MCP surface — dismissing is a reader's "I have seen this", and a tool an agent can call would let it silence the notices that exist to reach its owner, all of them at once (the same reason the per-run acknowledge has none). Typed `501` on the DuckDB backend. Audited as `agent_run.acknowledge_bulk`.

Auth on the per-agent routes is `require_agent_runtime_principal` — the same owner-or-runnable-grantee chain every other `/api/v1/agents/{slug}/...` runtime route uses. `/agent-runs/attention` is scoped to `owner_user_id` and requires a real session (an agent PAT is refused with `403 {"code": "session_required"}`): an agent shared TO you surfaces its runs on the agent's own page, but its owner is who gets asked about them.

CLI: `agnes agent runs <slug>` / `agnes agent runs --attention` / `agnes agent run show <slug> <run-id>` (the bare `agnes agent run <slug> <run-id>` still works) / `agnes agent run outcome <slug> <run-id> --result success|failure --kind <kind> [--url] [--note]`. MCP: `agent_runs`, `agent_run_get`, `agent_attention`, `agent_run_report_outcome`. `acknowledge` is REST + UI only by design — see `tests/test_documentation_api_triple_surface.py`'s `_AGENT_RUN_ACK_REASON`.

- /api/v1/agents/{slug}/runs
- /api/v1/agents/{slug}/runs/{run_id}
- /api/v1/agents/{slug}/runs/{run_id}/acknowledge
- /api/v1/agents/{slug}/runs/{run_id}/transcript
- /api/v1/agents/{slug}/runs/{run_id}/outcome
- /api/v1/agent-runs/attention
- /api/v1/agent-runs/attention/acknowledge
- /api/v1/agent-runs/recent

### `/api/v2` — v2 catalog and query APIs

- /api/v2/catalog
- /api/v2/marketplace/skills
- /api/v2/metadata-cache/refresh
- /api/v2/metadata-cache/status
- /api/v2/sample/{table_id}
- /api/v2/scan
- /api/v2/scan/estimate
- /api/v2/schema/{table_id}

### `/api/version` and `/api/welcome` — Instance info

- /api/version
- /api/welcome

### `/api/whats-new` — Product changelog

- /api/whats-new — the product changelog of the running build, as JSON. Same
  parse as the `/whats-new` web page (`app/whats_new.py`): the bundled
  `CHANGELOG.md` plus any pending `changelog.d/` fragments of exactly this
  build. Any authenticated user. Query params: `limit` (max 20; when omitted, every version newer than `since`, or the 5 newest without `since`)
  and `since=<version>` (only versions strictly newer than the given one,
  PEP 440-compared; an unparseable `since` is a 422; a released version
  whose own label doesn't parse is excluded from a `since`-filtered result;
  the pending `__build__` group, when present, is always included), or
  `page=<n>` for one page of the changelog as the `/whats-new` page shows it
  (not combinable with `limit`/`since`; only then does the response carry
  `page` and `total_pages`, which are `null` otherwise). Each entry also carries `headline_html`/`detail_html`,
  rendered by the server's sanitizer, and each section `is_removed`. Also
  `agnes changelog`. Deliberately narrower than the web page: it never mixes
  in the admin-authored news item the page pins on top when that feature is
  enabled — no parity claim with the page's rendered content, product
  changelog only.

### `/api/agnes-features` — Agnes features pages

- /api/agnes-features — the overview of what Agnes can do: the overview page as typed blocks, a summary of every feature page (`pages`), the newest major entries of the timeline (`highlights`) and the edition metadata. Any authenticated user; `404 feature_disabled` while the `agnes_features` switch is off. Each capability carries its editorial `status` and `maturity` plus `availability` for the caller (`on`, `off_admin`, `off_operator`, `not_on_this_instance`), resolved on every request, or `null` when the card has no capability key.
- /api/agnes-features/news — the timeline of what changed, newest first, with the `edition` it comes from (`coverage_start`, `reviewed_through_date`, `reviewed_through_commit`) and the `themes` entries filter by. Entries marked `audience: admin` are an editorial filter, not an authorization boundary. The formal changelog stays at `/api/whats-new`.
- /api/agnes-features/{slug} — one feature page: a header, sections with explicit ids and blocks (`prose`, `capabilities`, `diagram`, `screenshot`, `divider`) discriminated by `type`, and `previous`/`next`. The slug comes from the bundled content only; `overview` and `news` are not pages and answer `404 page_not_found`.

### Config surface & marketplace plugin controls (admin)

- /api/admin/config-surface — read this instance's complete configurable surface: every config knob with its resolved value + source (env/yaml/default), the registered Initial Workspace Template, the registered marketplaces, and `infra_repo_url`. Also exposed as `agnes admin config-surface` and an MCP tool.
- /api/marketplaces/{marketplace_id}/plugins — admin-only: list a marketplace's plugins. Each row includes `admin_disabled`, which drives the `/admin/marketplaces` Details-modal switch and the DISABLED pill.
- /api/marketplaces/{marketplace_id}/plugins/{plugin_name}/disable — admin-only: disable any registered plugin (not just built-ins) instance-wide. The plugin is then hidden from every served and admin surface for all callers — served feed, browse page, my-stack, synthetic served marketplace, the group Access tab's grant UI, and v2 `/skills` — except the Details modal, where it can be re-enabled. Disabling also clears `is_system`.
- /api/marketplaces/{marketplace_id}/plugins/{plugin_name}/enable — admin-only: re-enable a previously disabled plugin. Does **not** restore a previously-cleared `is_system`. The disabled state persists across restarts / sync re-seed until explicitly re-enabled.

The `/api/admin/artifacts/gc` GC trigger is documented above under
`§ /api/artifacts — Artifacts`, alongside `agnes admin artifacts gc` — the
CLI group also
covers `agnes admin artifacts usage` and `agnes admin artifacts transfer
ID --to USER`.


### Chat message length (SR-M21)

`chat.max_message_chars` limits each submitted chat message to 100,000 characters by default. It is a positive integer, editable in `/admin/server-config`, read per call without a restart; invalid saves return `422`. Over-limit WebSocket messages are refused before persistence with an `error` frame whose `kind` is `message_too_long`; the connection stays open. Slack chat ingress uses the same live limit. Telegram notification commands are outside the chat-message limit. Agent jobs rejected after a live-limit change expose `message_too_long`; waiting durable response calls return `422`.

`POST /api/v1/sessions/{session_id}/messages` and `POST /api/v1/agents/{slug}/responses` reject over-limit `input` with HTTP 422 and a validation error of type `message_too_long`. Structured-output instructions count toward the delivered message's limit; if expansion or a concurrent settings change exceeds it at dispatch, the response is HTTP 422 with `detail.code: message_too_long`. Other recognized session sender-limit refusals return HTTP 429 with their reason in `detail.code`. No refused message is persisted. Use file uploads for long documents.


### `/api/upload/local-md` — CLAUDE.local.md upload limit

`POST` accepts at most `upload.local_md_max_bytes` UTF-8 bytes (default
1048576, 1 MiB). The admin setting applies on each request without a restart.
Oversized content is refused before writing, with `422` and
`detail: {error: "local_md_too_large", max_bytes: <limit>, bytes: <size>}`.
The previously saved file is preserved. `GET /api/health` advertises the
current limit in `upload_limits.local_md_max_bytes`; `agnes push` reads it
and skips oversized notes with a warning, including in quiet mode.
The CLI bounds the original file before token redaction. If it cannot read
the live limit, it conservatively uses 1 MiB for that run, which can skip
a file accepted by a higher server limit; retry after the health probe recovers.
Dry-run reports the same file-size skip. The admin save endpoint accepts
only positive integers (excluding booleans), or `null` to restore the default.
Invalid manually edited settings use the default. This content limit does
not impose a global limit on HTTP JSON parsing.
