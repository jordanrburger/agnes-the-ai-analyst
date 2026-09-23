# Artifacts wave 2 — live data, readership, guest proposals — Design

**Date:** 2026-09-22
**Status:** Draft for review — revised after the product owner's answers and a second opinion (GPT Astra, 2026-09-22)
**Builds on:** `docs/superpowers/specs/2026-09-15-publications-design.md` (written under the working name Publications; the feature is now named *Artifacts*; wire names `/api/artifacts`, `agnes artifact …`, `artifact_*`; reader links unchanged) and the direction recorded in #2502 on 2026-09-22.
**Principle:** the simplest version that a product manager can try; every switch is per artifact, off by default.

## 1. Goal

Three additions to an artifact, each independently useful:

1. **Live data.** An artifact can carry named queries over the Agnes catalog that an agent wrote when it authored the document, plus the last results. The document renders from those results and can ask Agnes for fresh ones. This replaces the simple-dashboard use of a BI tool for the common case.
2. **Readership.** The author can see who opened the artifact and when, and have an agent told when something happened to it.
3. **Guest proposals.** A person outside the instance, holding a guest invitation, can submit a proposed version, not only comments — so two people can iterate on one document through their own assistants.

Non-goals: scheduled server-side refreshes without a reader, cross-artifact data sharing, a query builder UI (queries are authored by agents or by hand in the bundle), charts helpers (the document brings its own).

## 2. Live data

### 2.1 What the author decides

| Setting (per artifact) | Values | Default |
|---|---|---|
| `data_mode` | `none` · `shared` · `viewer` | `none` |
| `data_identity` | id of an admin-managed **service account** (users of kind service account, with groups) — required when `data_mode=shared` | — |
| `refresh_min_interval_s` | how often the data may be refreshed at all (author-set cadence, e.g. 3 hours); an earlier request returns the last result with "next refresh possible at …". Applies per artifact in `shared`, per viewer in `viewer` | 3600 |
| `remote_allowed` | whether queries may touch `query_mode=remote` tables | `false` |
| `public_snapshot_allowed` | whether an anonymous or guest reader of a `public`, password-less link sees the stored `shared` snapshot (read-only) | `false` |

- **`shared`** — queries run under the service account. Anyone who can open the artifact may refresh; the result is stored as the artifact's snapshot and every reader sees it. This is the dashboard mode.
- **`viewer`** — queries run as the person looking, with the table access policies (row-level, column masking) bound to that person. The result is shown only to that viewer and never stored for anyone else (use case: a sales dashboard where each rep sees their own rows).
- **Live data are for signed-in readers only.** Only a signed-in reader can refresh, run a query, or see `viewer`-mode results. Public-link readers and guests see query results in exactly one case: the author has turned on `public_snapshot_allowed` (off by default) on a `shared`-mode artifact behind a `public` link with no password, on an instance that allows external access — then they get the stored snapshot, read-only, subject to the audience rule below and to trash and link rotation. Without that opt-in a public link shows the document with its data panels marked "sign in to see the data"; in `viewer` mode there is no fallback at all.
  *Amended 2026-09-23:* the first draft said public-link readers and guests "never see query results" while also allowing the author's snapshot; the wording now matches the implemented opt-in (`app/artifacts/reader_auth.py::public_snapshot_allowed`) and `docs/artifacts.md`.
- **Audience rule on the service account.** The admin marks which groups a service account may serve (`artifact_audience_group_ids`). An artifact backed by that account cannot be shared beyond those groups (the sharing API refuses, `409 audience_exceeded`), and if the admin narrows the audience later the artifact's snapshots are hidden until sharing is inside the audience again. This is the guard against redistributing the account's data.

### 2.2 What the artifact carries

The version bundle gains one object next to `index.html`: `queries.json` —

```
{ "schema": 1,
  "queries": [
    {"name": "revenue_by_region", "sql": "SELECT …", "description": "…", "max_rows": 5000}
  ] }
```

Queries are part of the version (immutable with the content); a new version may change them. `name` is the key the document uses. `sql` is DuckDB-flavoured SQL over catalog ids exactly as `agnes query` accepts; a query naming a remote table is refused at publish time unless `remote_allowed`.

Snapshots live in the object store under `artifacts/{artifact_id}/data/{query_name}.json` (one object per query, overwritten on refresh) and are indexed by a Postgres table:

