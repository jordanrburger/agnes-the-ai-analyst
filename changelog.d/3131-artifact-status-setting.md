### Added
- **An administrator can turn off artifact Draft/Final status and valid-until dates for the whole
  instance.** With the new setting `features.artifact_status` off (Server config, Artifacts; on by
  default), the artifact viewer, its settings, the Artifacts list (status filter, column, grouping and
  Mark as final or Reopen actions) and the watch and webhook forms no longer show Draft/Final,
  valid-until or reminders, and neither do the reader, guest pages, the CLI, MCP tools or webhooks.
  Final no longer freezes content, expiry reminders stop and expiry items leave the Inbox. Setting a
  status, a valid-until date or a reminder, a Draft or Final list filter, or a Final or Expiry webhook
  or watch answers `409 artifact_status_disabled`. Stored values are kept and come back when the
  setting is turned on again. With the newer artifact settings layout on, editing a Final artifact
  with the artifact edit tools now works the same way as everywhere else: Final no longer blocks the
  edit. See [Artifacts](/documentation/artifacts).
