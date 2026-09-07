# Databricks warehouse probe — TCRD-277 remaining three defects

Status: plan. Base: `origin/main` @ `67a7d58a5`.

## The one root cause

Nothing in the product ever contacts a Databricks workspace before reporting a
source as added. `git grep 'sql/warehouses' -- app connectors` returns zero on
`67a7d58a5`. `_saveDatabricksAndContinue`
(`app/web/static/js/admin/data_sources_page.js:4201`) validates the host
*string* client-side — https, no userinfo, no path, no query, no fragment — then
saves `config` + token and navigates to `/admin/tables`. A typo in the host, a
deleted warehouse, and a revoked token are all indistinguishable from success at
the only moment the admin is still looking at the form; each resurfaces later as
a failed sync nobody was expecting.

The three remaining ticket items are one missing probe plus two places that
inherit its absence. Fix the probe first and items 2 and 3 become small.

## What already exists (reuse, do not rebuild)

- `connectors/databricks/client.py` — `DatabricksStatementClient`:
  `validate_workspace_host()`, bearer-header auth on a `requests.Session`,
  `_get_json`/`_post_json`, `execute_rows()`, and a typed error surface
  (`DatabricksApiError` carrying `.status`/`.code`,
  `DatabricksStatementTimeoutError`). This is the transport. No second HTTP
  path.
- `POST /api/admin/source-connections/{id}/test`
  (`app/api/admin_source_connections.py:2406`) — already dispatches per
  `source_type` and already answers Databricks with
  `{ok: false, status: "unsupported"}`. Its own docstring names Databricks as
  the type that gets the honest not-implemented answer. This is the endpoint to
  extend; **no new route**, so no new RBAC gate and no new audit action —
  `require_admin` and `log_safe(action="source_connection.test")` already cover
  it.
- `_test_snowflake_connection` (same file) — the precedent for shape: a
  `_test_<type>_connection` helper, a `_<TYPE>_PROBE_TIMEOUT_S` ceiling,
  deliberately separated failure classes, `{ok, project_name}` / `{ok, error}`,
  HTTP 200 throughout (only an unknown connection is a 404).
- `connectors/snowflake/discovery.py` — the precedent for the credential-egress
  gate: `is_attach_host_allowed` from `src/orchestrator_security.py` (line 429),
  raising `RemoteAttachHostNotAllowed`.

## Probe design

### Why not `SELECT 1` alone

Databricks has no dry-run, and the obvious probe is the wrong one. `execute_rows`
submits with `wait_timeout=30s` / `on_wait_timeout=CONTINUE` and then polls, and
submitting a statement to a **stopped** warehouse auto-starts it — a cold start
runs minutes. A `SELECT 1` probe would therefore hang the wizard on exactly the
case the ticket calls out as "not an error, a state with a wait", and would bill
a warehouse start for a form validation.

### Two-stage, cheapest first

1. **`GET /api/2.0/sql/warehouses/{warehouse_id}`** — no compute, no auto-start,
   answers instantly. It separates every interesting case: transport failure,
   auth rejection, wrong warehouse id, and the warehouse's own `state`.
2. **`SELECT 1` via `execute_rows`, only when stage 1 reported `RUNNING`** —
   confirms the token can actually execute, not merely read the warehouse
   description. Skipped for `STARTING`/`STOPPED`, which is what keeps the probe
   cheap and non-blocking.

Stage 1 is a new `GET` on the existing client. `_request_json` already maps
transport failure to `DatabricksApiError(status=None)` and HTTP ≥ 400 to
`status=<code>, code=<error_code>`, so the classification below reads off
attributes the client already sets.

### Failure modes, each its own message

Gate before any of this: `is_attach_host_allowed(host)` (security.md §8 — the
host arrives from an admin-submitted form, and the probe carries a PAT to it).
Refusal message passes through verbatim, as Snowflake's does, because it names
the env var to fix.

| Condition | Verdict | What the admin is told |
|---|---|---|
| Host not allowlisted | fail | allowlist message verbatim (names `AGNES_REMOTE_ATTACH_HOST_ALLOWLIST`) |
| `status is None` (DNS/TLS/connect) | fail | workspace host did not answer — check the host for a typo |
| `status in (401, 403)` | fail | workspace rejected the token — it may be expired or revoked |
| `status == 404` | fail | no warehouse with that id in this workspace |
| `state` `RUNNING` + `SELECT 1` ok | **pass** | reached warehouse `<name>` |
| `state` `RUNNING` + `SELECT 1` fails | fail | warehouse is running but the query was rejected (classified; driver text to log) |
| `state` `STARTING` | **pass, with a wait** | warehouse is starting — the first query will wait for it |
| `state` `STOPPED` | **pass, with a wait** | warehouse is stopped — it auto-starts on the first query, which will be slow |
| `state` `DELETED`/`STOPPING` | fail | warehouse is being deleted / shutting down — pick another |
| wait exceeds ceiling | fail | timed out after Ns — the workspace did not answer |

`STOPPED` and `STARTING` are **passes**. They are the ticket's explicit case: a
stopped warehouse is a state with a wait, not a misconfiguration, and blocking
registration on it would be a second dishonesty in the opposite direction.

Ceiling: `_DATABRICKS_PROBE_TIMEOUT_S = 20.0`. Both stages are plain HTTPS with
no cold extension install (unlike Snowflake's 45s, which pays for a community
extension load), and stage 2 only runs against an already-`RUNNING` warehouse.

### Where it goes

New `connectors/databricks/discovery.py` with
`probe_connection(row) -> ProbeResult | None`, mirroring
`connectors/snowflake/discovery.py`:

