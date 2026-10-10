### Internal
- `test_knowledge_packaging_lease_released_on_exception` no longer flakes in
  the merge queue. It opened by asserting that `pg_locks` held no advisory lock
  at all, but `pg_locks` covers the whole Postgres server, and the xdist
  workers of a `test-pg` job share one server with a database each, so any
  other worker holding an advisory lock failed it with `assert 1 == 0`. The
  test now checks only its own lease key, which advisory locks scope to the
  test's database.
