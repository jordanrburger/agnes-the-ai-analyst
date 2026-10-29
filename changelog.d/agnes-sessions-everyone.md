### Changed
- **Everyone's sessions get their own table, so `agnes_sessions` always means your own.**
  With the `features.usage_visible_to_everyone` switch on, everyone's sessions are now in
  a separate table, `agnes_sessions_everyone`, instead of widening `agnes_sessions`. A
  query, artifact or dashboard written against `agnes_sessions` no longer starts counting
  other people when an admin flips the switch. The new table lists every session except
  the ones another person marked private, to every signed-in person who holds the
  `agnes-usage` package (admins included), carries a scope note saying private sessions
  are left out, and exposes a fixed list of columns (who, where, when, activity counts,
  main model, tokens). With the switch off it is left out of the catalog and a query on it
  answers 403; chat agents and shared conversations cannot read it. See
  `docs/feature-flags.md`.
