### Fixed

- Migration `0709_artifact_prepared_numbers` runs on a database that already has the prepared-numbers tables, so an instance of a side branch that ported them can take `main`.

### Internal

- `scripts/verify_syncmap.py` blocks a change that gives a revision already on the base branch a new parent (`migration-reparented`). `docs/migrations.md` → "A revision on more than one branch" covers cherry-picks, side-branch merges and the red checks they cause.
