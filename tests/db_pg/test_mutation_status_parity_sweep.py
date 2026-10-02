"""Cross-backend mutation status-parity sweep (POST/PUT/PATCH/DELETE).

Companion to the GET sweep: every parameter-free mutation route is called with
an empty JSON body on DuckDB and on Postgres (identical seed) and the HTTP
status must match. A status that differs between backends (e.g. 422 on DuckDB,
500 on Postgres) is the signature of a handler that reads state off a raw
``Depends(_get_db)`` connection during auth/validation.

Safe to run blindly: each backend client uses a per-test ephemeral database, so
a side-effecting mutation only touches a throwaway DB. Heavy / side-effecting /
binary / streaming endpoints are skipped — they're slow and an empty body
wouldn't exercise the read path meaningfully anyway.

Single test, both backends collected in-process — see ``_parity_sweep_util`` for
why (the older parametrized-fixture + module-dict pattern was dead under
``pytest -n auto``).
"""

from __future__ import annotations

from ._parity_sweep_util import (
    assert_pg_only_exemptions_fail_clean,
    build_seeded_client,
    collect_statuses,
    diff_statuses,
)

_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

# Substrings of paths to skip: heavy/side-effecting ops + binary/stream routes.
_SKIP_SUBSTR = (
    "stream",
    "sse",
    "/events",
    "trigger",
    "/run",
    "run-",
    "warmup",
    "materialize",
    "scan",
    "refresh",
    "rebuild",
    "upgrade",
    "restart",
    "shutdown",
    "export",
    "download",
    ".zip",
    ".git",
    "throw",
)

