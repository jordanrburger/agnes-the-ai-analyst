### Internal
- **Two pull requests that add an Alembic revision on the same parent now
  conflict in git as soon as one lands**, instead of failing every `test-pg`
  shard and `docker-build` in the merge queue with "Multiple head revisions are
  present". `migrations/HEAD` holds the chain's head and every migration PR
  rewrites it; `python3 scripts/dev/renumber_migration.py` re-parents and
  renumbers only the branch's own revisions, their markers and references in
  one command, and never one `main` already has. Guarded by
  `tests/test_alembic_revision_ratchet.py` (now in the smoke set) and the
  `migration-head-file` check in `scripts/verify_syncmap.py`. See
  `docs/migrations.md` → "Two pull requests on the same parent".
