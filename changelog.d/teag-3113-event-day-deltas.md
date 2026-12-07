### Fixed

- **The admin Adoption page now switches to its fast per-day tables on a busy instance too.** Keeping the
  per-day event counts current no longer rescans all usage events every minute, and each check first catches up
  with recent changes, so the tables become ready instead of waiting forever.

### Internal
- `usage_events` triggers write signed per-day deltas to `usage_event_day_deltas`; `usage-days-apply` adds them to
  `usage_event_counts` and `usage_skill_event_counts`, reads fold in deltas not yet applied, and the events family
  refills once in a single statement after the upgrade.
