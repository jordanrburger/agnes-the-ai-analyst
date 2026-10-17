### Internal
- **The Postgres test server keeps up with many xdist workers.** The disposable
  pgserver cluster runs with `fsync`, `synchronous_commit` and
  `full_page_writes` off and `max_connections` sized to 32 per worker, and
  `AGNES_TEST_PGDATA_ROOT` can put its data directory on a RAM disk
  (`docs/migrations.md`).
