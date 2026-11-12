### Added
- **Session sensitivity (off by default).** With the `session_sensitivity` switch on,
  session analysis also scores each uploaded or telemetry session per category
  (shipped: `mnpi`, `personal`, `pii_high`) in the same AI call and decides
  `normal`, `restricted` or `not_saved`. A `restricted` session stays listed with its
  label, but its messages are readable only by a super admin (super admin mode on)
  and its owner. A `not_saved` session has its content erased through the
  private-session path after `session_analysis.sensitivity.not_saved_hold_days`
  (default 7). `GET /api/admin/session-analysis/sensitivity` reports the counts, the
  held-back sessions and how many sessions are still unclassified, and a super admin
  can override one session's decision. The Session analysis page has a Sensitivity view with the same counts, the held-back sessions and the override. Categories, definitions, actions and
  thresholds are set in `session_analysis.sensitivity` in `instance.yaml`. Sessions
  analysed with it on are re-analysed once.
  A session with no decision yet is held back like a restricted one while scoring is on.
  Held-back sessions are left out of the facets, topics, taxonomy and memory signals, and
  signals already captured from a session are deleted when it becomes held.
  A super admin's read of a held-back transcript is audited as
  `session_analysis.restricted_read`. A person can hold one of their own sessions back with `agnes restrict-session`
  (`--release` undoes it), which calls `PUT /api/upload/restricted-sessions/{session_id}`; it only adds to the decision and answers 404 while the switch is off.
  A transcript upload that carries no session id is refused to an admin who cannot read
  restricted sessions while scoring is on.
  The Analyst sessions list marks a held-back session with a Restricted, Not saved or Not checked yet badge, and an override on the Sensitivity view is made through a Change decision dialog.
  A person can also hold a session back, or release their hold, from the Sessions table of their activity page.
