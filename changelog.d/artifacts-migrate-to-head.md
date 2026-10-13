### Internal
- The artifacts service tests build their per-test schema with `migrate_to_head` (one real migration per process, then a replayed dump) instead of running every Alembic migration for each test, and the `migrate_to_head` guard now covers `tests/artifacts` too.
