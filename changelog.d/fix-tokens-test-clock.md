### Internal
- The `/admin/tokens` page tests pin the clock to their fixtures' date, so the
  "expiring" token no longer turns "expired" once the real date passes it
  (every CI run failed from 2026-10-02 12:00 UTC on).
