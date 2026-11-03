### Added
- **Responders and admins can mark an issue report as waiting on its reporter.** Behind the
  `issue_awaiting_reporter` rollout switch (off by default): "Mark waiting on reporter" beside Resolve on
  `/admin/issues` and the responder panel on `/me/issues`, `agnes issue await-reporter` /
  `agnes admin issue await-reporter`, MCP `assigned_issue_awaiting_reporter` / `issue_awaiting_reporter`, and
  `POST /api/issues/{id}/awaiting-reporter` / `POST /api/admin/issues/{id}/awaiting-reporter`. The reporter and
  participants are notified; their reply, or Back to open, reopens it. Refused for a report the support tracker
  holds, whose status still comes only from the tracker. See `docs/issue-reporting.md` → *Waiting on the reporter*.

### Changed
- **The notification and badge for a report waiting on its reporter now read "Waiting for your reply"**, instead of
  "Support is waiting for you" and "Waiting for you", since the team answering a report inside Agnes can ask too.
