### Changed
- **A reply on a report whose support ticket was closed now opens a follow-up
  ticket instead of being refused.** The reporter and an admin can comment and
  attach files on such a report again (no more `409 replies_closed`). Before
  the reply is delivered, the outbound sender asks the support intake to move
  the report to a follow-up ticket (`op: "rebind"`), records the new key, keeps
  the old one in the new `external_key_history` field (migration
  `0398_issue_external_key_history`) and reopens the report; the reply then
  lands on the new ticket. The reporter's page, the admin drawer and
  `agnes issue show` show the earlier key ("follows AGNES-17"), and the move is
  audited as `issue.external_rebound`. Reports filed by session analysis keep
  filing a new report instead. **Deploy the support intake that answers
  `op: "rebind"` first**: an intake without it refuses the operation
  permanently and the replies are stamped as not sent. See
  `docs/issue-reporting.md`.
