# Playbook: repository / method — PG-first (A3 ratchet)

**The DuckDB app-state backend is frozen** (see `CLAUDE.md` → "Dual-backend
discipline"). A brand-new app-state repository is **Postgres-only** — no
DuckDB module, no DuckDB `_REGISTRY` entry. Existing DuckDB↔PG pairs stay
maintained (a method added to one side still needs its sibling), but no new
pair may be created. Reach every repo via the `*_repo()` factory, never
instantiate a repo class directly.

## New repository (the default case) — PG-only

1. `src/repositories/<name>_pg.py` — Postgres impl: `class <Name>PgRepository`
   taking a SQLAlchemy `Engine`; `sa.text(...)` with `:named` binds; reads under
   `with self._engine.connect()`, writes under `with self._engine.begin()`. Shape:
   `src/repositories/sync_state_pg.py::SyncStatePgRepository`. **No `src/repositories/<name>.py`
   DuckDB module.**
2. `src/repositories/__init__.py` — THREE edits:
   - add `"<name>_repo"` to `__all__`;
   - add a `_REGISTRY` entry with **only** the `PG` backend:
     `"<name>": {PG: ("src.repositories.<name>_pg", "<Name>PgRepository")}`;
   - add the factory fn `def <name>_repo() -> Any: return _build("<name>")`.
3. No test of its own by default; add `tests/db_pg/test_<name>_pg.py` only for non-obvious logic (constraints, concurrency) per `CONTRIBUTING.md` → *Tests are the exception, not the default*.
4. A route that can reach this repo while the active backend is DuckDB
   raises `src.repositories.RequiresPostgresBackend` automatically (the
   factory does this for any PG-only entry) — the app-wide handler in
   `app/main.py` turns it into a `501`. If the route is swept by
   `tests/db_pg/test_get_status_parity_sweep.py` /
   `test_mutation_status_parity_sweep.py`, add `"METHOD path": "<one-line
   reason>"` to that file's `_PG_ONLY_ROUTE_EXEMPTIONS` (a `dict[str, str]`
   — an empty/missing reason fails its own guard).

Full recipe with worked examples: `docs/migrations.md` → "Adding a PG-only
feature".

## Extending an EXISTING DuckDB↔PG pair (no schema change)

Only applies to a repo that already has both `src/repositories/<name>.py`
and `src/repositories/<name>_pg.py` — e.g. a new query method over columns
that already exist. A genuine schema change (new column/table) on an
existing pair is **still PG-only** (see above) — the freeze doesn't care
whether the table predates the ratchet.

1. `src/repositories/<name>.py` — add the method to the DuckDB impl.
2. `src/repositories/<name>_pg.py` — add the matching method (identical
   parameter names; PG may add defaulted params, never drop one).
3. `tests/db_pg/test_<name>_contract.py` — extend with the new behavior,
   parametrized `["duckdb", "pg"]`. Model it on
   `tests/db_pg/test_mcp_sources_contract.py`.

## Query cost at the largest instance's size

A query on a table that grows with content (`corpus_chunks`,
`corpus_chunk_vectors`, `chat_messages`, the audit log, search vectors) runs
on instances with tens of millions of rows, and many such reads run under a
statement time bound (`bounded_statements` / `capped_statements` in
`src/db_pg.py`; each backlog read of the embedding backfill gets 5 s). A small
test database hides both failures release QA found in that backfill
(TEAG-3175).

