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

**Corrected after reading the ticket** (an earlier draft of this plan proposed a
`last_verified_at` column; that was over-engineering, and the ticket rules it
out). The predicate is **"no connection of this source_type exists"**, not "no
successful probe on record". So: **no schema change, no migration, no Alembic
revision, no parity sibling.** `source_connections` (`src/db.py:555`) is left
alone.

The defect is Keboola-shaped, not Databricks-shaped. `register-table` answers
`201 {"status": "registered"}` for a `source_type=keboola` row on an instance
with **zero** connections configured, because the validator goes permissive
whenever primary `data_source.type` is `local`/`csv` — the fresh-instance
default. The validator's own docstring names this exact failure as the one it
exists to prevent. The honest answer is `registered_unverified` **naming the
missing connection**, rather than a bare success word.

Do **not** add a register-time coordinate guard. The ticket records that one was
tried on the admin-flows branch and withdrawn: it broke
`test_admin_bq_register.py::TestRegistryAuditLog` three ways, because the
extractor reads `tc.get("source_table", tc["name"])` and
`table_id = f"{bucket}.{source_table}" if bucket else tc.get("id", tc["name"])`
— a bucket-less row is legitimate when its id is a fully-qualified Storage id,
and a register-time check cannot tell that from a broken row without guessing at
the id format. Check connection existence only. Run
`test_admin_bq_register.py` explicitly; it is the known blast radius.

Surfaces, all three:

- **API** — the `status` field at those three sites.
- **Admin UI** — wherever that status renders as a badge; `registered_unverified`
  gets its own `--ds-*`-token badge, not a silent fallthrough to the
  `registered` style.
- **CLI** — `agnes admin register-table` prints the result, so it prints the new
  value too. Verify against
  `tests/test_documentation_api_triple_surface.py`'s expectations.

No parity or migration work: the predicate reads existing `source_connections`
rows through the existing repo, so there is no new column, no ladder step, and
no contract-test extension. (This is the slice the earlier draft mis-sized as
the largest and riskiest; it is in fact the smallest.)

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
Two fakes, deliberately: `tests/databricks_fake_warehouse.py` serves the
Statement Execution API over real TLS and stays the wire-level fake, while the
probe's own tests use the duck-typed `FakeWarehouseClient` in
`tests/test_databricks_discovery.py`. The probe assertions are about which
calls the probe makes — that a `STOPPED` warehouse costs no `execute_rows` —
so standing up an HTTPS server to prove a call did NOT happen would buy
nothing and make the cheap-probe test the slowest in the suite. Cases: each row of the failure table above, with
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
4. `registered_unverified` — connection-existence predicate, three surfaces. No
   migration. Run `test_admin_bq_register.py`.
5. Sabotage-verify all three, then both lanes.

## Ticket scope map, audited on 67a7d58a5

TCRD-277's body lists eight defects, not five (the five are its *Done when*
bullets). Audited against this commit — the ticket's own line numbers are stale
because the wizard JS was extracted out of `admin_data_sources.html` into
`app/web/static/js/admin/data_sources_page.js` since it was filed:

**Already shipped** (do not re-report as open):

- *"Test connection" always fails for Snowflake/Databricks* — fixed.
  `test_connection` now dispatches on `source_type`, Snowflake has a real probe
  (`_test_snowflake_connection`), and every other type gets an honest
  `{ok: false, status: "unsupported"}`.
- *Raw upstream JSON rendered in the wizard* — fixed. `_preflight_error`
  (`app/api/admin_source_connections.py:883`) confines wire text to an
  `upstream` field.
- *Half-connection stuck with a machine name* — fixed. The provisional-name
  path at `data_sources_page.js:4637` carries a past-tense comment about the
  old behavior, and the card menu has Rename.

**In scope for this plan** (all three confirmed open):

- No warehouse probe / ungated step 1.
- `register-table` answers a bare `registered` — `registered_unverified` absent
  tree-wide.
- Databricks wizard exits after step 1.

**Open, NOT in scope for this plan** — flagged, deliberately untouched:

- *Every "connect a source" affordance should land on the form.* `?add=1` is
  passed by `admin_hub.html:433` and `chat.html:439` only. `admin_tables.html`
  (two CTAs, incl. the in-flow recovery banner) and `library.html` still link
  bare, so the admin lands on the list and presses **+ Add source** again.
- *Finishing the Snowflake wizard reopens the empty wizard.* `finishWizard()`
  (`data_sources_page.js:4807`) still calls `window.location.reload()`, which
  preserves the query string, so an entry via `?add=1` re-triggers the
  deep-link handler at step 1.

Both are small and independent of the probe. They are left out because they were
not in this task's assignment, not because they are fixed.
