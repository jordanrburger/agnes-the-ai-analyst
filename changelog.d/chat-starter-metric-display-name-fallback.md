### Fixed
- **A metric with no display name no longer shows its raw id to readers.**
  Chat landing's starter questions, the knowledge topics' definitions and the
  Library's related definitions now humanize an id-shaped metric name
  (`active_headcount` → "Active Headcount", `revenue/mrr` → "Revenue Mrr") when
  no `display_name` is set, e.g. for a metric imported from YAML without one.
  A declared `display_name` is still shown exactly as written.
