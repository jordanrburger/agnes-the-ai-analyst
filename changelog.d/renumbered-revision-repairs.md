### Internal
- **Renumbering a pushed Alembic revision no longer strands its branch's dev
  database.** When the commit that added an old id is on any remote branch,
  `scripts/dev/renumber_migration.py` writes a boot repair in
  `migrations/renumbered/<old id>.json`, updates older repairs that stamped a
  renumbered id, and never reuses an old id of the same branch.
  `src/db_pg.py` merges those files into `RENUMBERED_REVISION_REPAIRS`, so the
  dev image's next boot repairs the database instead of refusing it as
  stranded. `scripts/verify_syncmap.py` refuses deleting or renaming a repair
  file. See `docs/migrations.md` → "Two pull requests on the same parent".