```
artifact_data_snapshots
  artifact_id, query_name  pk
  object_key, row_count, bytes, columns jsonb
  refreshed_at timestamptz, refreshed_by text (user id or service-account id), version_number int
```

### 2.3 How the document gets the data

The reader host serves a small helper at `/_static/agnes-artifact.js` (vendored, no CDN). The head document response injects it the same way the reader menu is injected, together with a **data token**: a signed, 15-minute, single-artifact token in a `data-token` attribute. The helper exposes one global:

```
Agnes.data("revenue_by_region")   -> Promise<{columns, rows, refreshed_at, stale_seconds, identity}>
Agnes.refresh()                   -> Promise<summary>      // all queries, re-renders via the events below
Agnes.freshness()                 -> {refreshed_at, stale_seconds, mode, can_refresh}
Agnes.onData(fn)                  // fires after load and after every refresh
Agnes.live(intervalSeconds)       // start/stop polling for a fresh snapshot (never below refresh_min_interval_s)
```

Reader-host routes (all under the artifact's share id, all bearing the data token in `Authorization: Bearer`, no cookies needed):

| Route | Purpose |
|---|---|
| `GET /p/{s}/data` | manifest: queries, mode, freshness, whether this caller may refresh |
| `GET /p/{s}/data/{name}` | the stored snapshot (both modes) |
| `POST /p/{s}/data/refresh` | `shared`: enqueue ONE worker job under the service account (deduplicated with a lease; a refresh started for version N never overwrites N+1), respond with the last snapshot + job status, the page polls; `viewer`: run under the viewer's identity, cache the result for that viewer for `refresh_min_interval_s`, never store for others. Refused inside the cadence window (returns the cached result and the next allowed time) |

The token is minted per document response from the viewer's reader context, carries `{artifact_id, version, queries_hash, viewer_user_id|null, share_generation, exp}` and is verified by the data routes; a token from artifact A cannot call B, and a public reader's or guest's token has no identity and gets `403 sign_in_required` from every data route; every data call re-checks the artifact status, share generation and the caller's current access, so trash, link rotation or a revoked grant cut access immediately and the document shows the snapshot. A browser reload just replays the same calls — the stored (or per-viewer cached) result answers immediately, no re-query.

CSP change: `connect-src 'none'` becomes `connect-src <artifacts host origin>` on the head/version documents (the same explicit origin already used for scripts). Everything else in the sandbox policy stays; the data token is the only credential the document has.

### 2.4 Execution and limits

Queries are restricted to read-only catalog SQL: statements touching files, URLs, extensions or table functions outside the allowlist are rejected at publish AND re-validated at execution (authorization is re-resolved every run). Refresh calls the same server-side query path as `POST /api/query` (`app/api/query.py::execute_query`) with the chosen identity, so the catalog guard, access policies, the BigQuery scan cap and the Databricks byte cap all apply unchanged. Per artifact: `max_rows` per query (default 5 000, hard cap 50 000), a refresh rate limit of one run per 10 s per artifact and the existing daily counter table for `refreshes/{artifact}:{actor}/{day}` (default 500). Query timeout and output-byte limits apply per query; cost is charged to the artifact and the executing account as well as the actor. A refresh that fails leaves the previous snapshot in place and reports the error per query; the trusted reader chrome (not the author's script) shows last successful refresh, last error and truncation.

### 2.5 Freshness and the skill

The helper always exposes `refreshed_at` and `stale_seconds`; a bundled skill `artifact-live-data` (built-in marketplace, next to the publisher skill) tells an agent how to write `queries.json`, to render a visible "Data as of …" line and a Refresh control from `Agnes.freshness()`, when to choose `shared` versus `viewer`, and to keep charts re-rendering from `Agnes.onData`. The publisher skill links to it.

## 3. Readership

- Per artifact `readership_enabled` (default `false`, author or manager switches it on; the reader page shows a one-line notice "Reads are recorded" when on).
- Table `artifact_reads (id, artifact_id, version_number, user_id null, guest_id null, read_at, source: page|raw|review)`; one row per reader per artifact per 15 minutes (no per-request spam). Public-link readers without identity are recorded as anonymous counts only.
- Surfaces: a "Readers" panel on the artifact detail (who, last read, version), `GET /api/artifacts/{id}/reads`, `agnes artifact reads ID`, MCP `artifact_reads`.
- Webhooks (the existing hardened delivery module): one event type `artifact.changed` with `{artifact_id, url, kinds: [read|version|comment|proposal]}` and nothing else; the receiver reads details through the API. *Amended 2026-09-23:* the body also carries `event` (the type name, so a receiver shared with other event sources can route it), `ts` (when it happened, for ordering) and `event_id` (unique per delivery, stable across retries, for idempotent receivers) — delivery metadata only; still no content, no reader identity. Registered per artifact by the owner (`POST /api/artifacts/{id}/webhooks`, up to 5), delivered by the worker.

## 4. Guest proposals

A guest invitation gains `may_propose` (default `true`). A proposal never executes queries, inherits no snapshot and cannot change data settings until a manager promotes it; the review shows the `queries.json` diff next to the content diff. The reader host accepts `POST /p/{s}/versions` with the guest header; the version lands as `proposed` with `author_guest_id` set, listed and reviewable like any proposal, promotable by a manager. `/context` documents this so an assistant given the URL knows it can contribute. Nothing else about guests changes (read + comment on that one artifact, expiry, revocation).

## 5. Data model summary (Postgres-only, one Alembic revision)

`artifacts`: add `data_mode`, `data_identity_user_id`, `refresh_min_interval_s`, `remote_allowed`, `readership_enabled`, `share_generation`. `users` (service accounts): add `artifact_audience_group_ids` (jsonb, admin-managed). `artifact_data_snapshots` gains `generation`, `version_number`, `queries_hash`. New tables: `artifact_data_snapshots`, `artifact_reads`, `artifact_webhooks`. `artifact_versions`: add `queries_key` (object key of `queries.json`). `artifact_invitations`: add `may_propose`.

## 6. Surfaces

- REST: `PATCH /api/artifacts/{id}` gains the five settings; `GET/POST …/data/refresh` (author/manager, main origin, for scripts); `GET …/reads`; `GET/POST/DELETE …/webhooks`. Reader host: the three `/data` routes and `POST /p/{s}/versions` for guests.
- CLI/MCP: `agnes artifact data ID [--refresh]`, `agnes artifact reads ID`, `agnes artifact webhook add|list|remove`; `artifact_data`, `artifact_refresh`, `artifact_reads`, `artifact_webhook_add`.
- Web: detail page gets a "Data" panel (mode, identity, interval, last refresh, Refresh now, "store my view as snapshot"), a "Readers" panel, a "Webhooks" panel; the New artifact dialog does not change (data settings are edited after creation).
- Admin: service accounts already exist (`users` of the service-account kind); the admin assigns groups as today. The author's picker lists the service accounts the admin marked `usable_for_artifacts`.

## 7. Security notes

- The document's only credential is the data token: short-lived, artifact-bound, identity-bearing only for signed-in readers, never a session cookie.
- `viewer` mode never writes; `shared` mode writes only under the service account chosen by the author, whose groups the admin controls — an author cannot widen access beyond what that account may read.
- Queries are validated at publish (parse, catalog guard, remote check) so a refresh cannot run a query the author never published.
- Readership is opt-in and visible on the page; anonymous readers are counted, not identified.

## 8. Second opinion (GPT Astra) — what was taken and what was not

Taken: the explicit audience rule on service accounts; no author-snapshot fallback for anonymous readers; worker-driven, deduplicated shared refresh; author-set cadence instead of a free refresh; execution-time re-validation and query allowlist; timeouts, byte limits and budgets charged to the artifact; token bound to version/query hash/share generation with per-call access checks; freshness and errors in trusted chrome; guest proposals inert until promoted; readership disclosed on the page. Not taken: a trusted outer shell with a nested sandboxed frame brokering data (re-introduces the iframe wrapper the product rejected; the token grants nothing the artifact may not do anyway), and the concern that agent-written scripts cannot run (inline scripts are allowed by the policy).

## 9. Delivery

One wave, one PR after #2527 merges: migration + repos → data routes and token → helper script and CSP → settings UI → readership + webhooks → guest proposals → skill → docs, C4, changelog. Verification adds e2e cases: shared refresh stores and serves; viewer refresh is not stored and respects a row policy; public reader cannot refresh; reload does not re-query; a read is recorded once per window; a guest proposal is promotable.
