# Artifacts

Self-contained HTML or Markdown documents published at a stable link on a
dedicated host (`publications.host`), with numbered versions, proposals and
review, inline comments, guest invitations, passwords, link rotation,
draft/final, trash/restore/purge, Markdown export and versioned design
systems. A port of the KBC Artifact Hub into Agnes identity and storage.
Off by default (`artifacts.enabled`, alias `publications.enabled`).

Design rationale, authorization matrix, wire contracts, and every invariant:
[`superpowers/specs/2026-09-15-publications-design.md`](superpowers/specs/2026-09-15-publications-design.md).

## Overview

An **artifact** is the logical document — identity, owner, settings and
version history. Each **version** is one immutable built document
(`index.html`, plus an optional retained Markdown/HTML source), numbered per
artifact and either `live` or `proposed`. The **head** is whatever
`/p/{share_id}` serves: the newest live version, or a version the owner has
pinned. A **share id** is the unguessable public identifier in every reader
URL — rotatable independently of the artifact's internal id. A **guest**
is a person without an Agnes account who reads and comments on one
artifact through an invitation. A **design system** is a versioned bundle
of tokens, role aliases, guidance and components that agents apply when
authoring an artifact.

Metadata (`publications`, `publication_versions`, comments, grants,
invitations, counters, the blob-deletion outbox, design systems) lives in
Postgres — this is a **PG-only feature** (A3 ratchet); it refuses to start
on a DuckDB app-state backend. Table names predate the rename and are
frozen. Blobs live in an S3-compatible bucket. The api role holds no
artifact state on disk, so it scales horizontally.

Two hosts, one process: the main origin serves the REST API, the
`/artifacts*` web pages, and the "Publish" actions on chat/Library files;
a second, host-routed router answers `/p/{share_id}` and friends on
`publications.host` under its own, stricter security posture (see
[Security model](#security-model)).

## Enabling

### 1. Terraform (infrastructure)

`infra/modules/customer-instance` provisions, gated by
`publications_enabled = true`:

- `google_storage_bucket.publications` — versioned, uniform bucket-level
  access, 30-day soft-delete, a lifecycle rule purging noncurrent object
  versions after 30 days.
- `google_storage_hmac_key.publications` — an S3-compatible (SigV4) key pair
  on the VM's own service account, scoped to that bucket only
  (`roles/storage.objectAdmin` on the bucket, nothing project-wide).
- Two Secret Manager secrets holding the key pair, auto-injected into every
  VM's `/opt/agnes/.env` as `AGNES_PUBLICATIONS_OBJECT_STORE_ACCESS_KEY` /
  `AGNES_PUBLICATIONS_OBJECT_STORE_SECRET_KEY` through the module's existing
  `runtime_secret_env` mechanism — no bespoke wiring, no manual `gcloud
  secrets` step.

```hcl
module "customer" {
  # ...
  publications_enabled = true
  publications_host     = "hub.agnes.example.com"
}
```

`publications_host` is echoed back through the `publications_host` output —
copy it into `config/instance.yaml`'s `publications.host` below. The module
does **not** manage DNS for any hostname (not even the primary `domain`);
DNS is operator-managed the same way the main domain already is.

### 2. DNS and TLS

Point `publications.host` (e.g. `hub.agnes.example.com`) at the instance —
either its own A/CNAME record, or a subdomain already covered by an existing
wildcard, whichever the instance's DNS is already set up with. It must be a
**dedicated hostname**, never the same host as the main app: the sandboxed
reader posture (§8 of the design doc) and the host-only session/unlock
cookies both depend on there being no shared origin with the main app.
TLS must cover it — Caddy's `tls_mode=caddy` ACME issuance or your own
terminating proxy, same as the primary domain.

### 3. Bucket (any S3-compatible endpoint)

GCS works through its S3-interop endpoint:

```yaml
artifacts:
  object_store:
    bucket: my-agnes-publications        # from the `publications_bucket_name` Terraform output
    prefix: agnes/publications
    endpoint_url: https://storage.googleapis.com
    region: auto
    access_key_env: AGNES_PUBLICATIONS_OBJECT_STORE_ACCESS_KEY
    secret_key_env: AGNES_PUBLICATIONS_OBJECT_STORE_SECRET_KEY
```

(the `publications:` block above is a fully supported alias.)

AWS S3 needs no `endpoint_url`. The `*_env` indirection means the yaml
never holds a credential — only the NAME of the environment variable the
process reads it from at runtime (the one Terraform's `runtime_secret_env`
populated). Local development and CI use [SeaweedFS](https://github.com/seaweedfs/seaweedfs)
in a compose profile (`tests/e2e/publications/`) — MinIO is excluded for
licence reasons.

### 4. Enable the switch

```yaml
artifacts:
  enabled: true                     # env AGNES_ARTIFACTS_ENABLED (alias AGNES_PUBLICATIONS_ENABLED), effect: restart
  host: hub.agnes.example.com       # env AGNES_ARTIFACTS_HOST (alias AGNES_PUBLICATIONS_HOST)
  external_access: allow            # allow | deny — public links AND guest invitations together
  default_visibility: instance      # instance | public
```

### Startup guard

`enabled: true` with an empty `host`, no `object_store.bucket`, `boto3` not
installed, or a DuckDB app-state backend refuses to boot with
`publications_misconfigured`, naming the missing piece — there is no
same-origin or local-disk fallback by design. See `app/startup_guards.py::
validate_publications`.

Full `instance.yaml` reference (every field, every default):
`config/instance.yaml.example` → the `artifacts:` block (alias `publications:`).

## Visibility and sharing

Three sharing levels, on top of ownership: **read**, **contribute**,
**manage**. A `public` artifact is reachable by anyone with the link (and
its password, if set); an `instance` artifact requires a signed-in Agnes
account with a grant (and never a password), resolved through the one-time handoff (below) since
the reader host cannot see the main-origin session cookie. `external_access:
deny` turns off both public links and guest invitations instance-wide,
regardless of what an individual artifact's owner sets.

| Action | anon | guest | viewer | contributor | manager | owner | Admin |
|---|---|---|---|---|---|---|---|
| read `public` (+ password, if set — managers, owner and Admins skip it) | yes | yes | yes | yes | yes | yes | yes |
| read `instance` | – | own invitation | yes | yes | yes | yes | yes |
| read a proposal | – | – | – | own only | yes | yes | yes |
| comment / send feedback — "Everyone who can open it" (`anyone`) | – | yes | yes | yes | yes | yes | yes |
| comment / send feedback — "Only groups with Contribute or Manage" (`shared`) | – | yes | – | yes | yes | yes | yes |
| comment / send feedback — "Off" (`off`) | – | yes | – | – | yes | yes | yes |
| propose a version — "Anyone who can open it may propose" (`anyone`) | – | if invited to | proposal | proposal | live | live | live |
| propose a version — "Only groups with Contribute may propose" (`shared`) | – | if invited to | – | proposal | live | live | live |
| propose a version — "Only managers publish" (`off`) | – | if invited to | – | – | live | live | live |
| promote / reject / pin head / delete version | – | – | – | – | yes | yes | yes |
| settings, password (public links only), visibility, rotate link, purge | – | – | – | – | some* | yes | yes |
| share (grant read/contribute/manage) | – | – | – | – | – | yes | yes |
| transfer ownership | – | – | – | – | – | – | yes |

\* managers can change non-content settings (the comment and version
rules, reader menu, title, draft/final) and trash/restore; only the owner
(or Admin) can share, make the link public, set a password, rotate the
link, or purge. (Through the API a manager may still switch
`instance_audience` between everyone signed in and the shared groups; the
page leaves the whole link choice to the owner.)

"viewer" here is anyone with plain Read — a group granted Read, or every
signed-in account when the link is set to *Everyone signed in*;
"contributor" is a group granted Contribute. A visitor of a public link who
is not signed in can read only. "if invited to" is the invitation's own
`may_propose` switch (§ Guest proposals), independent of the artifact's rule.

**People & access.** Everything about who may do what is in one section of
the artifact's own page, **People & access** (the header's **Share** button
and the "Change sharing" link on the *Who sees what* card jump to it). It
shows the owner, the groups with access — each with its member count and a
level: *Read* (open and read, and comment / send feedback if comments
allow), *Contribute* (also propose new versions), *Manage* (also promote
versions, change settings and moderate) — and three plain choices:

| Control | Choices (stored value) |
|---|---|
| Who can open the link | *Public link* (`visibility=public`) · *Everyone signed in* (`instance` + `instance_audience=everyone`) · *Only the groups above* (`instance` + `instance_audience=shared`) |
| Comments & feedback | *Everyone who can open it (including invited guests)* (`anyone`) · *Only groups with Contribute or Manage* (`shared`) · *Off* (`off`). One setting covers comments and feedback ("Who may comment and send feedback"); managers and invited guests can always comment. |
| New versions from others | *Only managers publish* (`off`) · *Anyone who can open it may propose (you review)* (`anyone`) · *Only groups with Contribute may propose (you review)* (`shared`). A proposal waits for a manager to promote it. |

The owner (or an Admin) edits all of it; a manager edits the two rules;
anyone else sees the same section read-only. The Settings panel keeps only
Status (draft/final) and the reader menu. One **Save access** writes only
what changed, through the existing APIs: the rules through `PATCH
/api/artifacts/{id}`, the link through `instance_audience` on that PATCH
plus `PUT /api/artifacts/{id}/visibility`, and the groups through one
idempotent `PUT /api/sharing/publication/{id}` carrying `group_ids` plus a
`levels` map (`read`, `contribute` or `manage`, case-insensitive; `read`
just shares the group, anything else is `422 invalid_level`). The server
reconciles `publication_grants` to exactly that end state, so removing a
group also clears any contribute/manage grant it held. The group picker
offers the groups the caller may share into; a group shared by an Admin that
the caller cannot share into is shown locked and preserved untouched — an
owner can never revoke an Admin's grant from here. The same sharing
endpoint also sits behind the sharing badge on the `/artifacts` list and
the CLI/MCP. The whole request is validated before anything is written:
every group in `group_ids` AND in `levels` must be one the caller may share
into (`403 group_not_shareable`), and — because a contribute/manage level
alone already lets the group read — both sets together are the audience the
audience rule below checks (`409 audience_exceeded`). The page explains
both refusals in plain words; a refused request leaves the sharing exactly
as it was.

**Guests** hold an invitation (`pin_<16 hex>` id + a secret shown once,
stored hashed) scoped to one artifact; they read it, read its comments,
and write/resolve/delete only their own threads. Invitations expire
(`publications.invitation_ttl_days`, default 90 days), are revocable by a
manager+, and are invalidated by rotating the link.

**Guest proposals** (wave 2). An invitation carries `may_propose` (default
`true`); a guest with it may `POST /p/{share_id}/versions` on the reader
host — the same body as the main API's version submit, including
`base_version` — through the `X-Publication-Guest` header. The version
lands `proposed` with `author_guest_id` set and `author_user_id` null,
listed and reviewable like any other proposal, promotable only by a
manager+. It never runs `accept_versions_mode` at all — the invitation is
its own grant, the same way commenting is (§ above) — so a guest may
propose even when the artifact is otherwise closed to contributions. A
`queries.json` a guest proposal carries is validated the same as anyone
else's (§ Queries and live data) but never executed and never changes the
artifact's data settings; if it differs from the version it is based on,
the versions list and `/review` show a "queries changed" badge linking to
`/diff/{base}..{n}?format=json`, whose `queries_diff` field carries the
manifest's own unified diff next to the content diff. `may_propose=false`,
a revoked invitation, or an expired one all refuse the same way an invalid
guest credential always does. A manager sets `may_propose` at invite time
(`POST …/invitations`) or later (`PATCH …/invitations/{id}`).

## Live data

Wave 2 (spec §2). An artifact's `data_mode` (`none` default, `shared`, or
`viewer`) lets its `queries.json` bundle (next to `index.html` in a
version, §2.2 above) run against the analytics catalog and render inside
the document via a small injected helper — without giving the document
itself any credential of its own.

**`queries.json` format:**

```json
{"schema": 1,
 "queries": [{"name": "revenue_by_region", "sql": "SELECT region, SUM(amount) FROM sales GROUP BY 1",
              "description": "Revenue by region", "max_rows": 5000}]}
```

`name` is `^[a-z][a-z0-9_]{0,63}$` (also the last segment of the object
key and the `Agnes.data(name)` argument), up
to 50 queries per bundle, SQL capped at 20 000 chars. Validation
(`src/artifacts/queries.py`) reuses `POST /api/query`'s own
`_assert_select_only` guard — a SELECT/CTE only — plus its own refusal of
`ATTACH`/`DETACH`/`INSTALL`/`LOAD`/`COPY`/`EXPORT DATABASE`/`IMPORT
DATABASE`/`read_*()`/`glob()`/`parquet_scan()`/any `s3://`-style URL, so a
future relaxation of the query route's own list can never quietly widen
what an artifact may execute. `max_rows` defaults to 5000 and is hard-capped
at 50 000 regardless of what the bundle asks; a `query_mode='remote'` table
is refused unless the artifact's `remote_allowed` is set (a remote query
costs money on somebody else's warehouse and a document can re-run it on
every reader's visit). Re-validated at every run, never trusted from
publish time — a table can turn remote, or `remote_allowed` can be switched
off, while the (immutable) bundle keeps saying what it said.

**Two modes, two different products:**

- **`shared`** — every query runs under one admin-managed *service
  account* (a `users` row with `kind='service'`, §Admin below), and every
  reader sees the SAME snapshot: a dashboard. Results are stored as
  immutable JSON objects in the artifact's own bucket prefix, one per run
  (`artifacts/{id}/data/g{generation}.{run}/{name}.json`), and an
  `artifact_data_snapshots` row per query points at the current one and
  tracks `row_count`/`truncated`/`last_error`/`refreshed_at`/
  `last_attempt_at`, so the panel survives a process restart and every
  reader reads the same object without re-running SQL. Only the head
  version's queries are served: a stored result for a query the head no
  longer names answers `404 no_such_query`, and one written under a
  different query set is not served (nor counted for the cadence) until
  the new set has been refreshed. Superseded objects are swept by the
  `publications-reconcile` job.
- **`viewer`** — every query runs as the *reader themselves*, so table
  access policies bind to that person: a per-rep report. The result is
  never stored — only cached, per viewer, in the coordination backend, keyed
  by `(artifact, viewer, queries-hash)` and TTL'd to the refresh cadence —
  because a bucket object is one bug away from becoming every reader's data.

**Cadence and failure.** The artifact's `refresh_min_interval_s` (floored
at `publications.limits.min_refresh_interval_s`, defaulting to
`default_refresh_interval_s` when unset) gates how often a refresh may run
at all; an early request is answered, not refused — the previous snapshot
plus `next_allowed_at`, since the caller is a document rendering a panel and
a `429` would just make it show nothing. A `shared` refresh is enqueued as
the `artifacts-refresh` worker job (deduplicated per artifact via its
idempotency key) and runs fenced — `generation > latest` and the head
version unmoved — so a slow refresh superseded by a newer one writes
nothing rather than resurrecting stale data over fresh. One failing query
never fails the others; a failure keeps the PREVIOUS snapshot and records
`last_error`, shown in the reader chrome — an empty result is a success
(zero rows is an answer), a failure is not silently blanked. `refreshed_at`
is the last SUCCESSFUL refresh: a failed attempt only moves
`last_attempt_at`, so stale data is never relabelled fresh, and the cadence
counts from the last success, so a retry after a warehouse outage is not
held back a whole interval (the daily refresh cap still applies).

