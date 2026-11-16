### Internal

- `update_mandate_for` and `effective_status` (wallet mandates) and the Conversation Taxonomy `window_since` take an optional `now`, so two tests no longer start failing once the wall clock passes their fixed fixture dates (a mandate seeded to expire on 2026-12-31 and conversations seeded on 2026-10-17 read through a 30-day window).
