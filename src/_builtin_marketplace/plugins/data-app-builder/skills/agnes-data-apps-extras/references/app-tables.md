# Writing data from a hosted app — app-owned tables

`server/agnesQuery.ts`'s `declareTable()`/`appendRows()` are the **only**
sanctioned way a hosted app writes data back into Agnes — see SKILL.md § 9
for when to reach for this instead of anything else (including the vendored
`dataapp-development` skill's Keboola storage-access write-back, which this
supersedes). This reference is the mechanics: the schema shape, the two
helpers, reading current state back, the configured limits, and the error
codes a caller must handle.

## Schema JSON shape

A declaration — the REST `PUT` body, `declareTable()`'s arguments, and one
entry of `agnes-config/tables.json` — is the same shape everywhere:

```json
{
  "columns": [
    { "name": "q1", "type": "VARCHAR" },
    { "name": "score", "type": "INTEGER" }
  ],
  "primary_key": ["q1"],
  "description": "Survey answers"
}
```

- `columns`: 1..`tables_max_columns_per_table` (default 200) entries.
- `primary_key`: optional, must be a subset of `columns`. Informational only
  — tables are append-only, so it is never enforced as a uniqueness
  constraint; it documents which column(s) identify "the same respondent" for
  the current-state query below.
- `description`: optional, free text.

**Type allowlist** (exact match, case-insensitive, whitespace-insensitive —
`" decimal( 10 , 2 ) "` canonicalizes the same as `DECIMAL(10,2)`):

```
BOOLEAN, INTEGER, BIGINT, DOUBLE, VARCHAR, DATE, TIMESTAMP, TIMESTAMPTZ, UUID
```

plus parameterized `DECIMAL(p,s)` with `1 <= p <= 38` and `0 <= s <= p`. No
`JSON`/`BLOB`/array/struct types in v1 — store JSON as a `VARCHAR`. Every
value in an appended row must be a scalar (string, number, boolean, or
`null`); a nested object or array is rejected.

