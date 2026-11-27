### Changed
- **Adoption top users returns everyone in one call.** `GET /api/admin/adoption/top-users` takes `limit` up to
  2000 (was 100), so one call per window lists every person. A person's row now counts the same tokens and
  prompts as their `GET /api/admin/adoption/users/{user_id}/kpis`, including sessions recorded with only a
  username, which no longer show as a separate row (a row made only of those shows no cost), and people whose
  only activity in the window is in a session that started earlier. The telemetry
  token check behind `upload_only` and the required-telemetry list reads all tokens in one query instead of
  one per person.
