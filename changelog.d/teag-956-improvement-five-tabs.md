### Added
- **Improvement in five tabs.** With the `improvement_five_tabs` switch on,
  Improvement shows Review, Corporate memory, Open questions, Source gaps and
  Health & impact. Conflicts becomes a view of Review: filter on the Resolve
  conflict action, and the list adds an Items involved column; settled
  conflicts are in Applied and Rejected. Loop health and Impact become one
  Health & impact page, with an "Is it running" and an "Is it helping"
  section under one 7, 14 or 30 day window (14 by default). Old Conflicts and
  Impact links redirect there. Off by default; off keeps the seven tabs.
  With the switch on, `GET /api/memory/proposals` also names the items a
  conflict involves (`conflict_items`; empty while it is off).
