### Changed
- **Issue triage is one switch.** With `issue_triage` and its rubric on,
  responder queues, the Needs you item when a reporter replies and marking
  duplicates all run. `issue_triage` and `issue_reports_enabled` are settings an instance
  keeps, not rollouts.
- **Participants and waiting on the reporter are on every instance.** Anyone
  who may add people to a report can bring colleagues in, and whoever can
  resolve a report can mark it waiting on its reporter. My reports always shows
  the Shared with me tab.

### Removed
- **Five issue switches:** `issue_responders`, `issue_responder_reply_items`,
  `issue_duplicates`, `issue_participants` and `issue_awaiting_reporter`. A
  leftover key of theirs in `instance.yaml` is ignored and hidden in the server
  configuration; send `null` to remove it. `GET /api/issues/mine` and
  `GET /api/issues/shared` no longer carry `shared_with_me`.
