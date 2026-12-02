### Added
- **An administrator can turn off artifact Draft/Final status and valid-until dates for the whole
  instance.** With the new setting `features.artifact_status` off (Server config, Artifacts; on by
  default), no status, Draft badge or bar, expiry notice or valid-until date appears on the web, in
  the reader, the CLI, MCP tools or webhooks, Final no longer freezes content, expiry reminders stop
  and expiry items leave the Inbox. Setting a status, a valid-until date or a reminder, a Draft or
  Final list filter, or a Final or Expiry webhook or watch answers `409 artifact_status_disabled`.
  Stored values are kept and come back when the setting is turned on again. See
  [Artifacts](/documentation/artifacts#when-your-instance-does-not-use-draftfinal).