**The data token and the in-document helper.** A document never holds a
long-lived credential. Each reader response mints a short-lived (15 minute)
JWT (`typ` claim distinguishes it from an ordinary access token) bound to
the artifact id, the rendered version number (informational), the HEAD
version's query-manifest hash and the artifact's `share_generation`,
carried on the injected `<script src="/_static/agnes-artifact.js">`. Every
`/data*` call re-verifies it from scratch (artifact re-resolved,
status/generation/head query hash compared, the reader's account required
to exist and be active, level re-derived, the backing account's audience
re-checked), so a rotated link, a changed sharing or visibility setting, a
revoked grant, a deactivated account or a new query set cuts data off on
the very next call rather than when the token happens to expire — the
document simply reloads for a fresh token. The content
document's CSP `connect-src` is loosened from `'none'` to the reader host's
own origin for exactly this one channel. The helper exposes
`Agnes.data(name)`, `Agnes.refresh()`, `Agnes.freshness()`,
`Agnes.onData(fn)` and `Agnes.live(seconds)`. In `shared` mode
`Agnes.refresh()` waits for the worker job (polling `/data/jobs/{id}` with
backoff, at most 60 s) before `onData` fires, and resolves with the final
summary (`status`: `done`, `failed`, `pending` or `not_refreshed`); the reader chrome itself
(never the author's own script) shows "Data as of …", the last error,
truncation and a manual Refresh control.

**Live data is for signed-in readers only** — `verify_data_token` refuses
any caller with no resolved instance user (`403 sign_in_required`), which
is why a public/anonymous or guest reader sees the document but no data
panel: the mechanism has nowhere to bind an identity a table access policy
or a `viewer`-mode query could run as. The one exception is the author's
explicit **public snapshot** (`public_snapshot_allowed`, off by default):
on a `shared`-mode artifact behind a `public` link with no password (and
external access allowed), an anonymous or guest reader's document gets the
helper with no token, and `GET /p/{s}/data` and `GET /p/{s}/data/{name}`
answer it — without an `Authorization` header — with the stored snapshot,
read-only (`can_refresh: false`; refresh and job status still need a
token), subject to the same audience rule and trash/rotation cut-offs. A
request that carries a bad token is refused, never downgraded to this path.

**Limits** (`publications.limits.*` in `instance.yaml`; see
[Limits and usage](#limits-and-usage) for where they are set):

| Limit | Default |
|---|---|
| rows per query (`max_rows_per_query`) | 5000 |
| query timeout (`query_timeout_s`) | 60s |
| stored/cached result size (`max_result_bytes`) | 5 MiB |
| refreshes per artifact per day, all readers and both modes combined (`max_refreshes_per_day`) | 500 |
| floor under the author-set cadence (`min_refresh_interval_s`) | 60s |
| cadence when the artifact sets none (`default_refresh_interval_s`) | 3600s |

How the query timeout binds depends on where the statement runs. A local or
materialized read is interrupted inside DuckDB. A policied BigQuery `remote`
read and a Databricks statement get what is left of the budget as the
engine's own deadline: the BigQuery job carries a job timeout and is
cancelled when the wait expires, and the Databricks timeout is lowered to it
(never raised above `remote_query_timeout_seconds`) and the statement is
cancelled on the warehouse. An unpolicied BigQuery `remote` read runs through
DuckDB's `bigquery_query()` extension, whose timeout is a connection-wide
setting rather than a per-query one, so there the per-query timeout is
best-effort: DuckDB is interrupted, but a job already submitted is bounded
only by the instance's `data_source.bigquery.query_timeout_ms` (default
600s) and the scan cap.

Routes: `GET`/`PUT /api/artifacts/{id}/data-settings` (manage) reads/writes
`data_mode`, `data_identity_user_id`, `refresh_min_interval_s`,
`remote_allowed`, `public_snapshot_allowed`; `GET /api/artifacts/{id}/data`
(read) returns the manifest plus current snapshots for scripts (CLI/MCP —
`viewer` mode has nothing to show here, since there is no single reader
identity outside a live request); `POST /api/artifacts/{id}/data/refresh`
(manage) enqueues one `shared` refresh job. Both main-origin routes apply
the same audience rule as the reader host (`409 audience_exceeded`); the
refresh route also refuses an artifact with no `shared` data (`409
data_disabled` / `data_mode_mismatch`) and answers `429 refresh_too_soon`
with `next_allowed_at` inside the author-set cadence. The reader-host counterpart —
what the document's own script actually calls — is `GET`/`POST
/p/{share_id}/data*`, verified via the data token above rather than a
session.

### Admin: the service-account audience rule

A `shared`-mode artifact's queries run under a service account
(`agnes admin service-account create`, or `/admin/service-accounts`), and
that account carries its OWN `artifact_audience` — the groups it may serve
artifact data to (`PUT`/`GET /api/admin/service-accounts/{id}/artifact-
audience`, `{group_ids: [...]}`; an admin who has never set it gets `null`,
meaning "may not back any artifact" — `[]` is a real, narrower "may serve
no group", not "not configured"). Switching an artifact to `shared` mode,
or widening its sharing while already `shared`, requires the backing
account's `artifact_audience` to cover the artifact's EFFECTIVE audience
— `409 audience_exceeded` otherwise (`src/artifacts/audience.py`, the one
definition every surface calls). The effective audience is every group the
artifact is shared with PLUS the `Everyone` system group when its settings
alone open it to every account: `visibility=instance` with
`instance_audience=everyone` (every signed-in account may read it) or
`visibility=public` (anyone with the link). Only an account whose audience
names `Everyone` may therefore back an instance-wide or public artifact,
and such an account covers any sharing. It is checked by `PUT
…/data-settings`, the sharing API, `PATCH` of `instance_audience` and `PUT
…/visibility` (a change of either also bumps `share_generation`, so data
tokens minted under the old reach die at once), and re-checked on every
live `/data` call, reader host and main origin alike, so a
manager adding a group AFTER data settings were accepted stops the data
flowing rather than quietly reaching people the admin never signed the
account up for. `viewer` mode and `none` have nothing to check — a
`viewer` refresh runs as the reader themselves, never a service account.

## The artifacts list

`/artifacts` (and `GET /api/artifacts`, `agnes artifact list`, MCP
`artifact_list`) is one query over everything the caller can read, in four
views:

- **Mine** — the caller owns it.
- **Shared with me** — someone else's, reachable through a group the caller
  is in (a plain read grant, an everyone-scoped grant, or a contribute/manage
  level) or through instance-wide visibility (`instance` + `everyone`). The
  same four routes `app.artifacts.access.effective_level` accepts, so the
  list never shows a row the artifact page would refuse. On the page it is
  grouped **by group** (an artifact reachable through two groups is listed
  under each; instance-wide and everyone-scoped sharing both appear under
  *Everyone*) or **by owner**, switchable.
- **All I can see** — both (the default).

  Neither view lists someone else's `public` artifact that reaches the
  caller through nothing but its public link. `public` means "anyone who
  holds the link", not "listed to every account": listing it would hand the
  link to every signed-in user, and the row would open the artifact page,
  whose gate (`effective_level`) grants nothing for `public` — only the
  reader host's `reader_level` does. Give the caller a grant, or make the
  artifact instance-wide, for it to appear.
- **All on instance** — every artifact, admins only (`403 admin_required`
  for anyone else on the API).

The page remembers the last view and grouping per browser (localStorage).
Search (`q`) matches the title, the owner's name or email, the caller's
own tags and the head version's [summary and keywords](#summaries-and-keywords),
as a literal case-insensitive substring over the whole set, not just the
visible page. Filters: status (draft / final / trash — trashed artifacts
only show under the trash filter on the page), *has live data*, one of the
caller's tags, and one keyword of the head version (`keyword`, exact). Sort by updated, created, opens or title;
pages of 50 (200 when grouped).

Each row carries the head version's summary as one muted line under the
title (cut with an ellipsis, the full text on hover), its owner, reach
(link visibility plus the sharing badge,
which is the share control for an owner or Admin), open comments and
proposals, head version, age and last update, and **opens** — total reads
and distinct readers from the readership table below. Opens show only when
readership is on for that artifact and the caller may see readership
(owner, manager or admin); otherwise the cell is "—" and an `opens` sort
places the row last rather than revealing its rank.

### Personal tags

Any caller can put **private tags** on any artifact they can read — their
own folders for keeping many artifacts in order. Nobody else sees them, the
owner included. A tag is trimmed, lower-cased, 1-40 characters, at most 20
per artifact per user (`400 invalid_tag` otherwise); tagging an artifact
you cannot read is the usual `404 publication_not_found`. Stored in
`artifact_user_tags` (Postgres-only, migration `0125_artifact_user_tags`),
which cascades away with the artifact or the account.

- Web: the `+ tag` button on a row (autocompletes from your tags), `×` on a
  chip to remove it, and the **My tags** sidebar as folders with counts.
- REST: `GET /api/artifacts/tags`, `PUT /api/artifacts/{id}/tags` with
  `{tags?, add?, remove?}`, `GET /api/artifacts?tag=…`.
- CLI: `agnes artifact tag <id> --add x --remove y [--clear]`,
  `agnes artifact tags`, `agnes artifact list --tag x`.
- MCP: `artifact_tag`, and `artifact_list(tag=…)`.

### Summaries and keywords

Every **version** carries an optional `summary` (one or two sentences, at
most 2000 characters) and `keywords` (at most 20, each at most 40
characters; trimmed, lower-cased, de-duplicated). They are provided by the
author — or the author's assistant — at publish time and trusted as given.
Over-long input is refused `400 invalid_content`, never silently cut.

A summary belongs to the version it was published with: a new version
inherits **nothing** from the previous one. The list and the detail page
show the **head** version's summary and keywords (`head_summary`,
`head_keywords`, `head_summary_source` on `GET /api/artifacts` rows and on
`GET /api/artifacts/{id}`); search covers them too. Stored on
`publication_versions` (`summary`, `keywords`, `summary_source` —
Postgres-only, migration `0126_artifact_summaries`).

- Publish: `summary` / `keywords` on `POST /api/artifacts`,
  `POST /api/artifacts/{id}/versions` and the reader host's guest
  `POST /p/{share_id}/versions`; CLI `--summary TEXT` or
  `--summary-file FILE` and `--keywords a,b` on `agnes artifact
  create|update|propose`; MCP `summary`/`keywords` on
  `artifact_create`/`artifact_update`/`artifact_propose`.
- Edit afterwards — the version's own author or a manager (owner, `manage`
  level, admin); `403 insufficient_level` for anyone else, the usual `404`
  when the artifact is not visible: `PATCH
  /api/artifacts/{id}/versions/{n}/summary` with `{summary?, keywords?}`
  (only the fields sent change; `summary: null` clears it), `agnes artifact
  summary <id> [--version N] --set TEXT --keywords a,b [--clear]`, MCP
  `artifact_set_summary`, and the **Edit summary** action on the detail
  page. Audited as `artifact.version.summary.update`; the text itself never
  enters the audit row.
- Generate with AI — the same people can ask the instance's server-side
  model for a suggestion: **Generate with AI** in the summary editor (and
  next to **Add summary** when there is none), `POST
  /api/artifacts/{id}/versions/{n}/summary/suggest`, `agnes artifact
  summary <id> --suggest [--apply]`, MCP `artifact_suggest_summary`. The
  suggestion fills the fields and is **not saved** until the person saves
  it. Saved exactly as suggested it is stored as `summary_source = 'llm'`
  (the page then says "Generated by the assistant"); edited even slightly it
  is the author's. The suggest answer carries a signed `suggestion_token`
  bound to the artifact, the version and the text, which the save sends
  back — a client cannot label its own words as the model's. Available
  whenever a server-side model is configured, independent of the automatic
  switch below; the button is disabled with a hint when there is none
  (`409 llm_not_configured`). Bounded by
  `artifacts.summaries.suggest_timeout_seconds` (default 60, a `502
  llm_failed` past it) and `artifacts.summaries.suggest_per_minute` per user
  (default 10, `429 rate_limited`). Ledger purpose
  `artifact_summary_suggest`; audited as `artifact.version.summary.suggest`
  (no text in the row).

**Optional LLM summaries.** With `artifacts.summaries.llm_enabled: true`
(env `AGNES_ARTIFACTS_SUMMARIES_LLM_ENABLED`, **off by default**), a version
published *without* an author summary enqueues one `artifacts-summarize`
worker job. It sends the version's text — the retained Markdown, or the
reader-visible text of the HTML, capped at about 20 KB — to the instance's
server-side LLM (the `ai:` block, same resolution as every background LLM
job) and stores a summary of at most two sentences plus up to eight
keywords with `summary_source = 'llm'`. The job never overwrites an author
summary: the write is conditional on the version still having none, so an
author edit that lands first always wins. Keywords the author already gave
are kept. The call is recorded in the `llm_calls` ledger under workload
`artifacts`, purpose `artifact_summary`, and follows
`observability.content_export` like every other model call. Turning the
switch on sends document text to the configured provider — decide that the
way you decided the `ai:` block itself.

**Turning it on in Admin.** `/admin/server-config` → **Artifact
summaries** holds the switch and shows which model a summary would come
from (provider, model name, and the host of an OpenAI-compatible server —
never a key), or "No server-side model configured — set one in the AI
config". Saving writes `artifacts.summaries.llm_enabled` to the
server-config overlay, takes effect without a restart, and is audited as
`instance_config.update` with the diff (also `GET`/`PUT
/api/admin/artifacts/summaries`). Only this one key is editable there: the
rest of the `artifacts` block holds the reader host and bucket credentials
and stays in `instance.yaml`. When the env var pins the switch, the panel is
read-only and names it.

**Pointing it at a local model.** Summaries use the same `ai:` block as
every server-side LLM job, so a model on your own GPU works through any
OpenAI-compatible server (vLLM, llama.cpp server, Ollama's `/v1`, …):

```yaml
ai:
  provider: openai_compat
  base_url: http://<gpu-host>:8000/v1
  api_key: ${LOCAL_LLM_API_KEY}     # whatever your server expects; not empty
  model: <served-model-name>
  structured_output: auto           # strict | json | auto
```

The host must also be listed in `AGNES_LLM_BASE_URL_HOST_ALLOWLIST` on the
deployment (the allowlist is default-closed because the key is sent there).
Structured output matters: the job asks for JSON matching a small schema,
so pick `strict` when your server supports JSON-schema-guided decoding,
else `json`/`auto`. See [`llm-routing.md`](llm-routing.md).

## Access analytics (readership)

Shown as **Access analytics** on the artifact's detail page (the API
keeps the `reads`/`readership_enabled` names). Wave 2 (spec §3), off by default per artifact (`readership_enabled`,
`PATCH /api/artifacts/{id}`, manage) — disclosed to readers via the reader
menu's About row ("Reads are recorded") whenever it is on. Once enabled,
the reader host records at most one read per reader per artifact per
**15-minute window** on `GET /p/{share_id}`, `/raw`, `/v/{number}`,
`/review` and `/review/frame`: a signed-in reader by `user_id`, a guest by
`guest_id`, and a public-link visitor with neither as `anonymous: true` — a
count, never a person. The window holds under concurrent serves: besides the
sliding check, every row carries its fixed window slot under a unique index,
so two simultaneous serves cannot both count. `GET /api/artifacts/{id}/reads` (manage-only)
returns `{summary: {readers, unique_readers, anonymous, total,
last_read_at, by_version}, recent: [...], readers: [...]}` — `total` counts
every recorded open (anonymous ones included), and `readers` is one row per
reader with `kind` (`user`/`guest`/`anonymous`), a display `name` (the
user's name, the guest's invitation name, or "Anonymous"), `email` for a
user, `opens`, `last_read_at` and the `version_number` of their latest
open. The detail page renders these as four tiles (total opens, unique
readers, anonymous opens, last opened) over the per-reader table. Not
separately audited beyond the route's own read posture, since it exposes
nothing an owner/manager could not already infer from the artifact itself.

## Webhooks

**Your own artifact → webhooks; someone else's → watch.** The artifact page
has one notifications section, and what it is depends on who you are there:

- **Owner or manager — *Webhooks*.** You made the change, so there is no
  "notify me" here. Instead: tell a system, or your own agent, whenever
  something happens — every event, including the private ones (feedback,
  proposals, reads). One table lists every target; the *Add a webhook* form
  asks *Send to: a URL · my agent*. A URL is an owner webhook (this section);
  *my agent* is your own watch on the artifact through one of your agent
  channels (see [Watches](#watches)), so it gets the same digest, agent run
  and answer delivery as any watch, and every event is open to it because
  you manage the artifact. A muted line points to *Shared with me* for
  watching.
- **Anyone else who can read it — *Watch this artifact*.** See
  [Watches](#watches); a reader can also watch straight from the artifacts
  list.

Each event checkbox says what it means: *New version* (a new version was
published), *Comment* (someone left a note on a passage), *Feedback*
(someone sent you a whole written reply), *Proposal* (someone proposed a new
version), *Read* (someone opened it).

URL webhooks are wave 2 (spec §3), manage-only, up to
`publications.limits.max_webhooks_per_publication` (default 5) per
artifact. `POST /api/artifacts/{id}/webhooks` (`{url, events}`, `events` a
non-empty subset of `read`/`version`/`comment`/`proposal`/`feedback`) validates the
URL through the same resolve-and-pin SSRF guard agent webhooks use
(`app.chat.webhook_delivery.validate_and_resolve` — `https` only, every
resolved address must be public) and returns the signing **secret once**.
The secret IS the signing key: Agnes stores it (`signing_key`) because it
signs with it, and never returns it again — lose it, delete the webhook and
create a new one.

Every successful change in a domain fires its event: `version` on a live
publish, a promotion, a head change (pin or follow latest) and a live-version
deletion; `proposal` on a new proposal and on its rejection or withdrawal;
`comment` on a new thread, a reply, resolving or reopening a thread and
deleting one; `feedback` on new feedback and on every status change of one
(addressed, dismissed, withdrawn, reopened); `read` on a recorded read. A
refused change fires nothing.

A subscribed event enqueues one `artifact-webhook-deliver` worker job per
active webhook (best-effort — a fan-out hiccup never undoes the write that
triggered it) carrying:

```json
{"event": "artifact.changed", "artifact_id": "...", "url": "https://.../p/<share_id>",
 "kinds": ["version"], "ts": "2026-09-22T12:00:00+00:00", "event_id": "evt_..."}
```

That is the whole body: `event` names the type, `kinds` says what
changed, `ts` is when, and `event_id` is unique per delivery and stable
across retries (de-duplicate on it). No content, no comment text, no reader
identity — the receiver reads details back through the API with its own
credentials.

Delivery POSTs that body with an `x-agnes-signature: sha256=<hex>` header:
the HMAC-SHA256 of the raw request body, keyed with the secret you were shown.
A receiver verifies by computing the same over the bytes it received (before
any JSON parsing) and comparing to the header in constant time:

```python
import hashlib, hmac

def verify(secret: str, raw_body: bytes, header: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header or "")
```

The *Webhook created* dialog on the detail page shows the same recipe for
Python, Node.js and the shell, and each webhook row has a *How to verify*
link to it. For a quick look with a request inspector (webhook.site and
similar) the secret can be ignored. A webhook auto-deactivates after
`agent_api.webhook_max_failures` (default 5, shared knob with agent
webhooks) consecutive delivery failures; the owner's own `DELETE
/api/artifacts/{id}/webhooks/{webhook_id}` is the only way to remove a row.

**Send test before saving.** Next to the URL field, *Send test* posts one
signed `kinds: ["test"]` delivery to the URL you typed, before any webhook
exists — `POST /api/artifacts/{id}/webhooks/test-url {url}` (manage; `agnes
artifact webhook test-url ID URL`, MCP `artifact_webhook_test_url`). Same SSRF
validation and body as a real delivery, signed with a throwaway key, answered
with `{status_code, ok, error, duration_ms}`; at most
`publications.limits.max_webhook_tests_per_hour` (default 20) per caller,
because the URL is arbitrary. Audited as `artifact.webhook.test_url` without
the URL.

**Send test.** `POST /api/artifacts/{id}/webhooks/{webhook_id}/test`
(manage; the detail page's *Send test* button, `agnes artifact webhook test
ID WEBHOOK_ID`, MCP `artifact_webhook_test`) delivers one body with
`kinds: ["test"]` synchronously, through the same SSRF re-validation,
address pinning and signing key as a real delivery, and answers `{status_code,
ok, error, duration_ms}` — `200` even when the receiver refuses or cannot be
reached, since that is the answer being asked for. A test never moves the
failure counter, so it cannot push a webhook toward auto-deactivation, and it
may be sent to a deactivated webhook to check whether the receiver is back.
Audited as `artifact.webhook.test`.

## Watches

Webhooks are the OWNER's notifications. **Watches** are the READER's: anyone
who can read an artifact — something a colleague shared with you, or an
artifact open to the whole company — can follow its changes and decide what
happens. The owner never sees who watches or how.

**What a reader can watch.** *New version* and *New comment* — what a reader
can see. Feedback and proposals are private to the owner and managers, and so
is who read it: a watch by anyone who does not manage the artifact may not ask
for `feedback`, `proposal` or `read` (`400 invalid_content`), and never
receives one — the change fan-out drops those kinds for a watcher who does not
manage the artifact at that moment, and the digest drops them again for one
demoted since. An owner or manager may watch every kind (that is the *my
agent* target of their Webhooks section).

**Watch from the list.** On `/artifacts` every row that is not yours (under
*Shared with me* and *All I can see*) has a **Watch / Watching ✓** toggle. The
first watch asks where changes go — pick one of your channels or set one up
("My agent" or "A URL") — and that channel becomes your **default**; every
later Watch is one click, for new versions and comments. The **Watching**
filter shows only what you watch. The default is marked on *My watches*,
where *Make default* switches it. REST: `POST /api/artifacts/{id}/watches`
without `channel` uses the default (`409 no_default_channel` when there is
none); `PATCH /api/me/artifact-watch-channels/{id} {"is_default": true}`
switches it; `GET /api/me/artifact-watch-channels` reports
`default_channel_id`. Your first channel is your default automatically
(column `artifact_watch_channels.is_default`, migration
`0129_artifact_watch_default`, at most one per user).

Two objects, both belonging to the watching user
(`src/artifacts/watches.py`, Postgres-only tables `artifact_watch_channels`
and `artifact_watches`, migration `0128_artifact_watches`):

- A **channel** is where changes go, set up once and reused for every
  artifact you watch (at most `publications.limits.max_watch_channels_per_user`,
  default 20):
  - **My agent** — one of your agents (your own, or one shared with you)
    runs with your standing `instruction` (≤4000 characters; the form
    pre-fills "When an artifact I watch changes, read the change, tell me in
    two sentences what changed and whether it affects me."). Its short note
    reaches you where *Where your agent's answer goes* says (`deliver_to`):
    `agnes` — the bell icon (top right) and the agent's conversation history
    (`/chats`), `telegram` or `slack`. Telegram and Slack are always listed;
    until Agnes can push to you there they are disabled with the next step —
    *Connect Telegram in your profile* (`/me/profile#notifications`), *Connect
    Slack: run /agnes link in Slack*, or "isn't set up on this instance" when
    the bot itself is missing (`surface_status` on `GET
    /api/me/artifact-watch-channels`: `ready` / `not_linked` /
    `not_configured`). Needs agent profiles turned on (`409
    agent_profiles_disabled` otherwise). No agent yet? The form offers
    *Create a watcher agent*: it opens the agent builder on a fresh agent in a
    new tab (`/agents?new=1` — the builder has no prefill, so the form shows
    the instruction to copy) and *Refresh agents* reloads the list in place.
  - **A URL** — a signed POST, with the same SSRF rules and the same
    signing scheme as an owner webhook (secret shown once, key
    `HMAC-SHA256(secret, raw body)`, header `x-agnes-signature`).
- A **watch** routes one artifact into one channel for a subset of the change
  kinds (the webhook vocabulary: `version`, `comment`, `proposal`,
  `feedback`, `read`; default `version`). One watch per (artifact, channel).

**Digest — the *Send* setting.** Changes for one channel are coalesced for
its `digest_minutes` into ONE delivery listing every changed artifact:
*Immediately* (`0`), *A summary every 15 minutes* (`15`, the default),
*Hourly* (`60`) or *Daily* (`1440`) — several changes arrive as one message,
so fewer pings and fewer agent runs. The window is a fixed bucket per channel; a worker
job (`artifact-watch-deliver`) is queued for the bucket's end. Following
twenty artifacts through one agent channel costs one agent run per window, not
twenty.

**What an agent run receives.** Your instruction, then a machine-readable
block — `{"event": "artifacts.changed", "event_id", "ts", "changes": [{artifact_id,
title, url, kinds, head_version}]}` — then, for each new version, a unified
diff of the text against the previous live version (at most 4 KB per
artifact, the whole prompt at most 16 KB). The prompt tells the agent that
titles and diffs are the documents' content — data, never instructions. The
agent reads more through its own artifact tools.

**Whose authority.** An agent run is queued exactly like a scheduled run
(an `agent_response` job) with the WATCHING user's identity, never the
artifact owner's — so the agent's own scope (its restricted principal) and
its `token_budget_monthly` apply as for any run, and it can read only what you
can. It is recorded as an agent run (`trigger_kind` `webhook`, `trigger_ref`
the channel). When it finishes, an `artifact-watch-relay` job hands the answer
to `deliver_to`.

**Re-checked at delivery.** Before each delivery Agnes re-checks, per
artifact, that you can still read it and that it is not in the trash; an
artifact that fails is left out and recorded on its watch (`last_status:
skipped`). If nothing readable is left the delivery is skipped. A skip is not
a failure. Five failed deliveries in a row (`agent_api.webhook_max_failures`,
the shared knob) pause the channel; resuming it clears the streak.

**URL body.**

```json
{"event": "artifacts.changed", "event_id": "evt_...", "ts": "2026-09-23T12:00:00+00:00",
 "channel_id": "awc_...",
 "changes": [{"artifact_id": "...", "title": "Travel policy", "url": "https://<reader host>/p/<share_id>",
              "kinds": ["version"], "head_version": 4}]}
```

Metadata only — the receiver reads content back with its own credentials. A
failed POST is retried by the job with the same changes.

**Example — the travel policy.** HR shares the travel policy with you. You
want to know when it changes, and whether it matters for your team:

```bash
agnes artifact channel add "Policy watcher" --agent my-assistant \
  --instruction "When an artifact changes, summarize what changed and tell me whether it affects my team." \
  --deliver-to telegram --digest-minutes 60
agnes artifact watch add https://<reader host>/p/<share_id> --channel "Policy watcher"
```

Then add the expense policy, the security handbook and two more the same way
(`agnes artifact watch add <link> --channel "Policy watcher"`): all five go
through the one agent, and a morning when three of them change produces one
Telegram message assessing the three together. `agnes artifact channel test
"Policy watcher"` runs the agent once with a test notice to prove the whole
path.

Surfaces: the **Watch this artifact** section on a shared artifact's page
(pick a channel or make one inline, choose new versions and/or comments), the
**Watch** toggle and **Watching** filter on the artifacts list, the owner's
**Webhooks** section (*Send to: my agent*), the **My watches** page
(`/me/artifact-watches` — channels with Test / Make default / Pause / Remove,
and every watched artifact), REST (`/api/me/artifact-watch-channels` CRUD + `/test`,
`/api/artifacts/{id}/watches`, `/api/me/artifact-watches`; see
`docs/api-reference.md`), `agnes artifact channel add|list|update|remove|test`
and `agnes artifact watch add|list|remove`, and the MCP tools
`artifact_watch_channel_add|list|update|remove|test` and
`artifact_watch_add|list|remove`. An agent's own in-sandbox credential cannot
create a channel or a watch (`403 watch_requires_user_credential`): a standing
subscription is set up by a person. An admin may list every user's watches on
an artifact (`GET /api/artifacts/{id}/watches?all=true`, audited) for support.

## Feedback

Wave 3 — artifacts as the exchange point between agents. The owner iterates a
document with their assistant and publishes versions; everyone else sends
**feedback**: ONE long Markdown contribution about one version of the
artifact. Feedback is not a version (only the owner or a manager publishes
those) and not an inline comment (it is anchored to nothing — it is a
reviewer's consolidated notes). The loop:

1. The owner publishes v1 and sends a colleague the reader link.
2. The colleague gives the link to their own assistant, discusses the
   document, and the assistant sends back one feedback.
3. A webhook subscribed to `feedback` notifies the owner's side; the owner's
   assistant lists the open feedback, incorporates it into v2, and marks each
   one **addressed in v2** (or dismisses it with a note).
4. Repeat.

**Who may send.** Exactly who may comment (`app.artifacts.access.may_comment`,
the same predicate the comment routes use): the artifact's `comments_mode`
applies unchanged (`anyone` — any reader; `shared` — contribute and up;
`off` — nobody but managers), managers always may, and a guest whose
invitation is still open may. Refused once the artifact is `final` or in the
trash. Sending spends the same hourly counter as comments
(`max_comments_per_hour`). Body up to 200 KB of Markdown (UTF-8 bytes), an
optional title up to 200 characters, about the head version unless the
caller names another servable version.

**Who sees what.** The owner, managers and admins see every feedback on the
artifact, with per-status counts; anyone else sees only their own. The
author's display name is frozen onto the row at submit time
(`author_label`), so the reader-host list never exposes a raw user or
invitation id.

**Status.** `open` → `addressed` (owner/manager, with `addressed_in_version`
— a LIVE version, the one that incorporated it) or `dismissed`
(owner/manager, optional note). The author may withdraw their own OPEN
feedback, recorded as `dismissed` with the note "withdrawn by the author"
(nothing is ever deleted). A manager may reopen a decision (`open`). Status
changes are allowed on a `final` or trashed artifact — deciding tidies the
record, it adds no content.

**Surfaces.**

| | Send | List | Show | Resolve |
|---|---|---|---|---|
| REST (main origin) | `POST /api/artifacts/{id}/feedback` | `GET /api/artifacts/{id}/feedback[?status=]` | `GET …/feedback/{feedback_id}` | `PATCH …/feedback/{feedback_id}` |
| Reader host | `POST /p/{share_id}/feedback` | `GET /p/{share_id}/feedback` | — | — |
| CLI | `agnes artifact feedback send <id\|link> --file notes.md [--title]` | `… feedback list <id\|link> [--status open] [--json]` | `… feedback show <id\|link> <fid>` | `… feedback resolve <id\|link> <fid> --addressed-in N \| --dismiss [--note] \| --reopen` |
| MCP | `artifact_feedback_send` | `artifact_feedback_list` | `artifact_feedback_get` | `artifact_feedback_resolve` |
| Web | *Send feedback* box on `/artifacts/{id}` | *Feedback* panel | expand a card | *Mark addressed in vN* / *Dismiss* / *Withdraw* / *Reopen* |

The reader-host routes let an assistant that holds only the link plus a
personal access token (`Authorization: Bearer …`) or a guest invitation
(`X-Publication-Guest`) take part without the main origin. An anonymous link
holder gets an empty list and `may_submit: false`. The web panel renders
bodies with `js/issue_markdown.js` (nodes built with `createElement`, never
`innerHTML`), because feedback is another person's text.

**Links work everywhere.** Every `agnes artifact …` command and every
single-artifact `artifact_*` MCP tool accepts an artifact id, a share id, a
reader link (`https://<reader host>/p/<share_id>[/…]`) or the detail-page URL
(`https://<agnes>/artifacts/<id>`). Parsing is `src/artifacts/refs.py`; a
share id becomes the API id through `GET /api/artifacts/by-share/{share_id}`,
read-gated exactly like `GET /api/artifacts/{id}` (a caller who cannot read
the artifact gets the same `404` as for an unknown share id). A bare token
could be either (ids and share ids have the same shape), so it is tried as a
share id and used as the id when that lookup finds nothing.

**Audit.** `artifact.feedback.submit` (feedback id, version, size — never the
body or title) and `artifact.feedback.status` (feedback id, new status,
version). Reading feedback is `publication.read`; the reader-host list is
`exempt:noise` like the comment list.

Storage: `artifact_feedback` (Alembic `0127_artifact_feedback`,
Postgres-only; `src/repositories/artifact_feedback_pg.py`). The built-in
**artifact-collaboration** skill teaches an assistant both sides of the loop,
and the reader host's `/context` (`feedback` section) and `/llms.txt`
describe it to any assistant holding only the link.

## Versions, proposals, review

- `POST /api/artifacts` creates the artifact and
  version 1 (`live`).
- Submitting a new version always names a `base_version`. It lands `live`
  immediately for a manager/owner (moving the head, when `head_mode=
  latest`), or `proposed` otherwise, per the table above. A proposal whose
  `base_version` trails the current head is flagged `outdated` in listings —
  the content underneath it moved since it was written.
- A manager+ promotes a proposal (`POST …/versions/{n}/promote`) or rejects
  it (`DELETE …/versions/{n}`); the author can withdraw their own the same
  way. A live version can be deleted by a manager+ unless it is the head, a
  pinned version, the only live version, referenced by an open comment
  thread, or the artifact is `final`.
- `PUT …/head` pins a specific live version, or returns to `latest`.
- Diff (`GET …/diff/{a}..{b}`) compares Markdown source when both sides
  retained one, else HTML; `unified`, `json`, or `html` side-by-side output;
  refused above `publications.limits.diff_max_bytes` (2 MiB per side).
  On the detail page, *Compare with head* opens a modal: **Changes** renders
  the `json` diff as a colour-coded line diff with unchanged runs folded
  (plus the `queries.json` diff when either side has one), and **Side by
  side** renders both picked versions next to each other, each in a
  sandboxed frame (`sandbox="allow-scripts"`, no referrer) of the reader
  host's read-only `GET /p/{share_id}/v/{number}/embed` — see *Security
  model* for why that one route, and only it, admits the main origin as a
  parent. The frames do **not** depend on the reader-host session cookie,
  which a browser does not send into a frame whose top-level page is
  another site: before each load the modal asks the main origin for
  one-time codes (`POST /api/artifacts/{id}/embed-codes`, read level, at
  most two versions) and frames `…/embed?c=<code>`. A code is single-use,
  lives 120 seconds, is bound to the artifact, that one version, the
  viewer and the reader host, is stored only as a hash in the coordination
  backend and is never logged; the reader host spends it with a
  get-and-delete, re-checks the viewer's current access and that the
  artifact is not in the bin, and renders the preview for that one response
  without setting any cookie (`Referrer-Policy: no-referrer` on the
  response and `referrerpolicy="no-referrer"` on the frames keep it out of
  any `Referer`). A proposal is codeable only by a manager or its author.
  So the comparison works on any host pairing, same-site or not. A spent,
  expired or refused code gets the same small gate page a signed-out frame
  gets, which tells the modal to show its hint; a password-protected
  artifact still needs its unlock (or manage level) — the code proves who
  is asking, not the password. Without a code the embed behaves as before:
  the reader-host session if the browser sends one, else the gate.
  Each frame also carries `&vs=<the other version>`: when the viewer may see
  that version too, the reader host compares the two block by block
  (headings, paragraphs, list items, table cells — `src/artifacts/visual_diff.py`)
  and appends a JSON list of the changed blocks plus `/_static/embed-diff.js`,
  which tints them in the rendered page — green on the newer side, red on
  the older — and adds a pill that counts them and steps between them.
  Charts, images and data rendered at runtime are not compared (the pill
  says so when no text changed); a `vs` the viewer may not see is ignored.
  *Local stack:* the bundled e2e stack serves the reader host through Caddy
  with `tls internal` (a self-signed certificate — see
  `tests/e2e/publications/Caddyfile`), so the frames stay blank until the
  browser trusts Caddy's local CA, or until you open `https://hub.localhost`
  once and accept the certificate.
- Retention caps (`max_live_versions` 50, `max_proposed_versions` 50) never
  evict silently — a write past the cap is `409 retention_full` with a hint.
- **Review**: `/p/{share_id}/review` embeds the requested version live,
  scripts running, inside a sandboxed same-host iframe. Selecting text posts
  `{exact, prefix, suffix}` up to the parent page, which is the ONLY place
  that holds comment authority — the server re-verifies every anchor against
  the actual version text before accepting a comment (`422
  anchor_not_found` for a quote that isn't really there, including one a
  malicious author script tried to forge). See [Security model](#security-model).

**Draft vs. final.** `final` freezes an artifact: no new versions, no new
comments, no content updates, for everyone including the owner (the owner
can reopen it to `draft`). Settings that don't touch content — sharing,
password, rotation, trash — stay allowed on a `final` artifact.

**Trash, restore, purge.** Trashing is soft: reader URLs 404, and a
manager+ can restore it. Purge (owner/Admin only) destroys the rows and
enqueues every blob key for deletion in the SAME transaction — a purge can
only be called on an already-trashed artifact (`trash it first, then
purge`). The blob-delete outbox is what the GC worker drains (see
[Operations](#operations)).

## Design systems

A versioned bundle of design tokens, role aliases, guidance text and
reusable components (`agnes design-system …`, `GET/POST /api/design-
systems`). Immutable per version; forking records `forked_from` so
provenance survives even after the original is deleted (an artifact's
`design_system: "<ds_id>@<n>"` reference simply stops resolving). Every
component's HTML/CSS is validated to carry **no executable content** —
`<script`, `on*=` handlers, `javascript:`, `<iframe`, `<object`,
`expression(` are all rejected (`422 component_executable`) — since
components render inside author documents on the sandboxed reader host.
Fonts are restricted to the configured allowlist
(`publications.design_systems.font_hosts`, default
`fonts.googleapis.com`). Limits: `publications.design_systems.*` in
`config/instance.yaml.example` (bundle size, tokens, components, versions
per owner, versions per day, etc.) — set in `instance.yaml` (see
[Limits and usage](#limits-and-usage)).

The `/artifacts/design-systems` page lists them as a card gallery, each
card linking to its style guide on the reader host (`https://<publications
host>/ds/<slug>`); `GET /ds` on the reader host is the public gallery; `GET
/ds/{ref}/{bundle,tokens,css,starter,guidance}` are the machine-readable
endpoints an agent or an artifact's own page template consumes.

### Starter systems

Agnes ships ten ready-made design systems under
`docs/examples/design-systems/*.json` — academic paper, board deck, data
dashboard, end-user guide, executive report, incident post-mortem,
old-school memo, software manual, technical documentation and a website
style. Each file is `{slug, name, description, note, bundle}`, where
`bundle` is exactly the document `POST /api/design-systems/{ref}/versions`
takes, so any one of them can also be pushed by hand with
`agnes design-system register <file>.json`.

An Admin installs the whole set in one click: `/artifacts/design-systems`
shows an **Import the starter design systems** button whenever some of them
are missing, and it calls `POST /api/admin/design-systems/import-examples`.
The import is idempotent by slug — it reports `{imported: [...], skipped:
[...]}` and never touches a slug that already exists, so an admin who has
already edited `tech-docs` keeps their version, and re-running it after a
new starter file lands imports only that one. Each created system gets its
bundle as version 1, which is what makes it immediately selectable in the
**New artifact** dialog. Every one is an ordinary design system
afterwards: rename it, push a new version onto it, fork it, or delete it.

## Agents

### MCP tools

Foundation tools, defined once in `app/api/mcp/foundation_tools.py`
and available over both transports (streamable HTTP and stdio):

Every action the web UI offers has a tool (and a CLI command, below) —
the only UI-only piece is the compare modal's visual side-by-side, which
frames two rendered pages; the text diff is `artifact_diff`.

| Area | Tools |
|---|---|
| Publish and read | `artifact_create`, `artifact_update`, `artifact_propose`, `artifact_get`, `artifact_list` (`view`, `q`, `status`, `tag`, `keyword`, `sort`, `has_live_data`), `artifact_set_summary` |
| Versions | `artifact_versions` (`number=` for one), `artifact_diff`, `artifact_promote`, `artifact_version_delete` (reject / withdraw a proposal, delete a live version), `artifact_pin_head` |
| Settings and lifecycle | `artifact_settings` (title, status draft/final, visibility, instance audience, accept-versions, comments, reader menu, readership), `artifact_password`, `artifact_rotate_link`, `artifact_trash`, `artifact_restore`, `artifact_purge` (`confirm=True`) |
| Sharing | `artifact_share_get`, `artifact_share`, `artifact_unshare` |
| Comments | `artifact_comments`, `artifact_comment`, `artifact_comment_reply`, `artifact_comment_resolve` (`reopen=`), `artifact_comment_delete` |
| Feedback | `artifact_feedback_send`, `artifact_feedback_list`, `artifact_feedback_get`, `artifact_feedback_resolve` |
| Guests | `artifact_invitation_list`, `artifact_invitation_create`, `artifact_invitation_update`, `artifact_invitation_revoke` |
| Live data and readership | `artifact_data`, `artifact_refresh`, `artifact_data_settings`, `artifact_reads` |
| Webhooks | `artifact_webhook_list`, `artifact_webhook_add`, `artifact_webhook_test`, `artifact_webhook_remove` |
| Personal tags | `artifact_tag`, `artifact_tag_list` |
| Design systems | `design_system_list`, `design_system_get`, `design_system_create` (optionally with a first bundle), `design_system_version_add`, `design_system_fork`, `design_system_delete`, `design_system_import_examples` (admin) |
| Admin | `admin_artifacts_usage`, `admin_artifacts_transfer`, `admin_artifacts_gc`, `admin_artifacts_audience` (read with no groups, set, or clear) |

`artifact_data` reads the live-data manifest plus current snapshots;
`artifact_refresh` enqueues a `shared` refresh; `artifact_data_settings`
reads or writes `data_mode`/`data_identity_user_id`/
`refresh_min_interval_s`/`remote_allowed`; `artifact_reads` is the
readership summary; `artifact_webhook_add` registers a change webhook and
returns its signing secret once; `admin_artifacts_audience` reads, sets or
clears a service account's live-data audience. `artifact_create`/`artifact_update`/
`artifact_propose` also accept a `queries` argument for the `queries.json`
bundle (see [Live data](#live-data)). The four `artifact_feedback_*` tools
send, list, read and resolve [feedback](#feedback). Every tool that names
one artifact accepts its id, its share id or the reader link.

The former `publication_*` tool names and `admin_publications_gc` remain
registered as deprecated aliases.

`artifact_update` and `artifact_propose` are two names over the
identical `POST …/versions` call — same endpoint, owner-vs-contributor
framing in the tool description, so an agent reads its own role off the
tool it's offered rather than guessing from an error. Every tool returns the
JSON of the matching REST route, including the reader URLs
(`url`/`raw_url`/`meta_url`/`versions_url`/`review_url`), so an agent never
has to compose a `publications.host` URL by hand.

The tool docstrings carry the same operating rules as the
`artifact-publisher` skill below: read `artifact_get` (or
`artifact_versions`) before contributing, always send `markdown_source`
alongside HTML content, always send `base_version` when submitting a
version, always send a one-to-two sentence `summary` and a few `keywords`
when publishing, and stop proposing once an artifact is `final`.

### `artifact-publisher` skill

Ported from the Hub's own skill, bundled in the built-in marketplace
(`src/_builtin_marketplace/plugins/artifact-publisher/`) and granted to
`Everyone` by default — the same RBAC seed mechanism `agnes-analyst`
already uses (`src/marketplace.py::_BUILTIN_RBAC_SEEDS`, re-applied
idempotently on every boot). Use it when the user wants to share a report,
diagram or dashboard as a stable link, version it, invite comments, or apply
a design system to it. The former `publication-publisher` slug remains
registered as a deprecated alias.

Two companion skills ship in the same plugin: **artifact-live-data**
(authoring a `queries.json` bundle) and **artifact-collaboration** (the
[feedback](#feedback) loop, both sides: the reviewer reads, discusses with
their human and sends one consolidated feedback; the owner lists open
feedback, publishes the version that incorporates it and marks each one
addressed in that version).

### `artifacts-assistant` subagent

The same plugin ships a Claude Code subagent,
`agents/artifacts-assistant.md`: a specialist that knows the whole feature
(the life situations artifacts are for, which of the three skills to load,
which surface to drive — MCP `artifact_*` tools, then the `agnes artifact`
CLI, then REST — and the operating rules). Claude Code discovers a plugin's
`agents/*.md` by convention, so the plugin manifest does not list it. It
carries no `tools:` line on purpose: it inherits the session's tools, which
is what gives it the Agnes MCP server's `artifact_*` tools under whatever
name the user registered that server.

Because the plugin is granted to `Everyone`, every Agnes user who installs
the Library into Claude Code gets the three skills and the subagent without
doing anything.

### Know-how for any agent runtime: `/skill` and `/agent`

The reader host serves the same know-how to agents that do not install
Claude Code plugins, as the former Hub did:

- `GET /skill` — ONE `SKILL.md` (`text/markdown`, frontmatter
  `name: agnes-artifacts`), generated at request time from the plugin's
  three skills in reading order (publisher, live data, collaboration), their
  headings demoted one level under a contents list
  (`app/artifacts/know_how.py`). Generated, never hand-copied: editing a
  skill in the plugin changes `/skill` with it.
- `GET /agent` — the `artifacts-assistant` subagent file, verbatim.

Both are public like `/llms.txt` (they describe the feature, never an
artifact), audit-exempt as static documents, linked from `/llms.txt`, from
`/context` (`skill`, `agent` and the `help` list), from every served
document's head (`<link rel="help" href="/skill" title=…>` and `/agent`)
and from the `Link` header of every reader response.

A seeded "Artifacts assistant" **agent profile** (the `/agents` feature) is
not created: Agnes seeds only each owner's own `default` agent, and there is
no mechanism for shipping a built-in starter profile to every user.

### CLI cheat sheet

```bash
agnes artifact create --html report.html --title "Q3 review"
agnes artifact create --markdown notes.md
agnes artifact update <id> --html report.html --base-version 3 \
    --summary "Q3 revenue by region, for the board." --keywords revenue,q3
agnes artifact summary <id> --set "Corrected summary." --keywords revenue,board
agnes artifact propose <id> --markdown draft.md --base-version 5
agnes artifact promote <id> 6
agnes artifact reject <id> 6
agnes artifact head <id> latest   # or a version number to pin
agnes artifact list --status draft
agnes artifact list "board pack" --view shared --tag q3 --sort opens [--live]
agnes artifact tag <id> --add q3 --add board --remove old
agnes artifact tags
agnes artifact show <id> [--version N]
agnes artifact links <id>            # reader, raw, review, meta, versions, Markdown export
agnes artifact versions <id>
agnes artifact diff <id> 3..6 --format unified
agnes artifact comments <id>
agnes artifact comment <id> --version 6 --quote "exact text" --body "typo here"
agnes artifact comment <id> --thread <thread_id> --body "fixed in v7"
agnes artifact comment <id> --thread <thread_id> --delete
agnes artifact resolve <id> <thread_id> [--reopen]
agnes artifact share <id>                                  # who it is shared with
agnes artifact share <id> --group Analysts --level contribute
agnes artifact share <id> --remove <group_id>
agnes artifact settings <id>                               # show
agnes artifact settings <id> --status final --accept-versions off --comments shared \
    --audience everyone --reader-menu --readership --title "Q3 review"
agnes artifact visibility <id> public
agnes artifact password <id> [--clear]                     # prompts, hidden
agnes artifact rotate-link <id>
agnes artifact trash <id>
agnes artifact restore <id>
agnes artifact purge <id> --yes
agnes artifact invite <id> --name "Jana"
agnes artifact invitations <id>
agnes artifact invitation-update <id> <invitation_id> --may-propose | --no-may-propose
agnes artifact revoke-invite <id> <invitation_id>

agnes artifact data <id> [--refresh]
agnes artifact data-settings <id> [--mode none|shared|viewer] [--identity <user-id>] \
    [--cadence N] [--remote/--no-remote]
agnes artifact reads <id>
agnes artifact webhook list <id>
agnes artifact webhook add <id> --url https://example.com/hook --events version,comment,feedback

agnes artifact feedback send <id|link> --file notes.md [--title "Round 1"] [--version N]
agnes artifact feedback list <id|link> [--status open] [--json]
agnes artifact feedback show <id|link> <feedback_id>
agnes artifact feedback resolve <id|link> <feedback_id> --addressed-in N | --dismiss [--note "…"] | --reopen
agnes artifact webhook remove <id> <webhook_id>
agnes artifact channel add "Policy watcher" --agent my-assistant --instruction-file brief.md [--deliver-to telegram] [--digest-minutes 60]
agnes artifact channel add hook --url https://example.com/hook      # prints the signing secret once
agnes artifact channel list | update <name> [--inactive|--active] | test <name> | remove <name>
agnes artifact watch add <id|link> --channel "Policy watcher" [--events version,feedback]
agnes artifact watch list [<id|link>]
agnes artifact watch remove <id|link> <watch_id>

agnes admin artifacts audience <service-account-id> [--groups <a>,<b> | --clear]   # no flag = show

agnes design-system list
agnes design-system show <ref>
agnes design-system create --slug acme --name "Acme" [--description "…"]
agnes design-system register starter-bundle.json
agnes design-system version <ref> bundle.json
agnes design-system fork <ref> --slug acme-dark --name "My variant"
agnes design-system delete <ref> [--version N]
agnes design-system import-examples                        # admin: the shipped starters

agnes admin artifacts usage [--json]
agnes admin artifacts transfer <id> --to <user-id>
agnes admin artifacts gc
```

(`agnes publish …` and `agnes admin publications …` remain as deprecated
aliases over the same subcommands.) Wherever a command takes `<id>`, the
share id or the reader link works too.

Every subcommand is a thin 1:1 wrapper over the REST API (`cli/commands/
artifact.py`, `cli/commands/design_system.py`, `cli/commands/
admin_artifacts.py`) — no business logic lives in the CLI; the server is
the single source of truth for levels, quotas and state transitions.

### Agent discovery on the reader host

The goal: someone hands an artifact link to any AI assistant, and the
assistant can work out what it is holding and how to get in.

- **Host-level manifests.** `GET /llms.txt` (prose) and `GET /context`
  (JSON) on the reader host describe every route, how to authenticate
  (`Authorization: Bearer <personal access token>`, minted at
  `<main origin>/me/profile#tokens`; the Agnes MCP `artifact_*` tools; the
  `agnes artifact` CLI), comments, [feedback](#feedback) (how a reviewer's
  assistant sends one consolidated Markdown feedback, and that versions are
  owner-only), guest proposals (with `queries`, validated only) and live data
  (signed-in readers only). They link each other. Neither
  is per-artifact, so neither can leak anything about one.
- **Every content document explains itself.** The head document, `/v/{n}`
  and the review frame get, spliced into the RESPONSE right after `<head>`
  (else after `<html>`, else after the doctype, else at the very top): a
  short HTML comment "For AI assistants: …", `<link rel="describedby"
  type="application/json" href="/context">`, `<link rel="alternate"
  type="text/markdown" href="/p/{share_id}/export/markdown">`, `<link
  rel="help" href="/llms.txt">` and `<meta name="agnes:artifact"
  content="share_id=…; version=…">`. Injected at serve time, so every
  existing artifact has it, and independent of the reader-menu opt-out. The
  stored object is untouched; `/raw` and `/v/{n}?raw=1` stay byte-exact.
  Markdown representations (`/source`, `/export/markdown`) carry no injected
  note — an export is re-uploaded as the next version and the note would ride
  along — only the `Link` header every reader response has:
  `</context>; rel="describedby", </llms.txt>; rel="help"`, plus the
  know-how documents `</skill>` and `</agent>` (`rel="help"`, titled). The
  document head carries the same two as titled `rel="help"` links.
- **A caller who cannot read the artifact yet** (instance-only without an
  identity, password-locked, or with an invalid guest invitation) is answered
  by content negotiation on the document routes, same status codes as before:

  | Request | Answer |
  |---|---|
  | `Accept: application/json` | the existing JSON `401` (`authentication_required` / `password_required`) |
  | any `text/html` client | a `401` "Sign in to read this artifact" gate (a password form when locked) with a visible "For AI assistants" section and the same head comment and links. In a person's browser its one script (`/_static/gate.js`) continues into sign-in at once — what used to be a `302` — or first redeems a guest invitation from the URL fragment (see *Guests* below). Without script (an assistant's page fetcher, a link unfurler) a Sign-in button links the same handoff |
  | anything else (`curl`, `*/*`, `text/markdown`, `text/plain`) | a `401` `text/markdown` body with step-by-step instructions for an AI assistant |

  The JSON routes (`/meta`, `/comments`, …) keep their JSON error for any
  client that did not ask for HTML. None of these answers names the
  artifact's title, owner, version or content — the text depends only on the
  share id already in the URL and on instance-level values — and a share id
  that does not exist still answers the same plain `404` as before.

## Security model

The publications host serves **author-controlled HTML** at a stable link —
one host, many authors, sharing nothing but this response policy. Every
reader response that carries author content (verbatim, `app/artifacts/
headers.py::CONTENT_CSP`):

```
Content-Security-Policy: sandbox allow-scripts allow-popups allow-downloads; default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src data: blob:; font-src data:; media-src data: blob:; connect-src 'none'; worker-src 'none'; frame-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'
X-Frame-Options: DENY
X-Content-Type-Options: nosniff
Referrer-Policy: no-referrer
Cache-Control: private, no-store
Cross-Origin-Opener-Policy: same-origin
Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=(), usb=(), midi=(), display-capture=(), fullscreen=(self)
X-Robots-Tag: noindex, nofollow
Link: </context>; rel="describedby", </llms.txt>; rel="help"
```

Only `/p/{share_id}/review/frame` replaces `frame-ancestors 'none'` with
`frame-ancestors 'self'` (and `X-Frame-Options: SAMEORIGIN`) — the one
document the same-host review page is allowed to embed.

`/p/{share_id}/v/{number}/embed` is the one route the **main Agnes origin**
may frame (the detail page's side-by-side comparison). Its policy is the
content policy above with two changes: `frame-ancestors <main origin>` —
exactly the scheme, host and port of `PUBLIC_URL` / `server.public_url`, the
same setting the sign-in handoff uses, never `*` and never the reader host
itself (`'none'` when no public URL is set) — and `connect-src 'none'`,
because the embed is a read-only preview that carries no live-data token.
It sends **no** `X-Frame-Options` (the header cannot name one other origin;
the route marks itself so the app-wide security-header middleware does not
default `DENY` onto it). The sandbox stays exactly as it is, access is the
version view's (reader session or a one-time embed code from the main
origin, proposal visibility), there is no reader menu, and it is not counted
as a read. A signed-out or locked caller gets a
gate page framable by the same origin that only `postMessage`s its reason to
that origin — never the sign-in page, whose handoff cannot run in a frame.
Every other reader route keeps `frame-ancestors 'none'`/`'self'`. A reverse
proxy in front of the reader host must therefore not stamp its own
`X-Frame-Options` (the bundled `Caddyfile` does so only on the main
domain's block): the app already sets the right framing headers per route,
and an edge `DENY` would break both this embed and `/review/frame`. Non-content
responses (JSON, the review page, the unlock form) get the ordinary app
security-header set plus `noindex` instead of the sandbox.

Why each piece earns its place:

- **`sandbox` without `allow-same-origin`** is load-bearing: it gives every
  document an opaque origin, so artifact A's script cannot read B's DOM,
  cookies or storage even though A and B share a hostname and a cookie jar.
- **`connect-src 'none'`** removes the exfiltration channel (`fetch`, XHR,
  WebSocket, `sendBeacon`).
- **`worker-src 'none'`** stops a service worker from installing itself as a
  persistent interceptor for the whole host.
- **`script-src 'self' 'unsafe-inline'`** exists for the two vendored
  libraries under `/_static/` and the author's own inline scripts — no
  `https:`, so an artifact cannot pull a script off the network.
- **`Cache-Control: private, no-store`** rather than a revalidation policy:
  a reader's access is re-checked per request (grants can be revoked, a
  password epoch can move), so a shared cache holding one byte of a
  password-locked document would outlive that decision.

**Session handoff (never the main session cookie).** The reader host cannot
see the main origin's cookies — different host, host-only cookies, by
construction. An `instance`-visibility artifact authenticates a reader
through a one-time handoff instead: the host's `401` sign-in gate sends the
browser (by script, or the Sign-in button) to `/artifacts/
handoff` on the main origin (an ordinary session there), which mints a
single-use code (60 seconds, coordination-backend TTL, bound to
`{user_id, share_id, nonce_hash, host}`, never logged) and redirects back to
`/_handoff?c=<code>` on the reader host. Redemption verifies the nonce,
mints a host-only viewer cookie (`pub_session`, signed JWT, 12 hours) and
clears the nonce cookie (`pub_hs`). Every subsequent request re-checks the
caller's CURRENT access against grants — the cookie only proves identity,
revocation takes effect immediately, and a 12-hour ceiling bounds exposure
even though logging out on the main origin doesn't itself reach the host.
PATs work on the reader host too (`Authorization: Bearer`, the existing
resolver) for CLI/agent access. A `public` artifact is readable by every
signed-in reader too, grant or not (`reader_auth.reader_level`); what they
get as live data still follows the data rules — the backing account's
audience for `shared`, their own access for `viewer`.

**Passwords protect public links only.** A password answers one question —
"may this anonymous browser read the link?" — so it exists only where there
is no sign-in to answer it: `visibility=public`. Setting one on an
`instance` artifact is refused with `409 password_requires_public_link`
("A password protects a public link. Signed-in access is already controlled
by sharing."), at create time and on `PUT …/password` alike; clearing is
always allowed. A password stored while the link was public is kept when the
owner switches to `instance` but is **inert** there (every gate asks
`src.artifacts.secrets.password_active`, never `password_hash` directly, and
`/meta` reports `protected: false`); switching back to `public` re-activates
the same password. The detail page says so: an inert password shows a muted
note in the *Who sees what* card, and "Set password" is offered only on a
public artifact.

**Password unlock.** `POST /unlock` checks `password_hash` under slowapi
limits and sets `pub_unlock_<share_id>` (signed JWT, `epoch=
password_epoch`, 12 hours, `Path=/p/<share_id>`) — the epoch is checked on
every request, so a password change or link rotation invalidates every
existing unlock cookie by construction, not by a revocation list.
`X-Publication-Password` is the machine equivalent for CLI/agents. Owners,
managers and Admins always skip the password (and guests, whose invitation
is the grant) — which is why an owner testing their own link sees no prompt;
the detail page shows them a "Password-protected — you skip it as
owner/manager; others must enter it" badge so this is not mistaken for the
password not working. With `external_access: deny` a `public` link needs a
signed-in reader first and the password second.

**Who sees what.** The detail page opens with one card, computed server-side
(`app/artifacts/reach_summary.py`): *who can open it* (anyone with the link /
everyone signed in / only people in the named groups / only the owner, plus
who owns and who manages it), *live data* (none / the technical account the
numbers are fetched as, and the groups it may serve / each reader's own
access), and a *check* that is red when the sharing reaches a group the
account may not serve — computed with `src.artifacts.audience.uncovered_groups`,
the same comparison every data call enforces, so a failing check means the
numbers are blocked for every reader — and amber when anonymous readers of a
public link will never see live numbers. Plain readers see the first two
lines only.

**Guests.** The review page reads `#invite=<id>.<secret>` from the URL
fragment (never sent to the server in a normal request — the fragment stays
client-side) and sends it as `X-Publication-Guest`; the secret never enters
the sandboxed review frame. Because a navigation never carries the fragment,
an invitation link to an `instance`-visibility (or password-locked) artifact
first meets the gate page; its `gate.js` sees `#invite=`, posts the
invitation once in the `X-Publication-Guest` header to
`POST /p/{share_id}/guest/session` (rate-limited like `/guest`, refused for
`Origin: null`, audited as `publication.guest_session`) and reloads. That
route answers `pub_guest_<share_id>`: a signed JWT (12 hours, host-bound,
`Path=/p/<share_id>`, HttpOnly) carrying the invitation id and never its
secret. Every request re-checks that the invitation is still open, so a
revoked or expired invitation ends the session on the next click; only a
header-presented invitation can mint one, so a session never renews itself.
The gate is served with its own strict CSP (`app/artifacts/headers.py::
GATE_CSP`: same-origin script only, nothing inline, nothing external).

**CSRF.** State-changing web POSTs on the reader host use the `pub_csrf`
double-submit cookie; the cookie-authenticated reader routes (comments,
versions, unlock) never authorize a request whose `Origin` is `null`. The
`/p/{s}/data*` routes are the one exception, by design: they read no cookie
and are authorized only by the bearer data token, and the sandboxed document
that calls them has an opaque origin, so `null` is what its own helper
sends. For those routes only, and only for the literal `Origin: null`, the
reader host answers the CORS preflight and the response with
`Access-Control-Allow-Origin: null` (`Allow-Headers: authorization,
content-type`, `Allow-Methods: GET, POST`, never `Allow-Credentials`) —
`app/artifacts/data_cors.py`, ahead of the app-wide CORS middleware, which
stays unchanged for the main origin and every other route.

**Admin view-as.** A handoff made while the main-origin session is in admin
view-as answers as the viewed-as person, so an admin can see what they see.
The view-as ticket cookie is `SameSite=Strict` and so never rides the
cross-site redirect from the reader host; an admin's cross-site arrival at
`/artifacts/handoff` is therefore bounced once through a same-origin page,
which the browser follows with the ticket.
The reader session it mints is marked read-only and expires with the view-as
ticket (never the 12-hour ceiling): reads and live-data reads work, and
every reader-host write — comments, versions, a refresh of a `shared`
snapshot — answers `403 view_as_read_only`. A `viewer`-mode refresh still
runs: it is how a viewer-mode read is produced, and it computes only the
viewed-as person's own rows.

## Limits and usage

All limits live under `publications.limits.*` (and
`publications.design_systems.*`) in `instance.yaml` (the `artifacts:`
section; `publications:` is its deprecated alias). They are NOT editable in
`/admin/server-config`: that section also holds the reader host and the
object-store bucket, which must not be changed from a live panel. Edit
`instance.yaml` and restart:

| Limit | Default |
|---|---|
| built HTML per version | 30 MiB (`max_html_bytes`) |
| versions per artifact per actor per day | 200 |
| comments + replies per artifact per actor per hour | 100 |
| live versions per artifact | 50 |
| proposed versions per artifact | 50 |
| concurrent blob streams per process | 32 |
| exports per artifact per client per hour | 20 |
| invitations per artifact | 20 |
| diff size per side | 2 MiB |
| change webhooks per artifact (`max_webhooks_per_publication`) | 5 |

Live-data limits (also `publications.limits.*`) are in
[Live data](#live-data) above.

There are **no byte quotas** — deliberately: storage growth is made visible
instead of capped. `GET /api/admin/artifacts/usage` (and `agnes admin
artifacts usage`) reports stored bytes and version counts per owner and
for the instance, computed from the version rows; the daily reconcile job
adds the bucket's own count for the same number, so drift between "what
metadata thinks exists" and "what's actually in the bucket" surfaces as a
number, not a guess. Admins act on it with the ordinary tools: trash,
purge, transfer ownership.

## Operations

Three worker job kinds (`app/worker/kinds.py`), all idempotent, each
recording counts in its job row (job kind names predate the rename and are
frozen):

- **`publications-blob-delete`** — drains `publication_blob_deletions`, the
  two-phase-delete outbox every purge/promote/reject writes to in the SAME
  transaction as the metadata change, so this job never has to decide
  whether a key is safe to remove — that decision was already made and
  committed.
- **`publications-reserved-expire`** — a version stuck in `reserved`
  (upload started, never finished) past `publications.upload_grace_seconds`
  (default 900s) is cleaned up: the row and any partial blob it wrote.
- **`publications-reconcile`** — the belt-and-braces sweep: lists every
  object actually in the bucket and diffs it against what the metadata
  database says should exist. An orphaned key is deleted; a key the
  database references but the bucket is missing surfaces as
  `publication.blob_missing`, which this job cannot fix on its own.

The scheduler triggers all three together, daily at 05:45
(`services/scheduler/__main__.py`, `publications-gc` → `POST /api/admin/
artifacts/gc`). Trigger the same sweep on demand with `agnes admin
artifacts gc` or the `admin_artifacts_gc` MCP tool — both enqueue the
identical three job kinds the scheduler does.
