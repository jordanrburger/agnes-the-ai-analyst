# Playbook: schema migration — PG-first (A3 ratchet)

**The DuckDB migration ladder in `src/db.py` is frozen** (see `CLAUDE.md` →
"Dual-backend discipline"). Every new schema change — new table, new column,
new index — is **Alembic-only**. There is no matching `_vN_to_v(N+1)` step to
write, and `SCHEMA_VERSION` must not move.

## Alembic side (`migrations/versions/`) — the only ladder that advances

1. Run `python3 scripts/dev/new_migration.py <slug>`. It writes
   `migrations/versions/YYMMDD_<slug>.py` (the id is 32 characters at most and
   never changes) with `down_revision` set to every head of your tree, and the
   empty marker `migrations/shipped/<revision_id>`. Fill in the two functions:

   ```python
   def upgrade() -> None: ...   # op.create_table / op.add_column
   def downgrade() -> None: ...  # exact inverse
   ```

2. The date in the id is only a name. Order comes from `down_revision` alone,
   so two PRs that each add a revision leave two heads and never conflict in
   git. Never use `depends_on`. `tests/db_pg/test_alembic_head_order.py`
   upgrades the heads in every order; when it fails after merging `main`, point
   your `down_revision` at the sibling now on `main` (replacing the parent it
   descends from) and reset any dev database that applied your revision. Never
   rename a revision. See `docs/migrations.md` → "Two pull requests that add a
   migration".
   A revision already on a branch that instances deploy from is never
   re-pointed. Before a cherry-pick, a merge between long-lived branches, or a
   red migration check on one, read `docs/migrations.md` → "A revision on more
   than one branch": its table maps each failure to the fix.
   All pending revisions run in one transaction (`docs/migrations.md` →
   "Running migrations"). For a table carrying a
   `DEFERRABLE INITIALLY DEFERRED` constraint, put every `ALTER TABLE` before
   any row change in a revision, and end a revision that changes its rows with
   `SET CONSTRAINTS <name> IMMEDIATE` then `SET CONSTRAINTS <name> DEFERRED`,
   or Postgres refuses a later `ALTER` with "pending trigger events".
3. Update `src/db_pg.py` `Base.metadata` (the SQLAlchemy models) to match
   the new structural change — same as always.
4. Build the repository **PG-only**: `src/repositories/<name>_pg.py`, no
   DuckDB sibling. See `references/repo-parity.md`.

## DuckDB side (`src/db.py`) — do not touch

- `SCHEMA_VERSION` stays at `FROZEN_DUCKDB_SCHEMA_VERSION` (currently 124).
  Do not write a new `_vN_to_v(N+1)` function; do not bump `SCHEMA_VERSION`.
- `tests/test_db_schema_version_frozen.py` is the gate — it fails if
  `SCHEMA_VERSION` moves past the frozen constant.
- The DuckDB ladder for *existing* tables (pre-A3) is unaffected and stays
  exactly as it was — this freeze only stops it from growing further, it
  does not touch what is already there.

## Persisted renderings are schema too

A rendering whose bytes are hashed or signed and later verified against a
stored value (a workspace export manifest's `revision`, a stored checksum or
signature) is a frozen format. Changing the renderer changes what every stored
value verifies against: chat workspace exports hashed before 2026-11-04 were
refused after a transcript header changed (agnes#8850). A cache validator such
as an ETag is not one: a mismatch is meant to send the new bytes.

Change such a renderer only together with one of:

- a format version stored next to the value, and a verifier that picks the
  renderer of that version;
- a fallback that recomputes with a frozen copy of the old renderer when the
  current one does not match (how #8850 fixed it, for manifests that record a
  history cursor);
- a migration that rewrites the stored values, which first verifies each one
  against the old format and leaves a mismatch refused rather than blessing it
  with a fresh hash.

Every reader of the stored value must use it, for every stored shape: a
fallback on one path while another path still compares only the current
rendering leaves old records failing there. A genuine mismatch stays refused.
The PR names the stored values the old format produced and how each still
verifies. Review only ([`REVIEW.md` section 12](../../../../REVIEW.md#12-defect-classes-a-test-database-hides)).

## Integration gates

- `tests/test_db_schema_version_frozen.py` — `SCHEMA_VERSION` must equal
  `FROZEN_DUCKDB_SCHEMA_VERSION`; fails if a new `_vN_to_v(N+1)` step (or a
  bare version bump) appears.
- `tests/test_db_schema_version.py` — unaffected by the freeze and still the
  integration gate for the frozen ladder's existing (pre-A3) steps: it drives
  old DuckDB files up through them and asserts they land at `SCHEMA_VERSION`.
  A bugfix to one of those existing `_vN_to_v(N+1)` functions still needs a
  green run here; only a NEW step is disallowed (that's
  `test_db_schema_version_frozen.py`'s job).
- `tests/db_pg/test_alembic_roundtrip.py` — upgrade/downgrade roundtrips +
  `test_no_model_migration_drift` (autogenerate diff vs `Base.metadata` must be
  empty → this is why you update `src/db_pg.py`).
- `tests/test_repository_registry_pg_first_ratchet.py` +
  `tests/db_pg/test_repo_module_pg_first_ratchet.py` — no new DuckDB-backed
  `_REGISTRY` entry or repo module (the repo-side half of the same freeze;
  see `references/repo-parity.md`).

## Steps

1. A new table/column needs no test of its own; the Alembic roundtrip and drift gates in step 5 cover it.
2. Alembic: `python3 scripts/dev/new_migration.py <slug>`, then fill in up and
   down. It adds the empty marker file `migrations/shipped/<revision_id>`.
3. Update `src/db_pg.py` `Base.metadata`.
4. Do NOT touch `src/db.py` / `SCHEMA_VERSION`.
5. Green `test_db_schema_version_frozen.py` + `test_alembic_roundtrip.py`
   + `tests/test_alembic_revision_ratchet.py`.

## Anchors

- `SCHEMA_VERSION` / `FROZEN_DUCKDB_SCHEMA_VERSION`: `src/db.py`
- gates: `tests/test_db_schema_version_frozen.py` (freeze ceiling),
  `tests/test_db_schema_version.py` (existing pre-A3 ladder steps),
  `tests/db_pg/test_alembic_roundtrip.py`
- full developer recipe with worked examples: `docs/migrations.md` → "Adding
  a PG-only feature"
