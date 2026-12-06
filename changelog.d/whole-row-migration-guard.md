### Internal
- The test-value ratchet now refuses a test that reads whole rows (`SELECT *`, `to_jsonb(t)`,
  `row_to_json`) before a migration call (`upgrade`, `downgrade`, `stamp`, `ensure_pg_at_head`) and
  compares them with whole rows read after it, the form that broke on every later migration adding a
  column. Such a test compares the columns it seeded instead.