- resolves host/warehouse_id/catalog off the connection row and the token
  through the existing credential path (`resolve_databricks_settings` in
  `connectors/databricks/semantic_layer.py:196` is the existing resolver to
  reuse or follow);
- returns `None` when nothing is configured (the Snowflake "not configured"
  contract);
- raises `RemoteAttachHostNotAllowed` for a non-allowlisted host;
- returns a small result object carrying `ok`, a `state` string, the warehouse
  name, and whether a wait is implied.

The connector keeps its `extract.duckdb` + `_meta` contract untouched — this
adds a discovery module beside the extractor and changes no extraction path.

## Item 2 — `registered_unverified`

`app/api/admin.py` answers `{"status": "registered"}` at three sites: 6125,
6139, 6159. `registered_unverified` exists nowhere in the tree.

A row registered against a connection Agnes has never reached should say so.
Rule: when the table's source connection has no successful probe on record, the
status is `registered_unverified`; otherwise `registered`. This needs a
persisted "last verified" fact on the connection — set it in the `/test` handler
on a pass, read it in `register_table`.

Confirmed: `source_connections` (`src/db.py:555`) has **no** such column today
(`id, name, source_type, config, token_env, is_default, created_by,
created_at`), so this is a real schema change — `last_verified_at TIMESTAMP`,
NULL meaning never reached. NULL is the honest default for every pre-existing
row: an instance that upgrades has genuinely never probed any of them, so they
correctly read as unverified until someone presses Test. This is the largest and
highest-risk slice of the work; it is also the one that can land independently of
the probe.

Surfaces, all three:

- **API** — the `status` field at those three sites.
- **Admin UI** — wherever that status renders as a badge; `registered_unverified`
  gets its own `--ds-*`-token badge, not a silent fallthrough to the
  `registered` style.
- **CLI** — `agnes admin register-table` prints the result, so it prints the new
  value too. Verify against
  `tests/test_documentation_api_triple_surface.py`'s expectations.

DuckDB↔PG parity: a new column on the connections table means a `_pg.py`
sibling, a factory entry if a repo is added, a `tests/db_pg/` contract-test
extension, **and** both migration ladders — an Alembic revision (plus its line
in `migrations/shipped_revision_ids.txt`) and the matching `_vN_to_v(N+1)` step
in `src/db.py`. Check `get_heads()` before merging; a sibling migration landing
first branches the ladder.

## Item 3 — the wizard exits after step 1

`_saveDatabricksAndContinue` ends with `closeWizard(); window.location.href =
"/admin/tables";` and never calls `_setWizStep(2)`. `_saveSnowflakeAndContinue`
calls it at line 4137. Databricks admins never reach steps 2–4 (table browse,
bundle, share). The in-code comment rationalizes the early exit, so it must be
removed along with the behavior or the next reader will restore it.

Fix: on a probe pass, `_setWizStep(2)` and render the table list, matching the
Snowflake branch. On a probe failure, stay on step 1 with the probe's message —
that is the gate item 1 asks for. On a pass-with-a-wait, advance **and** show
the wait as a non-blocking note.

## Verification — sabotage first

The ticket's subject is the product claiming work it did not do, so a test that
passes against an unprobed source is the bug reproduced. For each of the three:

1. **Sabotage**: remove the probe call (item 1) / force `"registered"` (item 2) /
   restore the early `window.location.href` (item 3) and confirm a named test
   **fails**. A fix whose absence breaks nothing is not verified.
2. Then restore and confirm green.

Tests mock the Databricks HTTP layer — no test reaches a real workspace.
`tests/databricks_fake_warehouse.py` already exists on `main`; extend it rather
than adding a second fake. Cases: each row of the failure table above, with
`STOPPED`/`STARTING` asserted as **passes** and asserted to make **no**
statement call (that assertion is what pins "cheap"). Tests take
`shared_app`/`seeded_app`; no function-scoped fixture calls `create_app()`.

Lanes, both including `connectors/` (`tests/` alone skips connector tests):

```bash
.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q
```

```bash
.venv/bin/pytest tests/ connectors/ --lane fast --tb=short -n auto -q
```

Known environmental failures in a fresh container — SharePoint extraction, and a
docker-provider test that only fails as uid 0. Confirm against a clean
`origin/main` tree before blaming the diff; note in the PR body, don't chase.
Do **not** stash this working tree to do that comparison — use a separate
checkout.

`ci.yml`'s push filter is `[main, integration, "feature/**"]`, so a
`claude/*`-style branch gets no checks on push. Open the PR (draft is fine) or
dispatch `ci.yml` manually.

## Conventions checklist

- One `changelog.d/<slug>.md`, `### Fixed` for the three defects (`### Added`
  for the probe if it reads as new capability). Never touch `CHANGELOG.md`.
- No new audit action (reusing `source_connection.test`); if that changes,
  register in `src/audit_events.py`'s `CATALOG` and declare posture in
  `src/audit_posture.py`, writes via `log_safe`.
- No new route, so no new RBAC gate; `require_admin` already applies.
- Token only in an `Authorization: Bearer` header, read from the existing
  credential path. Never on argv, never in a query string.
- Vendor-agnostic throughout — `example.com`, `<your-workspace>`; no real
  workspace URLs in code, tests, fixtures, comments, commit messages, or the PR.
- Design system: `--ds-*` tokens for the new badge; extend `base_page.html` /
  `base_ds.html`, never `base.html`.

## Order of work

1. `connectors/databricks/discovery.py` + `client.py` warehouse-GET, with tests.
2. `_test_databricks_connection` branch in the existing `/test` handler.
3. Wizard: call `/test`, gate step 1, advance to step 2 (item 3 falls out).
4. `registered_unverified` — persistence, migrations both ladders, three
   surfaces.
5. Sabotage-verify all three, then both lanes.
