### Fixed
- **Artifacts opened from an old or hand-edited link no longer show "These
  filters could not be applied".** `/artifacts?view=trash` opens the Trash,
  an unknown `view` or `sort` falls back to the default list instead of failing
  or crashing the page, and `watching` no longer narrows the Trash. The same
  fix stops unrecognised address parameters from reaching Activity center,
  Admin → Sessions, the Improvement pages, Certified queries, Decisions,
  Admin → App usage, Telemetry health, What's new, My issues, Admin → Semantic
  layer and Admin → Adoption, where they caused page errors, failed loads or a
  tab that never loaded.
