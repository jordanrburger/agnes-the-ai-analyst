### Changed
- **`/admin/store/lint` is now a React page**, composed entirely from
  existing archetypes (a regular wave page, not a decision-gate
  measurement). Findings render one row per finding (flattened from the
  legacy per-entity cards) with the entity's name and type, severity, rule,
  message and guideline link; Audit now, Show/Hide dismissed and per-finding
  Dismiss (no confirmation, matching the legacy page) all work exactly as
  before. The legacy Jinja page stays reachable at `/_legacy/admin/store/lint`.
  `GET /api/admin/store/lint-findings` now returns each finding's
  `entity_name`/`entity_type` directly, so a caller no longer has to look the
  entity up separately.