# A3 PG-first ratchet (CLAUDE.md -> "Dual-backend discipline"): mutation
# routes backed by a Postgres-only repository are expected to diverge
# (DuckDB has no implementation) — list them here (route -> one-line reason)
# instead of letting the sweep flag them. `assert_pg_only_exemptions_fail_clean`
# below still requires each one to fail CLEAN (a typed 501) on DuckDB, not
# crash or merely return some unrelated 4xx. The mechanism itself is proven in
# `tests/db_pg/test_pg_only_route_exemption_mechanism.py`.
#
# First PG-only route (Track C): the fact graph over Collections
# (docs/superpowers/specs/2026-08-27-fact-graph-over-collections-design.md).
# `POST /api/graph/search` reaches ``graph_repo()`` with an empty (all-fields-
# optional) body, so it genuinely diverges: DuckDB -> typed 501, Postgres ->
# 200 (empty result set, nothing seeded). `POST /api/graph/neighbors` is
# deliberately NOT listed — its required `subject_id` field 422s identically
# on both backends BEFORE the repo is ever reached (Pydantic validation runs
# ahead of the handler body), so it never diverges and needs no exemption.
# `GET /api/graph/{subject_id}/claims` is a path-param route, out of scope
# for both sweeps by construction (`collect_statuses` skips any path
# containing "{") — same treatment as every other path-param endpoint here.
#
# Build order step 4 (write path): `POST /api/graph/ingest` is also
# genuinely parameter-free (every field on GraphIngestRequest defaults to an
# empty list) and reaches `graph_repo().ingest_batch(...)` before any of
# ingest's OWN validation — DuckDB -> typed 501, Postgres -> 200 (an empty
# batch's run report, nothing seeded). `PUT`/`DELETE
# /api/graph/corrections/{subject_kind}/{subject_id}` are path-param routes,
# out of scope for the same construction reason as `claims` above.
_PG_ONLY_ROUTE_EXEMPTIONS: dict[str, str] = {
    "POST /api/admin/processes/restart": (
        "a restart request writes `process_restart_requests`, a PG-only table "
        "(0174_process_restart_requests, spec 2026-09-29, A3 ratchet); the gate resolves before "
        "body validation"
    ),
    "POST /api/telemetry/web-journeys": (
        "storing a journey sample writes `web_journey_samples`, a PG-only table "
        "(0172_web_journey_samples, #2951, A3 ratchet); the gate resolves before body validation"
    ),
    "POST /api/admin/session-analysis/backfill/estimate": (
        "the estimate reports analyzed_count via session_facets_repo().count_rows(), a "
        "PG-only repo (0122_session_facets, A3 ratchet) -- DuckDB has no implementation to "
        "resolve; see src/repositories/session_facets_pg.py"
    ),
    "POST /api/admin/sessions/views": (
        "saving a named filter set writes `session_saved_views`, a PG-only table "
        "(0144_session_saved_views, A3 ratchet)"
    ),
    "POST /api/admin/semantic-model/coverage/tags": (
        "coverage tagging writes `resource_source_tags`, a PG-only table (F4.1)"
    ),
    "POST /api/semantic-feedback": "filing feedback writes `semantic_feedback`, a PG-only table (F4.5)",
    "POST /api/admin/semantic-layer/mutes": ("muting a check writes `semantic_health_mutes`, a PG-only table (F4.3)"),
    "POST /api/admin/semantic-auto-draft-sweep": (
        "the sweep's dedup flag (table_registry.mark_semantic_draft_pending / "
        "clear_semantic_draft_pending) is a Postgres-only column (semantic-"
        "phase5 wave 2, A3 PG-first ratchet) — no DuckDB implementation exists"
    ),
    "POST /api/admin/grants/reconcile-everyone-scope": (
        "resource_grants.reconcile_everyone_scope is Postgres-only — the frozen "
        "DuckDB ladder has no `scope` column, so there is no half-converted "
        "state to close there; the DuckDB sibling raises the typed "
        "RequiresPostgresBackend (see src/repositories/resource_grants.py)"
    ),
    "POST /api/facts/search": (
        "the retired `/api/facts/*` alias of the route above (app/api/graph.py::legacy_router, one release of grace) -- SAME handler, so it reaches the same PG-only graph_repo() and diverges identically. Remove with the legacy router."
    ),
    "POST /api/graph/search": (
        "graph_repo() is PG-only (A3 ratchet) -- DuckDB has no implementation "
        "to resolve; see src/repositories/graph_pg.py"
    ),
    "POST /api/facts/ingest": (
        "the retired `/api/facts/*` alias of the route above (app/api/graph.py::legacy_router, one release of grace) -- SAME handler, so it reaches the same PG-only graph_repo() and diverges identically. Remove with the legacy router."
    ),
    "POST /api/graph/ingest": (
        "graph_repo() is PG-only (A3 ratchet) -- DuckDB has no implementation "
        "to resolve; see src/repositories/graph_pg.py"
    ),
    # Service accounts (issue #1534): the router-level `_require_pg_backend`
    # dependency runs BEFORE FastAPI validates the request body, so an empty
    # body 501s on DuckDB before ever reaching Pydantic validation, while on
    # Postgres the dependency passes and the (required name/slug) body then
    # 422s -- a real, unavoidable divergence given `name`/`slug` are
    # required fields, not the "genuinely reaches the repo on both" shape
    # POST /api/graph/ingest is above.
    "POST /api/admin/service-accounts": (
        "the router-level PG-backend guard answers 501 before FastAPI "
        "validates the required name/slug body on DuckDB, while Postgres "
        "reaches body validation first (422) -- see "
        "app/api/admin_service_accounts.py"
    ),
    # Ontology builder draft persistence (spec §13.2). `name` defaults, so an
    # empty body reaches ontology_drafts_repo().create() before any other
    # validation -- DuckDB -> typed 501, Postgres -> 201 (a fresh empty
    # draft). `PUT`/`DELETE .../drafts/{id}` and the `/import`/`/save`
    # sub-routes are path-param routes, out of scope for this sweep by
    # construction. `POST /api/admin/ontology/dry-run` is NOT listed --
    # `collection_id`/`file_id` have no default, so an empty body 422s
    # identically on both backends before ontology_drafts_repo() (which it
    # doesn't even call) is ever reached.
    "POST /api/admin/ontology/drafts": (
        "ontology_drafts_repo() is PG-only (A3 ratchet) -- DuckDB has no "
        "implementation to resolve; see src/repositories/ontology_drafts_pg.py"
    ),
    # External SSO login config (design 2026-08-28). The two DELETEs and the
    # test-config POST are parameter-free and reach sso_config_repo() (the
    # last-login-door guard's availability probe swallows
    # RequiresPostgresBackend by contract, so the repo call in the handler
    # body is what raises) -- DuckDB -> typed 501, Postgres -> 404 (nothing
    # configured). The two PUTs carry required bodies, so an empty body 422s
    # identically on both backends before any repo is reached.
    "DELETE /api/admin/sso/client-secret": (
        "sso_config_repo() is PG-only (A3 ratchet) -- DuckDB has no "
        "implementation to resolve; see src/repositories/sso_config_pg.py"
    ),
    "DELETE /api/admin/sso/config": (
        "sso_config_repo() is PG-only (A3 ratchet) -- DuckDB has no "
        "implementation to resolve; see src/repositories/sso_config_pg.py"
    ),
    "POST /api/admin/sso/test-config": (
        "sso_config_repo() is PG-only (A3 ratchet) -- DuckDB has no "
        "implementation to resolve; see src/repositories/sso_config_pg.py"
    ),
    # Issue reporting (step 1). `title` is required, no default -- same shape
    # as `POST /api/semantic-feedback` above: the repo dependency resolves
    # (and raises RequiresPostgresBackend on DuckDB) BEFORE FastAPI validates
    # the body, so an empty `{}` 501s on DuckDB rather than 422ing.
    "POST /api/issues": "filing an issue report writes `issue_reports`, a PG-only table (issue reporting step 1)",
    # Artifacts (spec 2026-09-15, plan Task 6). Every field on
    # `ArtifactCreate` is optional, so `{}` passes Pydantic validation and
    # the `_service` dependency (which resolves `artifacts_repo()` FIRST)
    # is what raises -- DuckDB -> typed 501, Postgres -> either a real 201
    # (an untitled markdown-less create would actually 400 invalid_content
    # inside the handler once reached) or the clean 503 storage_unavailable
    # this sweep's environment has no artifacts bucket configured for.
    # Either way the two backends diverge by construction, same shape as
    # `POST /api/facts/search` above.
    "POST /api/artifacts": "artifacts_repo() is PG-only (A3 ratchet); see src/repositories/artifacts_pg.py",
    # Design systems (spec §12). `slug`/`name` are required on
    # `DesignSystemCreate`, but `_repo` (design_systems_repo(), PG-only) is
    # a route dependency resolved before Pydantic validation runs -- same
    # empty-body-501s-on-DuckDB-first shape as the ontology drafts row above.
    "POST /api/design-systems": (
        "design_systems_repo() is PG-only (A3 ratchet); see src/repositories/design_systems_pg.py"
    ),
    # Same `_repo` dependency as the row above, so DuckDB answers the typed
    # 501 before the handler runs; on Postgres the handler is reached and
    # answers 503 because this sweep configures no artifacts bucket.
    "POST /api/admin/design-systems/import-examples": (
        "design_systems_repo() is PG-only (A3 ratchet); see src/repositories/design_systems_pg.py"
    ),
    # Readers' watch channels ride the same `_service` dependency as
    # `POST /api/artifacts`: DuckDB answers the typed 501, Postgres reaches
    # the service and answers 503 because this sweep configures no bucket.
    "POST /api/me/artifact-watch-channels": (
        "artifacts_repo() is PG-only (A3 ratchet); see src/repositories/artifacts_pg.py"
    ),
    # Send test records its outcome (and its hourly rate-limit counter) in
    # PG-only tables (0169_usage_telemetry_state); DuckDB answers the typed
    # 501 before anything is sent. `PUT/DELETE .../headers` write the
    # `system_secrets` vault row (a frozen pre-A3 pair) -- no entry.
    "POST /api/admin/artifacts/usage-telemetry/test": (
        "artifacts_repo() is PG-only (0169_usage_telemetry_state, A3 ratchet); see src/repositories/artifacts_pg.py"
    ),
    # Dismiss-all on the Schedules tab stamps `agent_runs` rows, and run
    # history is Postgres-only; DuckDB answers the typed 501.
    "POST /api/v1/agent-runs/attention/acknowledge": (
        "agent_runs_repo() is PG-only (A3 ratchet); see src/repositories/agent_runs_pg.py"
    ),
    "DELETE /api/admin/wallet/key": (
        "wallet_repo() is PG-only (0184_agent_wallet, A3 ratchet); see src/repositories/wallet_pg.py"
    ),
    "POST /api/v1/wallet/freeze": (
        "wallet_repo() is PG-only (0184_agent_wallet, A3 ratchet); see src/repositories/wallet_pg.py"
    ),
    "POST /api/v1/wallet/unfreeze": (
        "wallet_repo() is PG-only (0184_agent_wallet, A3 ratchet); see src/repositories/wallet_pg.py"
    ),
}


