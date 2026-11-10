### Added
- **Session sensitivity scoring (off by default).** With the `session_sensitivity`
  switch on, session analysis also scores each uploaded or telemetry session per
  category (shipped: `mnpi`, `personal`, `pii_high`) in the same AI call, and
  stores the scores with a decision (`normal`, `restricted` or `not_saved`) and the
  thresholds version. Categories, definitions, actions and thresholds are set in
  `session_analysis.sensitivity` in `instance.yaml`. Nothing is hidden or deleted
  yet: this step only records the scores. Sessions analysed with it on are
  re-analysed once.
