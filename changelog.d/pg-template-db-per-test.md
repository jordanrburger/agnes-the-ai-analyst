### Internal
- **Each Postgres test gets its own database, copied from a template.** Every
  xdist worker builds one database at alembic head and each test that takes
  `pg_engine`, `pg_engine_at_head` or the `pg` leg of `state_backend` gets
  `CREATE DATABASE ... TEMPLATE` of it, dropped at teardown, instead of a
  schema reset on a shared database. `build_seeded_client` reuses one app per
  worker (`fresh_app=True` opts out). Full suite at 32 workers: 23:37 to 10:54.
- **CI test shards steal work across xdist workers.** The `test-shard` and
  `test-pg` pytest runs pass `--dist worksteal`, so a worker that finishes its
  share takes tests from a slower one.