def test_mutation_status_is_identical_across_backends(tmp_path, monkeypatch, pg_engine):
    # graph.enabled defaults OFF (the router-level 404 gate would otherwise
    # make BOTH backends answer 404 identically, hiding the PG-only
    # divergence the exemption above is supposed to prove) — force it on for
    # the duration of this sweep so `assert_pg_only_exemptions_fail_clean`
    # genuinely exercises `graph_repo()` on DuckDB.
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")

    duck_client, duck_token = build_seeded_client("duckdb", tmp_path / "duck", monkeypatch, pg_engine)
    duck = collect_statuses(duck_client, duck_token, methods=_METHODS, skip_substr=_SKIP_SUBSTR)
    # Must run here, before `build_seeded_client("pg", ...)` below repoints
    # AGNES_DB_URL — the repo factory reads the backend live on every call,
    # so re-querying `duck_client` after that point would silently exercise
    # Postgres repos through DuckDB-configured routes.
    assert_pg_only_exemptions_fail_clean(duck_client, duck_token, _PG_ONLY_ROUTE_EXEMPTIONS)

    # The fail-clean check MUST run before the pg client is built:
    # build_seeded_client("pg", ...) sets AGNES_DB_URL, and use_pg() reads it
    # live on every *_repo() call, so after that point requests through the
    # "DuckDB" client resolve repos on Postgres and the typed-501-on-DuckDB
    # check would exercise the wrong backend. Ordering pinned by
    # test_pg_only_route_exemption_mechanism.py::
    # test_sweeps_run_fail_clean_check_before_pg_client_build.
    assert_pg_only_exemptions_fail_clean(duck_client, duck_token, _PG_ONLY_ROUTE_EXEMPTIONS)

    pg_client, pg_token = build_seeded_client("pg", tmp_path / "pg", monkeypatch, pg_engine)
    pg = collect_statuses(pg_client, pg_token, methods=_METHODS, skip_substr=_SKIP_SUBSTR)

    divergences = diff_statuses(duck, pg, exempt=_PG_ONLY_ROUTE_EXEMPTIONS)
    assert not divergences, "Mutation status diverges between DuckDB and Postgres (backend-split):\n" + "\n".join(
        f"  {k}: duck={d} pg={g}" for k, (d, g) in sorted(divergences.items())
    )
