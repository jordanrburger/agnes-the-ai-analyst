### Internal
- The remaining `tests/db_pg` files that built a per-test schema with `pg_engine` plus `migrate_to_head(cfg)` start from `pg_engine_at_head`, so their tests reset data in place instead of dropping and replaying the schema. Migration tests that upgrade to an intermediate revision keep `pg_engine`.