**The rule.** A new or changed query on such a table whose work can grow with
the table (a scan, a filter evaluated per row, a walk to the next unfinished
row) shows in the PR its analyzed plan from a production-size local or staging
copy: `EXPLAIN (ANALYZE, BUFFERS)` on Postgres, `EXPLAIN ANALYZE` on the
DuckDB side of a repository pair. The plan fails on avoidable work that grows
with the table: a walk past finished rows, a scan where an index could narrow
the rows, a filter that discards most of a table it reads. Work an index needs
(the recheck of a trigram or GIN index's candidates) and rows the result
inherently needs (an exact count over every matching entry) are allowed when
the plan shows a bounded candidate volume and the measured time fits the
statement's budget. A point lookup on a unique key needs no evidence, nor does
an index access that stops after a small bounded number of entries (an
indexed `EXISTS`, or a `LIMIT` with no residual filter or sort and no large
`OFFSET`: skipped entries count); deep `OFFSET` pagination and a query that
must visit every row matching a non-unique key can read millions of rows and
do. For a write (`UPDATE`, `DELETE`, `INSERT ... SELECT`), take the analyzed
plan on a disposable copy, or inside an explicit transaction that ends in
`ROLLBACK` only when every effect is transactional (a sequence advanced by an
`INSERT` is not rolled back). On a live
instance run only plain `EXPLAIN` and follow the stop rules of
[`docs/runbooks/querying-production-db.md`](../../../../docs/runbooks/querying-production-db.md):
`EXPLAIN ANALYZE` executes the query.

The two shapes that broke:

- **A function that inspects a wide value in a filter.** `cardinality()`,
  `array_length()`, `length()`, a JSONB operator or a cast that inspects a
  vector, array, JSONB or long text value can detoast every row the scan
  visits. Filter on a narrow column or a stored flag instead, or keep the
  check out of the steady state; a predicate an index answers (a JSONB
  containment on a GIN index) is fine when the plan shows it.
- **A backlog walk past finished rows.** `WHERE embedding IS NULL ... AND id >
  :after ORDER BY id LIMIT :n` walks the primary key past every finished row,
  and a fresh run starts at the beginning of the key range. An index whose
  predicate is exactly "unfinished" (a partial index `ON t (id) WHERE
  embedding IS NULL`, or a B-tree on `(status, id)` for a status column) keeps
  the walk proportional to what is left. When "finished" is decided elsewhere
  (a model-specific vector in `corpus_chunk_vectors` while the legacy column
  stays null), the partial index does not bound the walk: show the plan from a
  nearly drained backlog in that state.

Review only ([`REVIEW.md` section 12](../../../../REVIEW.md#12-defect-classes-a-test-database-hides)).

## Guards that fail if you skip a step

| Skipped | Failing test |
|---|---|
| Registering a NEW repo with a DuckDB backend (either full pair or DuckDB-only) | `tests/test_repository_registry.py::test_registry_backends_are_symmetric` + `tests/test_repository_registry_pg_first_ratchet.py` |
| A NEW plain (non-`_pg.py`) module under `src/repositories/` | `tests/db_pg/test_repo_module_pg_first_ratchet.py` |
| `_REGISTRY` entry / asymmetric backends on an existing pair | `tests/test_repository_registry.py::test_registry_backends_are_symmetric` |
| `__all__` / factory fn | `tests/test_repository_registry.py::test_every_public_factory_has_a_registry_entry` |
| Existing-pair PG side missing a public method the DuckDB side has | `tests/db_pg/test_repo_method_parity.py` |
| Direct `XRepository(conn)` instead of factory | `tests/test_backend_split_guard.py` |
| `get_system_db()` in a handler | `tests/test_backend_split_guard.py` |
| PG-only route not failing clean (raw 500) on a DuckDB-backed instance | `tests/db_pg/_parity_sweep_util.py::assert_pg_only_exemptions_fail_clean` |
| Semantic drift (e.g. JSON dict vs str) | the existing pair's `tests/db_pg/test_<name>_contract.py` |

## Steps

1. Write the PG repo. (Existing-pair method addition: write both sides and
   extend the pair's contract test.)
2. Make the `__init__.py` edits — PG-only `_REGISTRY` shape for a new repo.
3. Green the registry/parity guards (and the contract test for a pair).

## Anchors

- factory `_build` / `_REGISTRY` / `_ARG_PROVIDERS` / `RequiresPostgresBackend`: `src/repositories/__init__.py`
- frozen-list ratchets: `tests/test_repository_registry_pg_first_ratchet.py`, `tests/db_pg/test_repo_module_pg_first_ratchet.py`
- PG-only-route exemption mechanism: `tests/db_pg/_parity_sweep_util.py`, proven in `tests/db_pg/test_pg_only_route_exemption_mechanism.py`
- paired example (frozen pre-A3 pair): `src/repositories/sync_state.py` + `src/repositories/sync_state_pg.py`
- contract example: `tests/db_pg/test_mcp_sources_contract.py`
