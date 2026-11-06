### Fixed
- **A metric with no display name no longer shows its raw id to readers.**
  Chat landing's starter questions, the knowledge topics' definitions and the
  Library's related definitions now humanize an id-shaped metric name
  (`active_headcount` → "Active Headcount", `revenue/MRR` → "Revenue MRR"),
  and `agnes admin metrics import` stores that humanized name when a YAML
  entry has no `display_name`. A declared `display_name` and any word already
  written with capitals (`MRR`, `eNPS`) keep their spelling.