**Evolution is additive-only.** Re-declaring an existing table with new
columns is fine (they're added); re-declaring with a type change or a
removed column fails with `schema_incompatible` rather than silently
applying — see the error codes below. Re-declaring an identical schema is a
no-op (`200`, not `201`).

## Name rules and the view budget

- Table name: `^[a-z][a-z0-9_]{0,40}$` — starts with a letter, lowercase,
  digits/underscore after. No leading `_` (that prefix is reserved for the
  three server-injected columns below).
- Column name: `^[a-z][a-z0-9_]{0,62}$`, same shape, one character more
  budget. A `_`-prefixed column name is always rejected
  (`reserved_column`) — it collides with the server-injected columns even
  if the exact name doesn't match.
- The three server-injected columns every declared table carries, on top of
  its own: `_submission_id` (`UUID`), `_submitted_at` (`TIMESTAMPTZ`),
  `_submitted_by` (`VARCHAR`). Never declare or send these yourself.
- The catalog table an analyst actually queries is named
  `app_<slug-with-dashes-as-underscores>_<table>`, and that name must fit in
  **64 characters** (`src/identifier_validation.py`'s catalog-wide budget). A
  declaration that would overflow it is refused with
  `422 table_id_too_long` and the response reports exactly how far over —
  shorten the table name (the app's slug is fixed).

## `agnes-config/tables.json`

Ship this at the repo root to declare schema as code, applied on every
`POST /api/data-apps/{slug}/deploy` (soft-fail: a bad entry is reported in
the deploy response, never blocks the deploy; the file must stay under
256 KiB — a larger one is reported as `tables_file_too_large`, not silently
treated as absent). Soft-fail is deliberate — a config file must never brick
a deploy of an app whose code is fine — so **read the deploy response's
`tables` block** (`agnes app deploy` prints it; MCP `data_app_deploy` returns
it): `status: "error"`, `type_conflict` or `invalid` means the app is about to
serve against a missing or stale table. If the app cannot run without its
tables, call `declareTable()` from the server on startup as well — it is
idempotent, returns the same typed errors, and lets the app refuse to serve
instead of failing on the first `appendRows()`. Re-declaring a table with only
a changed `description` or `primary_key` updates that metadata without
touching the parquet data:

```json
{
  "tables": {
    "answers": {
      "columns": [
        { "name": "q1", "type": "VARCHAR" },
        { "name": "score", "type": "INTEGER" }
      ],
      "primary_key": ["q1"],
      "description": "Survey answers"
    }
  }
}
```

The same file may carry a top-level `data_packages` key, a list of data
package ids the app is built on (up to the limits `parse_data_package_ids`
enforces). Leave the key out and the app's recorded packages stay as they
were; `"data_packages": []` declares none. It is declarative metadata, not an
access grant: sharing the package with the app's readers stays a separate step.
An app with no tables still needs `"tables": {}` next to the key, because the
file's `tables` object is validated before `data_packages` is read. Outside a
deploy, `data_app_set_data_package_ids` sets the same list.

`declareTable()` at startup and `agnes-config/tables.json` at deploy are not
exclusive — use either, or both (the file runs first, at deploy time; a
startup `declareTable()` call for the same table is then just an additive
no-op check).

## The two helpers

Both live in `server/agnesQuery.ts`, use the app's own slug from
`process.env.AGNES_APP_SLUG`, and go through the existing `agnesFetch()` /
`authHeaders()` — the same injected `AGNES_TOKEN` every other Agnes call in
the scaffold uses. Neither needs any wiring beyond importing them.

```typescript
import { declareTable, appendRows } from "./agnesQuery.js";

// Once at startup (or ship agnes-config/tables.json instead — see above).
await declareTable(
  "answers",
  [
    { name: "q1", type: "VARCHAR" },
    { name: "score", type: "INTEGER" },
  ],
  { primaryKey: ["q1"], description: "Survey answers" },
);
```

A form POST handler appending one submission — use `appendRowsFromRequest`
and hand it the inbound request. It derives the identity for you and works in
BOTH data-identity modes: in `owner` mode it forwards the `X-Agnes-Viewer`
assertion (attribution the app owner could forge, not authorization); in
`viewer` mode (`AGNES_DATA_IDENTITY=viewer`) it also forwards the viewer
token, so the write is authenticated AS the viewer and `_submitted_by` is a
verified identity. Never call plain `appendRows(...)` without the viewer
token in viewer mode — `authHeaders` refuses to fall back to the owner token
by design (see SKILL.md § 9 and the Identity section below):

```typescript
import { appendRowsFromRequest } from "./agnesQuery.js";

app.post("/api/submit", express.json(), async (req, res) => {
  try {
    const result = await appendRowsFromRequest(
      "answers",
      [{ q1: req.body.q1, score: Number(req.body.score) }],
      req,
    );
    res.json({ ok: true, rows_written: result.rows_written });
  } catch (err) {
    // `err.message` already carries the upstream status + JSON error code —
    // never re-attach headers or the raw request when logging/responding.
    res.status(502).json({ ok: false, error: String(err) });
  }
});
```

## Identity: who a row is attributed to

- **Owner data-identity mode** (the default): the only credential in the
  container is the owner-scoped `AGNES_TOKEN`. `_submitted_by` is populated
  only if you pass `viewerAssertion` — the app's own `X-Agnes-Viewer`
  request header, forwarded unchanged. It is a signed JWT the proxy already
  attaches to every inbound request and Agnes verifies server-side, but it
  names an identity **the app owner could forge** for their own app (the
  container holds the secret that signs it) — treat it as attribution, not
  authorization. Omit it and `_submitted_by` is left `NULL`.
- **Viewer data-identity mode**: the app instead forwards a short-lived,
  server-signed viewer token as its own bearer credential on the write
  itself, which resolves to a **verified** identity with no forgery surface
  — the strongest guarantee this surface offers.
- A `viewerAssertion` that fails verification (expired, wrong app, signed
  under a rotated secret) fails the whole append with
  `422 invalid_viewer_assertion` — it never silently drops to an anonymous
  row.

## Retries: send an idempotency key

A submit handler that retries (a flaky network, a double-clicked button, a
502 from the helper) would otherwise append the same answers twice under
fresh `_submission_id`s — the server never sees them as the same submission.
Pass `idempotencyKey` (1-128 chars of `[A-Za-z0-9._:@-]`, unique per table)
and a repeated call with the same key **replays** the earlier write instead:
`{ rows_written, part, replayed: true }`, nothing appended. Mint the key when
the form renders (a UUID in a hidden field) or from the submission's own id —
never from the row values.

```typescript
const result = await appendRowsFromRequest("answers", [row], req, {
  idempotencyKey: req.body.submission_id,
});
```

The guarantee is held by the parquet part itself (its filename carries a tag
derived from the key), so it survives a crash between publishing the part and
updating the counters. It lasts until compaction merges the part away — at
least `tables_compact_after_hours` — so a retry hours later is a new write.
A failed append (an error status) leaves nothing behind: the part is
withdrawn when the counter update fails, so retrying is always safe.

## Reading current state (append-only, so "current" needs a query)

Because rows are append-only, "the current answer for respondent X" is the
latest row per key, not a `WHERE` filter. Use `QUALIFY` with the table's
declared `primary_key` (or whatever column(s) identify "the same
respondent" if none was declared):

```sql
SELECT *
FROM app_<slug>_answers
QUALIFY row_number() OVER (PARTITION BY q1 ORDER BY _submitted_at DESC) = 1
```

Drop the `QUALIFY` entirely for the full submission history instead of just
the latest per key.

## Limits (`data_apps.tables_*`, all overridable per instance)

| Key | Default | Meaning |
|---|---|---|
| `tables_max_tables_per_app` | 20 | declared tables per app |
| `tables_max_columns_per_table` | 200 | declared columns per table |
| `tables_max_rows_per_request` | 1000 | rows per `appendRows()` call |
| `tables_max_request_bytes` | 5242880 | 5 MiB — JSON size of one rows request |
| `tables_max_bytes_per_app` | 2147483648 | 2 GiB — soft cap on an app's total parquet bytes: an append is refused when the recorded parquet bytes of all its tables plus the JSON size of the incoming batch would exceed it (approximate by design — the batch's eventual parquet size is only known after the write) |
| `tables_inline_compact_threshold` | 256 | parts before an append triggers inline compaction |
| `tables_max_parts_per_table` | 4096 | hard cap even after inline compaction |
| `tables_compact_after_hours` | 6 | nightly sweep: merge parts older than this |
| `tables_compact_max_bytes` | 4294967296 | 4 GiB — nightly sweep candidate-set cap per table |

A daily scheduler job (06:15) merges old parquet parts per table so
`part_count` doesn't grow without bound between appends — nothing the app
needs to trigger or wait for; it just means a very recent append may take a
moment longer than usual before the table's row/size stats in
`agnes app tables show` fully catch up (the data itself is queryable
immediately).

## Error codes

Every non-2xx response from the tables routes carries a structured
`{"error": "<code>", ...}` detail (never a raw row value). Handle at least:

| Code | When |
|---|---|
| `unknown_column` | an appended row has a key not in the declared schema |
| `invalid_idempotency_key` | `idempotencyKey` is not 1-128 chars of `[A-Za-z0-9._:@-]` |
| `duplicate_primary_key` | `primary_key` lists the same column twice |
| `row_cast_failed` | a value couldn't be cast to its column's declared type |
| `too_many_rows` | more rows in one `appendRows()` call than `tables_max_rows_per_request` |
| `request_too_large` | one append exceeds `tables_max_request_bytes` — checked on the body as received (`Content-Length`) AND on the normalized rows |
| `tables_file_too_large` | `agnes-config/tables.json` is over 256 KiB; reported in the deploy response (distinct from a missing file, which is `skipped`) |
| `tables_quota_exceeded` | too many tables for this app, or too many total bytes |
| `too_fragmented` | a table still has too many parts after inline compaction (`tables_max_parts_per_table`) — retry shortly, after the next compaction sweep |
| `schema_incompatible` | `declareTable()` tried a type change or column removal on an existing table |
| `table_id_taken` | the computed view name collides with a different app's orphaned table |
| `invalid_viewer_assertion` | the `viewerAssertion` passed to `appendRows()` failed verification |

## CLI and MCP equivalents

Every `agnesQuery.ts` call has a CLI and an MCP mirror an analyst or another
agent can use directly against the same tables:

| `agnesQuery.ts` | CLI | MCP |
|---|---|---|
| — (list) | `agnes app tables list <slug>` | `data_app_tables_list(slug)` |
| — (show one) | `agnes app tables show <slug> <table>` | — |
| `declareTable(...)` | `agnes app tables declare <slug> <table> --column name:TYPE ...` | `data_app_table_declare(slug, table, columns, ...)` |
| `appendRows(...)` | `agnes app tables append <slug> <table> --row '{...}' [--idempotency-key K]` | `data_app_table_append(slug, table, rows, idempotency_key=None)` |
| — (delete, owner/Admin only) | `agnes app tables delete <slug> <table>` | `data_app_table_delete(slug, table)` |
