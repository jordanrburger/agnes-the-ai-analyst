### Changed
- **A reply on a report whose support ticket was closed opens a follow-up
  ticket.** The reply box stays; a report closed without a ticket still takes
  no replies.
- **Coordinators and admins can withdraw a report from the support tracker,
  and send a declined or withdrawn report back to it,** wherever responder
  queues are on. Coordinators also see and reply to the reports the support
  tracker holds.
- **A report sent to the support tracker no longer waits in the admins' Needs
  you.**
- **`support.inbound: pull` alone turns pulling on** for an instance the
  support tracker cannot reach.

### Removed
- **Five rollout switches:** `admin_queue_skips_linked_reports`,
  `issue_reply_follow_up`, `issue_withdraw`, `issue_relink` and
  `support_pull_inbound`. A leftover key of theirs in `instance.yaml` is
  ignored and hidden in the server configuration; send `null` to remove it.
