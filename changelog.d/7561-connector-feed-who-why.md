### Added
- **The Issue Connector feed says who resolved a report and how it moved.**
  `status.changed` carries `by` (the staff member, the support tracker, or
  the reporter or participant whose reply resolved it, or null for an
  automatic resolve), and
  `responder.changed` carries `move`, the move's kind from the responder
  history. Both keys are additive.

### Fixed
- **The feed names a connector-filed report's reporter.** On a report a
  connector filed for someone without an Agnes account, the feed's reporter
  name is now that person's name instead of the connector's.
