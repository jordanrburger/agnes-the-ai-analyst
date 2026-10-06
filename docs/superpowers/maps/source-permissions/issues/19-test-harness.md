# 19 — What sandbox and persona matrix proves the design end to end, per source?

Type: task
Status: resolved
Blocked by: —

## Question

BigQuery sandbox already built in `zdenek-databricks` (5 personas incl. the shared identity; RLS, policy tags, masking, authorized views, dataset/table IAM). Add Snowflake and SharePoint equivalents; turn the persona matrix into repeatable integration tests; record teardown steps.

## Answer

2026-09-30.

- **BigQuery sandbox: built and recorded** in [`sandbox/bigquery/`](../sandbox/bigquery/): `provision.sh` + `provision_acl.py` (transcribed from the executed steps, parametrised by `PROJECT`/`ME`; the first run in a fresh project validates the transcript), `teardown.sh`, `expected-matrix.json` (per persona × query, incl. `testIamPermissions`), `measured-2026-09-30.json` (the raw run). Live instance: GCP project `zdenek-databricks`, five personas `agnes-t-{analyst,hr,finance,none,shared}`, RLS with `SESSION_USER()`, policy tags + masking, authorized views, dataset- and table-level IAM.
- **The repeatable tests are part of the build, not of this map**: they exercise the gateway, which does not exist yet. Shape decided: `tests/e2e/source_permissions/`, skipped unless `AGNES_E2E_BQ_SANDBOX_PROJECT` is set (the repo's `AGNES_E2E_*` convention), persona tokens minted by impersonation of the `agnes-t-*` accounts. Minimum cases: every row of `expected-matrix.json` through the gateway; the ticket-11 control run concurrently (N ≥ 60, 8 workers) asserting zero cross-persona rows; `SELECT *` refusal → structured reason → `EXCEPT` retry; expired token ⇒ denial, never service identity.
- **Snowflake and SharePoint sandboxes** are needed before those sources are switched on; each needs an account we control (a Snowflake trial/dev account with row access + masking policies; a SharePoint test site with broken inheritance and an encrypted-label file). Tracked in the spec as per-source prerequisites, not as map tickets.
