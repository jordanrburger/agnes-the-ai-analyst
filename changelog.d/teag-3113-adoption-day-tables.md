### Changed

- **The admin Adoption cards, trend chart, top users and usage report answer in well under a second on a large
  instance, with the same numbers as before.** They read per-day usage tables once those are filled and checked,
  and fall back to the previous reads while the tables are filling, behind by many changes, or found to differ. The
  usage report by day now builds only the days the requested page covers.

### Internal
- Postgres instances keep per-day usage tables (`usage_activity_rows`, `usage_activity_days`,
  `usage_activity_day_sessions`, `usage_session_days`, `usage_event_counts`, `usage_skill_event_counts`). Triggers on
  `usage_session_summary`, `usage_turn_days` and `usage_events` note every change in `usage_days_pending`; the jobs
  `usage-days-apply` (every minute), `usage-days-build` (every 5 minutes, fills and checks a family once) and
  `usage-days-check` (daily, compares the last 7 settled days) keep the tables equal to the previous reads.
- Usage events are written in multi-row statements of up to 1,000 rows, and the usage reset deletes events in
  statements of 200,000 rows within one transaction.
