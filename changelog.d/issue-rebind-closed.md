### Added
- **A reply on a report whose support ticket was closed can open a follow-up
  ticket instead of being refused**, behind the rollout switch
  `issue_reply_follow_up` (off by default). With it on, the reporter and an
  admin can comment and attach files on such a report; before the reply is
  delivered, the outbound sender asks the support intake to move the report to
  a follow-up ticket (`op: "rebind"`, with the report's `issue_number`),
  records the new key, keeps the old one in the new `external_key_history`
  field (migration `0399_issue_external_key_history`) and reopens the report;
  the reply then lands on the new ticket. The reporter's page, the admin drawer
  and `agnes issue show` show the earlier key ("follows AGNES-17"), the detail
  response carries `replies_open`, and the move is audited as
  `issue.external_rebound`. A report closed without a ticket, and reports filed
  by session analysis, keep the old behaviour. **Turn the switch on only once
  the support intake answers `op: "rebind"`**: an older intake refuses it
  permanently and the replies are stamped as not sent. See
  `docs/issue-reporting.md`.
