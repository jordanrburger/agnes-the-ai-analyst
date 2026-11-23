### Changed
- **Session analysis now files recurring failures as issue reports wherever it is on.** The
  `session_analysis.failure_issues.enabled` setting is removed: an instance with session analysis on
  starts the daily `session-failure-issues` job and files a report from `system:session-analysis`
  once the same platform error or failing tool comes back across enough people's conversations
  (3 conversations from 2 people within 14 days by default). Reports appear in `/admin/issues` and
  reach a support tracker only where one is configured. A stored `enabled` value is ignored, refused
  with `422 retired_key` when a save sets it, and cleared by sending `null`.

### Fixed
- **A write refused in an unattended run no longer files a failure report.** When a tool declared
  to change state was held for an approval nobody could give (an API, scheduled or delegated run),
  session analysis treats the refusal as the approval working as designed. A lookup refused the
  same way still files, because its missing read-only declaration is the bug.
