# Scripts

Utility and migration scripts for Agnes.

## Active Scripts

| Script | Purpose |
|--------|---------|
| `generate_sample_data.py` | Generate sample data for development/demo |
| `ops/graph_sizing_check.sql` | Read-only: compare an instance's table sizes, extraction tokens and graph read latency with the sizing table in `docs/DEPLOYMENT.md` |
| `duckdb_manager.py` | DuckDB database management utilities |
| `train_fast_path_head.py` | Train the Brain fast path classifier weights (one per built-in model, `src/corporate_memory/fast_path_heads/`) from labelled messages; see `docs/corporate-memory-v2.md` → *The fast path* |

## Migration Scripts (one-time use)

| Script | Purpose |
|--------|---------|
| `migrate_json_to_duckdb.py` | Migrate v1 JSON state files to DuckDB |
| `migrate_parquets_to_extracts.py` | Migrate v1 parquet layout to extract.duckdb |
| `migrate_registry_to_duckdb.py` | Migrate v1 table registry to DuckDB |
| `migrate_metrics_to_duckdb.py` | Migrate metric YAML files to DuckDB `metric_definitions` table |

## Other Top-Level Scripts

One-line purposes quoted from each script's header docstring.

| Script | Purpose |
|--------|---------|
| `audit_table_grants.py` | Does anything on this instance still depend on a direct `table` grant? |
| `audit_volume_estimate.py` | Operator script — measure how much volume `audit_log` writers create |
| `backfill_agent_runs.py` | Reconstruct `agent_runs` history from the `jobs` table |
| `backfill_corpus_chunks_tsv.py` | Backfill `corpus_chunks.tsv` on an instance whose table was too large for the migration to populate in place |
| `backfill_marketplace_rollup.py` | One-shot backfill of `usage_marketplace_item_daily` + `_window` from existing `usage_events` |
| `bench_brain_pages.py` | Time every Brain page and the API calls behind it on a live instance, in a real browser; see `docs/runbooks/brain-performance.md` |
| `bench_admin_telemetry.py` | Seed a large instance's telemetry and time the reads behind `/admin/telemetry` |
| `bench_retrieval.py` | Measure Collections retrieval at corpus sizes past its design point |
| `build_demo_extract.py` | Generate a self-contained demo `extract.duckdb` honoring the connector `_meta` contract |
| `db_state_migrator.py` | Migration subprocess orchestrator for the DB backend state machine |
| `fix_description_escapes.py` | One-shot cleanup for `table_registry.description` rows corrupted by shell-quoting |
| `generate_openapi.py` | Generate OpenAPI snapshot from the current FastAPI app |
| `leak_matrix.py` | Persona x resource leak sweep against a live instance |
| `release_cut.py` | Pure functions for the Agnes release-cut |
| `release_digest.py` | Daily Slack digest of GitHub Releases |
| `repair_data_app_grant_keys.py` | Re-key `data_app` grants that were written with an app's row id |
| `repair_mcp_materialize_debris.py` | Return write-shaped MCP tools left in `materialize` mode to `passthrough` |
| `seed_chat_landing_states.py` | Seed one agent per state the `/chat` landing can resolve |
| `seed_corporate_memory.py` | Seed synthetic corporate memory data for local development/testing |
| `seed_dummy_tables.py` | Seed `table_registry` with dummy entries across multiple buckets |
| `seed_e2e_user.py` | Idempotent seed for the e2e smoke test user |
| `seed_triple_surface_baseline.py` | Seed the triple-surface grandfather baseline (one-time, then committed) |
| `verify_everyone_scope_migration.py` | Snapshot who can see what, on a real instance, either side of migration 0098 |
| `verify_syncmap.py` | Deterministic verifier for the `CONTRIBUTING.md` sync-map rows CI does not guard |
| `install-adbc-driver.sh` | Copy the already-installed ADBC Snowflake driver into DuckDB's extension directory; refuses when the locked dependencies are missing |
| `post-edit-quality.sh` | Post-edit quality gate: ruff fix/format (blocking; a missing ruff blocks too) + mypy (advisory) on the single project Python file just edited; eslint/oxlint on edited TypeScript and the pinned oxfmt on any edited file under `web/` |
| `run-local-dev.sh` / `run-local-dev.ps1` | Run Agnes locally with auth bypass + dev-mode magic links (PowerShell sibling for Windows) |
| `smoke-test.sh` | Agnes smoke test — verifies a running instance is functional |
| `smoke_route_sweep.py` | Called by `smoke-test.sh`: GETs every parameter-free route of the OpenAPI document and the SPA route table as admin and as analyst, fails on any unexpected 5xx (an expected status from the config, or a typed 501 `requires_postgres_backend` on DuckDB, passes); exclusions, expected statuses and timeout in `smoke-route-sweep.json` |
| `smoke-test-materialized-bq.sh` | Smoke test — `query_mode='materialized'` for BigQuery |
| `sync_bundled_seed.sh` | Sync the bundled seed snapshot (`src/_bundled_seed/`) to a specific ref of the OSS seed repo |
| `tls-fetch.sh` | Fetch a TLS artifact (cert chain or private key) from a URL to a local path |
| `typecheck-core.sh` | Blocking mypy check over the listed clean packages (`CORE_MODULES`); add a package there once it has no errors |
| `c4.py` | Check, show, diff and render to Markdown the C4 model under `docs/c4/` |
| `bootstrap-gcp.sh` | One-off, idempotent GCP project bootstrap for an Agnes deployment |

## Subdirectories

| Directory | Contents |
|-----------|----------|
| `ci/` | CI helpers: `docs_only_change.py`, `ghcr_retention.py`, `install-from-lock.sh`, `stamp_build_version.py`, `verify_release_cut.py` |
| `dev/` | Developer helpers: `worktree-spawn.sh`, `worktree-link-shared.sh`, `run-local.sh`, `impacted_tests.py`, `mock_crm_mcp_server.py`, `poc_mcp_e2e.py`, C4/prompt rendering scripts |
| `ops/` | VM-side host scripts and systemd units: `agnes-auto-upgrade.sh`, `agnes-compose-file.sh`, `agnes-state-applier.{sh,service,timer}`, `agnes-tls-rotate.sh`, `post-deploy-smoke-test.sh`, `agnes-chat-sandbox-image.sh`, `agnes-metadata-harden.sh` |
| `e2e/` | Browser smoke scripts and the unstructured-data probe pack — see [`e2e/README.md`](e2e/README.md) |
| `eval/`, `stress/`, `debug/`, `ontology/`, `migrate_duckdb_to_pg/` | Evaluation harnesses, stress tests, debugging aids, ontology tooling, DuckDB→Postgres migration helpers |
