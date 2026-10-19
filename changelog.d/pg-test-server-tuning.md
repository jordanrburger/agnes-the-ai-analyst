### Internal
- **The Postgres test server keeps up with many xdist workers.** The shared
  pgserver cluster runs with `fsync`, `synchronous_commit` and
  `full_page_writes` off and `max_connections` sized to 32 per worker; a
  dedicated server keeps the Postgres durability defaults.
  `AGNES_TEST_PGDATA_ROOT`, a test-harness setting like
  `AGNES_TEST_PG_BACKEND`, can put the data directory on a RAM disk
  (`docs/migrations.md`).
- **A Postgres test that leaves a transaction open no longer stalls its
  worker.** Resetting the test database between tests waits at most 10 s for a
  lock; past that it terminates the connections left idle inside a
  transaction and fails with their pid and last query, instead of hanging
  every later test on that worker until pytest's timeout.
