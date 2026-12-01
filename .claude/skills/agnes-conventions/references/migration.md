# Playbook: schema migration — PG-first (A3 ratchet)

**The DuckDB migration ladder in `src/db.py` is frozen** (see `CLAUDE.md` →
"Dual-backend discipline"). Every new schema change — new table, new column,
new index — is **Alembic-only**. There is no matching `_vN_to_v(N+1)` step to
write, and `SCHEMA_VERSION` must not move.

## Alembic side (`migrations/versions/`) — the only ladder that advances

1. Create `migrations/versions/00NN_<desc>.py`, `down_revision` chained to
   the current head (no `_v<N>` suffix tied to a DuckDB version — there is
   no longer a corresponding one):

   ```python
   revision = "00NN_<desc>"
   down_revision = "<previous revision id>"

   def upgrade() -> None: ...   # op.create_table / op.add_column
   def downgrade() -> None: ...  # exact inverse
   ```

2. Run `python3 scripts/dev/renumber_migration.py`. It creates the empty
   marker file `migrations/shipped/<revision_id>` — the append-only directory
   of every id that ever shipped (issue #2086) — and rewrites the one line of
   `migrations/HEAD` to the new id, re-parenting your revision first if `main`
   moved. `tests/test_alembic_revision_ratchet.py` (smoke set) fails until
   both are there. When `migrations/HEAD` later conflicts with `main`, another
   PR took your parent: merge `main` and run the same command — it renumbers
   only your branch's own revisions, never one `main` already has, and
   writes a boot repair in `migrations/renumbered/` for every old id a remote
   branch carries, since its dev image may have applied it. See
   `docs/migrations.md` → "Two pull requests on the same parent".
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
2. Alembic: new revision (up + down), chained to head; then run
   `python3 scripts/dev/renumber_migration.py`, which adds the empty marker
   file `migrations/shipped/<revision_id>` and rewrites `migrations/HEAD`.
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
