---
paths: ["src/repositories/**", "src/db.py", "src/db_pg.py", "src/models/**", "migrations/**"]
---

# App-state: repositories and schema

Postgres is the only app-state backend that grows; DuckDB app-state is frozen
(A3). Analytics DuckDB and `extract.duckdb` are out of scope here.

1. Write a new repository as `src/repositories/<name>_pg.py` only, in
   `_REGISTRY` with the `PG` backend alone, plus `__all__` and a factory. Check:
   `tests/test_repository_registry.py::test_registry_backends_are_symmetric`,
   `tests/test_repository_registry_pg_first_ratchet.py`,
   `tests/db_pg/test_repo_module_pg_first_ratchet.py`.
2. Make every schema change an Alembic revision made with
   `python3 scripts/dev/new_migration.py <slug>` (it names the id and the heads
   it follows and adds the `migrations/shipped/` marker), with an exact
   `downgrade()`, and update the SQLAlchemy model — also for a table an existing pair owns. Add no
   `_vN_to_v(N+1)` step to `src/db.py`. Check:
   `tests/test_db_schema_version_frozen.py`, `tests/test_alembic_revision_ratchet.py`,
   `tests/db_pg/test_alembic_roundtrip.py`.
3. Never rename, renumber or delete a revision id, because databases that
   applied it are stranded, and never give a revision a branch deploys from a
   new parent (`docs/migrations.md` → *A revision on more than one branch*). Several heads are normal; order is written only in
   `down_revision`, never in `depends_on`. Check:
   `tests/test_alembic_revision_ratchet.py`, `tests/db_pg/test_alembic_head_order.py`.
4. Let a Postgres-only repository fail clean on a DuckDB instance: the factory
   raises `RequiresPostgresBackend`, which `app/main.py` turns into a typed
   `501`; handlers let it propagate. A swept route gets a reasoned entry in
   `_PG_ONLY_ROUTE_EXEMPTIONS`. Check: the two `tests/db_pg/*_parity_sweep.py`
   files via `assert_pg_only_exemptions_fail_clean`.
5. On an existing DuckDB↔Postgres pair, change both sides in the same PR with
   identical parameter names and an equivalent DuckDB path for any
   Postgres-only construct, and extend `tests/db_pg/test_<cluster>_contract.py`.
   Check: `tests/db_pg/test_repo_method_parity.py` (presence and names only).
6. Reach repositories only through their `*_repo()` factory, never by
   instantiating a class or calling `get_system_db()`. Check:
   `tests/test_backend_split_guard.py`.
7. Index a table that may be huge by counting rows first and, above a
   threshold, skipping the build with a warning naming the `CREATE INDEX
   CONCURRENTLY` statement, because migrations run at startup. Check: review.

Full detail: `docs/migrations.md` → *The PG-first ratchet (A3)* and *Adding a
PG-only feature (post-A3)*.
