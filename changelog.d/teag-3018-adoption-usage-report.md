### Added
- **Every person's usage for a date range.** `GET /api/admin/adoption/usage?since=&until=` (and
  `agnes admin telemetry adoption-usage`) returns each person's tokens by kind, prompts, sessions and cost for up to
  92 UTC days, per person or with `by=day` per person and day, with the same numbers as the admin Adoption page.
  On a Postgres-backed instance it also lists people whose only activity in the range is in a session that
  started before it.
