### Changed
- **The RC nightly Slack message now carries a colored bar and labeled fields.**
  The semaphore posts as a Slack attachment with a green, amber or red bar,
  Status / Night / Candidate / Digest / Commit / Tests / counts fields, and a
  🟢 / 🟠 / 🔴 prefix on the notification text. The watchdog stall report and
  the freeze-failure alert use the same layout with a red bar and a ⚠️ prefix.
  The bar colors are set in the rc workflows' env (`RC_SLACK_GREEN`,
  `RC_SLACK_AMBER`, `RC_SLACK_RED`, `RC_SLACK_ALERT`). Verdict logic is unchanged.
