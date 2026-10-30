### Internal
- Postgres tests that share one schema per module now clear its tables before
  each test as well as after. A teardown cut short by the per-test timeout
  used to leave rows behind, so the automatic rerun failed with a duplicate
  `admin1` user and ejected the merge-queue group.
