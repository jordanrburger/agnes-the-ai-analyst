### Internal
- **Migration `0555_debug_ro_role` no longer fails when several processes
  migrate databases on one Postgres cluster at once.** The process that loses
  the race to create the cluster-wide `agnes_debug_ro` role now ignores the
  duplicate and still grants the role its read access, instead of stopping with
  a unique-key error on `pg_authid_rolname_index`. This broke parallel `test-pg`
  workers; an instance migrates from one process and was not affected.
